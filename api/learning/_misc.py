"""自我学习模块 拆分产物（v8.0 Phase A）：子域 _misc。

整段搬移自 api/learning_routes.py L1475-L7931（0 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 内部同步：考试结束后收录错题 ────────────────────────────────────
# 被 execution_routes.py 的 submit 流程调用
def sync_wrong_from_exam(user_id, exam_id, session_id=None):
    exam = db.session.get(Exam, exam_id)
    if not exam:
        return 0
    # v4.3 多次作答：优先同步本次交卷会话，否则取最近一次已交卷会话
    if session_id:
        session = db.session.get(ExamSession, session_id)
    else:
        session = ExamSession.query.filter_by(
            exam_id=exam_id, student_id=user_id, status='submitted').order_by(ExamSession.id.desc()).first()
    if not session:
        return 0
    qids = {a.question_id for a in Answer.query.filter_by(session_id=session.id).all()}
    answer_map = {q.id: q.answer for q in Question.query.filter(Question.id.in_(qids)).all()} if qids else {}
    # v7.50 待人工复核的主观题（needs_manual_grade）暂定值不可信，不收；由复核后 resync 补录
    wrong = [(a.question_id, a.student_answer, answer_map.get(a.question_id))
             for a in Answer.query.filter_by(session_id=session.id).all()
             if a.is_correct is False and not a.needs_manual_grade and a.question_id in answer_map]
    return sync_wrong_from_answers(user_id, 'exam', exam_id, wrong)

def resync_wrong_after_regrade(user_id, exam_id, session_id):
    """v7.50 人工复核改判后重同步错题本（result_routes 复核端点调用，非关键路径）：
    - 交卷时被暂缓的待复核主观题按复核终判补录（得分率 <0.6 记错，与作业收录口径一致）；
    - 终判正确的题：误收录且源自本考试的记录移除，其他来源记录置已掌握（考试做对语义同复习答对）；
    - 幂等：重复调用不重复计 wrong_count（已按 source=(exam, exam_id) 收录的跳过）。
    """
    from database.models import ExamQuestion, QuestionTypeEnum
    answers = Answer.query.filter_by(session_id=session_id).all()
    if not answers:
        return 0
    qmap = {q.id: q for q in Question.query.filter(
        Question.id.in_({a.question_id for a in answers})).all()}
    full_map = {eq.question_id: (eq.score or 0)
                for eq in ExamQuestion.query.filter_by(exam_id=exam_id).all()}
    count = 0
    for a in answers:
        q = qmap.get(a.question_id)
        if not q:
            continue
        # 只处理复核范围：主观题/OJ 外人工分过的题，客观题交卷时已按终值收录不动
        if not a.needs_manual_grade and a.manual_score is None and not QuestionTypeEnum.is_subjective(q.type):
            continue
        if a.needs_manual_grade:
            continue  # 仍在待批，终值未定
        if a.is_correct is True:
            final_ok = True
        elif a.is_correct is False and a.manual_score is None:
            final_ok = False
        else:
            full = full_map.get(a.question_id) or 0
            final_ok = (a.effective_score / full) >= 0.6 if full else False
        rec = WrongAnswerRecord.query.filter_by(user_id=user_id, question_id=a.question_id).first()
        if final_ok:
            if rec and not rec.is_mastered:
                if rec.source_type == 'exam' and rec.source_id == exam_id:
                    db.session.delete(rec)  # 本场误收录（如 AI 失败暂定 0），复核改对 → 移除
                else:
                    rec.is_mastered = True
                    rec.mastered_at = utcnow()
            continue
        # 终判错：补录/激活
        if not rec:
            db.session.add(WrongAnswerRecord(
                user_id=user_id, question_id=a.question_id,
                source_type='exam', source_id=exam_id,
                wrong_answer=(a.student_answer or '')[:2000] or None,
                correct_answer=(q.answer or '')[:2000] or None,
            ))
            eng.ensure_review_item(user_id, a.question_id, source_type='wrong',
                                   due_at=utcnow() + timedelta(days=1))
            count += 1
        elif rec.is_mastered:
            rec.is_mastered = False
            rec.mastered_at = None
            rec.wrong_count = (rec.wrong_count or 1) + 1
            rec.last_wrong_at = utcnow()
            rec.source_type = 'exam'
            rec.source_id = exam_id
            eng.ensure_review_item(user_id, a.question_id, source_type='wrong',
                                   due_at=utcnow() + timedelta(days=1))
            count += 1
        elif rec.source_type == 'exam' and rec.source_id == exam_id:
            continue  # 本场已收录过，幂等跳过
        else:
            # 其他来源未掌握：本场又错，刷新来源与时间，不加 wrong_count 防重复 resync 膨胀
            rec.source_type = 'exam'
            rec.source_id = exam_id
            rec.last_wrong_at = utcnow()
            count += 1
    db.session.commit()
    return count

def rebuild_note_links(user_ids=None, dry_run=True, per_user=1000):
    """把历史笔记正文里的 [[目标]] 灌进边表；dry_run 只统计不写库。

    上线边表时必须先跑一次 dry-run 对齐数量，确认要改的行数合理再 --apply；
    历史数据不回填的话，「谁引用了我」对旧笔记永远是空，看上去就像功能坏了。
    只覆盖有正文的笔记，不改任何一行笔记本身。
    """
    stats = {'users': 0, 'notes': 0, 'add': 0, 'remove': 0, 'dirty_notes': 0,
             'written': not dry_run}
    uq = db.session.query(StudyNote.user_id)
    if user_ids:
        uq = uq.filter(StudyNote.user_id.in_(list(user_ids)))
    for uid in sorted({r[0] for r in uq.distinct().all()}):
        stats['users'] += 1
        rows = (StudyNote.query.filter_by(user_id=uid)
                .order_by(StudyNote.updated_at.desc()).limit(per_user).all())
        dirty = False
        for n in rows:
            stats['notes'] += 1
            targets = set(_extract_wiki_targets(n.content))
            links = StudyNoteLink.query.filter_by(source_note_id=n.id).all()
            existing = {r.target_title for r in links}
            add, drop = targets - existing, existing - targets
            stats['add'] += len(add)
            stats['remove'] += len(drop)
            if not (add or drop):
                continue
            dirty = True
            stats['dirty_notes'] += 1
            if dry_run:
                continue
            for t in add:
                db.session.add(StudyNoteLink(user_id=uid, source_note_id=n.id,
                                             target_title=t[:200]))
            for r in links:
                if r.target_title in drop:
                    db.session.delete(r)
        if dirty and not dry_run:
            db.session.commit()
    return stats

# 内联可读的纯文本类后缀（思维导图的 mermaid/markdown 源文件走这一路）
_ATT_TEXT_EXTS = ('.txt', '.md', '.markdown')