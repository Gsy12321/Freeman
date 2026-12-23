"""自我学习模块 拆分产物（v8.0 Phase A）：子域 wrong。

整段搬移自 api/learning_routes.py L74-L6725（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 错题本 ──────────────────────────────────────────────────────────

@api_learning_bp.route('/learning/wrong-records', methods=['GET'])
def api_wrong_list():
    """错题本列表（支持按来源、是否已掌握筛选）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    is_mastered = request.args.get('is_mastered')
    source_type = request.args.get('source_type')
    q_kw = (request.args.get('q') or '').strip()
    page = int(request.args.get('page', 1))
    per_page = int(request.args.get('per_page', 20))

    q = WrongAnswerRecord.query.filter_by(user_id=user.id)
    if is_mastered is not None:
        q = q.filter_by(is_mastered=(is_mastered.lower() == 'true'))
    if source_type:
        q = q.filter_by(source_type=source_type)
    if q_kw:
        # v4.4 关键词检索：题干/知识点模糊匹配
        like = f'%{q_kw}%'
        q = q.join(Question, WrongAnswerRecord.question_id == Question.id).filter(
            or_(Question.content.like(like), Question.knowledge.like(like)))

    total = q.count()
    records = q.order_by(WrongAnswerRecord.last_wrong_at.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()

    # v5.2 答案门控：按来源逐类判定一次（缓存防 N+1），仍可重答的来源暂隐答案
    gate_cache = {}
    # v5.9 作业来源回链：批量取作业标题，错题本可跳回作业结果页
    hw_ids = {r.source_id for r in records if r.source_type == 'homework' and r.source_id}
    hw_titles = {}
    if hw_ids:
        from homework.models import Homework
        hw_titles = {h.id: h.title for h in Homework.query.filter(Homework.id.in_(hw_ids)).all()}
    items = []
    for r in records:
        key = (r.source_type, r.source_id)
        if key not in gate_cache:
            gate_cache[key] = _source_still_reanswerable(user.id, r.source_type, r.source_id)
        items.append(_wrong_record_to_dict(r, hide_answer=gate_cache[key],
                                           source_title=hw_titles.get(r.source_id)))

    # v7.43 方案 A6：错题反查规范化知识点（与 my-knowledge 同款 JOIN，一次 IN 批量），错题卡可「去学」直达
    qids = [r.question_id for r in records if r.question_id]
    kp_by_q = defaultdict(list)
    if qids:
        kp_rows = db.session.query(question_knowledge_point.c.question_id,
                                   KnowledgePoint.id, KnowledgePoint.name) \
            .join(KnowledgePoint, KnowledgePoint.id == question_knowledge_point.c.knowledge_point_id) \
            .filter(question_knowledge_point.c.question_id.in_(qids)).all()
        for qid, kid, kname in kp_rows:
            kp_by_q[qid].append({'id': kid, 'name': kname})
    for r, it in zip(records, items):
        it['kps'] = kp_by_q.get(r.question_id, [])

    return jsonify({
        'total': total,
        'page': page,
        'per_page': per_page,
        'items': items
    })

@api_learning_bp.route('/learning/wrong-records/<int:wr_id>/master', methods=['POST'])
def api_wrong_master(wr_id):
    """标记/取消标记某题为已掌握"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404

    data = request.get_json(silent=True) or {}
    mastered = bool(data.get('mastered', True))
    rec.is_mastered = mastered
    rec.mastered_at = utcnow() if mastered else None
    db.session.commit()
    return jsonify({'message': '已更新掌握状态', 'is_mastered': rec.is_mastered})

@api_learning_bp.route('/learning/wrong-records/<int:wr_id>', methods=['DELETE'])
def api_wrong_delete(wr_id):
    """从错题本移除"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404

    db.session.delete(rec)
    db.session.commit()
    return jsonify({'message': '已从错题本移除'})

# ── 工具函数 ──────────────────────────────────────────────────────

def _source_still_reanswerable(user_id, source_type, source_id):
    """答案门控（v5.2）：该错题来源当前是否仍可重答。

    仍可重答时错题本暂隐正确答案/AI 归因，防「看答案再重交」：
    - homework：作业仍接收提交且本人提交未批改完成（GRADED 后禁止再交，门控解除）
    - exam：考试发布中未截止且剩余作答次数未用完
    其余来源（practice/competition 等无重答刷分通道）不门控。异常时保守不门控。
    """
    try:
        if source_type == 'homework':
            from homework.models import Homework, HomeworkSubmission, SubmissionStatusEnum
            hw = db.session.get(Homework, source_id)
            if not hw or not hw.accepts_submission:
                return False
            sub = HomeworkSubmission.query.filter_by(
                homework_id=hw.id, student_id=user_id).first()
            return sub is None or sub.status != SubmissionStatusEnum.GRADED
        if source_type == 'exam':
            exam = db.session.get(Exam, source_id)
            if not exam or exam.status != ExamStatusEnum.PUBLISHED:
                return False
            if exam.end_time and utcnow() > exam.end_time:
                return False
            es = ExamStudent.query.filter_by(exam_id=exam.id, student_id=user_id).first()
            max_allowed = (exam.max_attempts or 1) + (es.extra_attempts if es else 0)
            used = ExamSession.query.filter_by(exam_id=exam.id, student_id=user_id) \
                .filter(ExamSession.status.in_(['in_progress', 'submitted'])).count()
            return used < max_allowed
    except Exception:
        logger.warning('[learning] 答案门控判定异常 source=%s/%s', source_type, source_id,
                       exc_info=True)
    return False

def _wrong_record_to_dict(r, hide_answer=False, source_title=None):
    q = r.question
    return {
        'id': r.id, 'question_id': r.question_id,
        'question_content': q.content if q else None,
        'question_type': q.type if q else None,
        'knowledge': q.knowledge if q else None,
        'options': q.options if q else None,
        # v5.2 答案门控：来源仍可重答时不下发正确答案/AI 归因，前端据 answer_hidden 提示
        'correct_answer': None if hide_answer else r.correct_answer,
        'answer_hidden': bool(hide_answer),
        'wrong_answer': r.wrong_answer,
        'is_mastered': r.is_mastered,
        'wrong_count': r.wrong_count,
        'source_type': r.source_type, 'source_id': r.source_id,
        'source_title': source_title,   # v5.9 作业来源标题，用于回链
        'ai_analysis': None if hide_answer else r.ai_analysis,
        'ai_analyzed_at': iso_local(r.ai_analyzed_at) if r.ai_analyzed_at else None,
        'last_wrong_at': iso_local(r.last_wrong_at),
        'mastered_at': iso_local(r.mastered_at) if r.mastered_at else None,
    }

# ── 错题逐题 AI 归因 ────────────────────────────────────────

def _rule_wrong_analysis(question, wrong_answer, wrong_count):
    """AI 不可用时的规则化归因兑底：基于错答形态给出通用建议"""
    objective = question.type in ('single_choice', 'multiple_choice', 'true_false', 'fill_blank')
    lines = [f"本题考察：{question.knowledge or question.type}。"]
    if not (wrong_answer or '').strip():
        lines.append('本次未作答，建议优先补学时并重新挑战本题。')
    elif objective:
        lines.append('答案与正确答案不一致，常见原因是概念辨析不清或审题疏漏，' '请逐条对照解析排查干扰项。')
    else:
        lines.append('主观题作答与参考答案存在差距，建议对照解析拆解得分点，组齐答题提纲。')
    if (wrong_count or 1) >= 2:
        lines.append('该题已多次答错，建议加入今日复习队列重点攻克。')
    return '\n'.join(lines)

@api_learning_bp.route('/learning/wrong-records/<int:wr_id>/analyze', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_wrong_analyze(wr_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404
    # v5.2 答案门控：来源仍可重答时归因可能泄露答案，暂不提供
    if _source_still_reanswerable(user.id, rec.source_type, rec.source_id):
        return jsonify({'message': '当前来源仍可重答，AI 归因在作答截止/批改完成后开放',
                        'answer_hidden': True}), 403
    question = rec.question
    if not question:
        return jsonify({'message': '关联题目已不存在，无法分析'}), 400

    source = 'ai'
    t0 = time.perf_counter()
    try:
        from ai_service import ai_analyze_wrong_answer
        analysis = ai_analyze_wrong_answer(db.session, question,
                                           rec.wrong_answer, rec.wrong_count or 1)
    except Exception:
        logger.exception('错题 AI 归因失败，降级规则建议')
        analysis = _rule_wrong_analysis(question, rec.wrong_answer, rec.wrong_count or 1)
        source = 'rule'
    log_ai_usage(user.id, 'wrong_analyze',
                 'degraded' if source == 'rule' else 'success',
                 (time.perf_counter() - t0) * 1000)
    rec.ai_analysis = (analysis or '').strip()[:4000]
    rec.ai_analyzed_at = utcnow()
    db.session.commit()
    return jsonify({'analysis': rec.ai_analysis, 'source': source,
                    'ai_analyzed_at': iso_local(rec.ai_analyzed_at)})