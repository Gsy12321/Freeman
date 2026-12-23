"""作业中心 拆分产物（v8.0 Phase A）：子域 answers。

整段搬移自 homework/routes.py L119-L1213（5 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


def _take_question_payload(hq, perm):
    """v5.11 乱序作答专用：学生视角题目，若有选项乱序映射则重排选项（仅显示，不泄露答案）。"""
    d = _question_payload(hq, False)
    if perm:
        from api.exam_engine import display_options
        d['options'] = display_options(hq.question, perm)
    return d

def _canonical_choice_answer(hq_map, option_map, qid, text):
    """v5.11 选项乱序：把学生提交的显示位字母反归为原始位字母后存答（仅选择题且有映射时）。"""
    perm = option_map.get(str(qid)) if option_map else None
    if not perm:
        return text
    hq = hq_map.get(qid)
    if not hq or not hq.question or hq.question.type not in ('single_choice', 'multiple_choice'):
        return text
    from api.exam_engine import map_letters
    return map_letters(str(text or ''), perm, reverse=False)

@homework_bp.route('/homeworks/random_questions', methods=['GET'])
def api_random_questions():
    """按专业/课程/章节/难度/类型从题库随机抽题，供题集式作业自动组卷预填。"""
    user, err = require_teacher()
    if err:
        return err
    try:
        count = min(max(int(request.args.get('count', 5)), 1), 50)
    except (TypeError, ValueError):
        count = 5
    exclude = {int(x) for x in request.args.getlist('exclude') if str(x).isdigit()}
    # v7.47 主数据互通：三级选择走统一校验（课程必须属于所选专业、章节必须属于所选课程），
    # 取题时只用最具体的一级，避免脏数据下三级叠加把题库滤空
    try:
        scope = normalize_scope(request.args.get('major_id'), request.args.get('course_id'),
                                request.args.get('chapter_id'))
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    q = Question.query
    for field in ('chapter_id', 'course_id', 'major_id'):
        if scope[field]:
            q = q.filter(getattr(Question, field) == scope[field])
            break
    for arg, field in (('difficulty', 'difficulty'), ('qtype', 'type')):
        val = request.args.get(arg)
        if val not in (None, ''):
            q = q.filter(getattr(Question, field) == val)
    rows = [x for x in q.all() if x.id not in exclude]
    random.shuffle(rows)
    items = [{'question_id': x.id, 'content': x.content, 'type': x.type,
              'difficulty': x.difficulty, 'options': x.options, 'score': 5}
             for x in rows[:count]]
    return jsonify({'items': items, 'available': len(rows)})

# ═══════════════════════ 学生：作答 / 提交 / 成绩 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/take', methods=['GET'])
def api_take(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or hw.status == HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '作业不存在'}), 404
    if not _in_roster(hw, user.id):
        return jsonify({'message': '该作业未对你发布'}), 403
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '作业已关闭，无法进入作答'}), 400
    sub = _my_submission(hw, user.id)
    assigned = option_map = None
    shuffle = hw.hw_type == HomeworkTypeEnum.QUESTION_SET and (hw.shuffle_questions or hw.shuffle_options)
    if shuffle and sub is None:
        # v5.11 乱序需持久化个人映射：首次进入建 DRAFT 提交承载题序/选项映射（不进批改列表）
        sub = HomeworkSubmission(homework_id=hw.id, student_id=user.id,
                                 status=SubmissionStatusEnum.DRAFT)
        if hw.is_group:
            grp = get_student_group(hw, user.id)
            if grp:
                sub.group_id = grp.id
        db.session.add(sub)
        db.session.flush()
    if shuffle:
        assigned, option_map = ensure_submission_paper(hw, sub)
        db.session.commit()
    editable = hw.accepts_submission and (
        sub is None or sub.status == SubmissionStatusEnum.DRAFT or
        (not hw.is_expired and hw.allow_resubmit and sub.status == SubmissionStatusEnum.SUBMITTED))
    # v5.17 退回订正：教师退回后始终可重交（不受截止/allow_resubmit 限制），仅需作业仍为已发布
    if sub and sub.status == SubmissionStatusEnum.RETURNED and hw.status == HomeworkStatusEnum.PUBLISHED:
        editable = True
    payload = {'homework': hw.to_dict(), 'editable': editable}
    if hw.hw_type == HomeworkTypeEnum.QUESTION_SET:
        hqs = sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id))
        if assigned:   # v5.11 题目乱序：按该生持久题序展示
            rank = {qid: i for i, qid in enumerate(assigned)}
            hqs = sorted(hqs, key=lambda x: rank.get(x.question_id, 1 << 30))
        payload['questions'] = [_take_question_payload(hq, (option_map or {}).get(str(hq.question_id)))
                                for hq in hqs]
        raw = {str(a.question_id): a.answer for a in sub.answers} if sub else {}
        if option_map:   # v5.11 存的是规范化字母，回显映射回该生显示位
            from api.exam_engine import map_letters
            for k, v in raw.items():
                perm = option_map.get(k)
                if perm:
                    raw[k] = map_letters(v or '', perm, reverse=True)
        payload['answers'] = raw
    else:
        payload['content'] = (sub.content if sub else '')
        payload['attachment'] = sub.attachment_meta() if sub else None
    if sub:
        payload['submission'] = sub.to_dict()
    if hw.is_group:
        grp = get_student_group(hw, user.id)
        payload['my_group'] = grp.to_dict() if grp else None
    return jsonify(payload)

@homework_bp.route('/homeworks/<int:hw_id>/answers', methods=['POST'])
def api_save_answers(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or not _in_roster(hw, user.id):
        return jsonify({'message': '作业不存在或未对你发布'}), 404
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '作业已关闭'}), 400
    sub = _my_submission(hw, user.id)
    # v5.17 退回订正：已退回的提交不受截止时间限制可存草稿（教师已显式授权重交）
    if not hw.accepts_submission and not (sub and sub.status == SubmissionStatusEnum.RETURNED):
        return jsonify({'message': '已过截止时间'}), 400
    if sub and sub.status == SubmissionStatusEnum.GRADED:
        return jsonify({'message': '已批改完成，不可再修改'}), 400
    if sub is None:
        sub = HomeworkSubmission(homework_id=hw.id, student_id=user.id,
                                 status=SubmissionStatusEnum.DRAFT)
        if hw.is_group:
            grp = get_student_group(hw, user.id)
            if grp:
                sub.group_id = grp.id
        db.session.add(sub)
        db.session.flush()
    elif hw.is_group:
        sub.student_id = user.id
    data = request.get_json(silent=True) or {}
    hq_map = {hq.question_id: hq for hq in hw.hw_questions}
    _, option_map = ensure_submission_paper(hw, sub)   # v5.11 乱序：复用/生成个人映射
    saved = 0
    for qid, text in (data.get('answers') or {}).items():
        try:
            qid = int(qid)
        except (TypeError, ValueError):
            continue
        if qid not in hq_map:
            continue   # 不在本作业题单：静默忽略
        a = next((x for x in sub.answers if x.question_id == qid), None)
        if a is None:
            a = HomeworkAnswer(submission_id=sub.id, question_id=qid)
            db.session.add(a)
            sub.answers.append(a)
        val = _canonical_choice_answer(hq_map, option_map, qid, text) if option_map else text
        a.answer = str(val if val is not None else '')[:50000]
        saved += 1
    if hw.hw_type == HomeworkTypeEnum.OPEN and 'content' in data:
        sub.content = str(data.get('content') or '')[:50000]
        db.session.flush()
        saved += 1
    db.session.commit()
    return jsonify({'message': '已保存', 'saved': saved, 'version': sub.version})

def _save_attachment_to(sub, file):
    try:
        stored, size = _save_upload(file, 'hw')
    except ValueError as e:
        return str(e)
    old = (sub.attachment_json or {}).get('stored_name')
    if old and old != stored:   # 重交覆盖附件：清理旧盘文件，避免孤儿堆积
        try:
            os.remove(os.path.join(_UPLOAD_DIR, old))
        except OSError:
            pass
    sub.attachment_json = {
        'filename': file.filename[:200], 'stored_name': stored, 'size': size,
        'ext': os.path.splitext(file.filename)[1].lower()}
    return None

@homework_bp.route('/homeworks/<int:hw_id>/submit', methods=['POST'])
@limiter.limit('20/minute')
def api_submit(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or not _in_roster(hw, user.id):
        return jsonify({'message': '作业不存在或未对你发布'}), 404
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '作业未发布或已关闭'}), 400

    sub = _my_submission(hw, user.id)
    if sub and sub.status == SubmissionStatusEnum.GRADED:
        return jsonify({'message': '已批改完成，不能再提交'}), 400
    # v5.17 退回订正重交：教师已显式授权，不受截止/allow_resubmit 限制（区别普通重交覆盖）
    revision = bool(sub and sub.status == SubmissionStatusEnum.RETURNED)
    resubmit = (not revision) and bool(sub and sub.status == SubmissionStatusEnum.SUBMITTED)
    if not revision:
        if hw.is_expired and not hw.allow_late:
            return jsonify({'message': '已过截止时间且不允许迟交'}), 403
        if resubmit:
            if hw.is_expired:
                return jsonify({'message': '迟交仅一次，过期后不可重交'}), 403
            if not hw.allow_resubmit:
                return jsonify({'message': '本作业不允许重交'}), 403

    if sub is None:
        sub = HomeworkSubmission(homework_id=hw.id, student_id=user.id,
                                 status=SubmissionStatusEnum.DRAFT)
        if hw.is_group:
            grp = get_student_group(hw, user.id)
            if grp:
                sub.group_id = grp.id
        db.session.add(sub)
        db.session.flush()
    elif hw.is_group:
        # 小组作业：任一成员提交均更新同一组提交的「提交人」为当前操作人
        sub.student_id = user.id

    # 开放式：multipart（file=附件）或 JSON content；题集式：取已存草稿作答
    if request.content_type and 'multipart/form-data' in request.content_type:
        if hw.hw_type != HomeworkTypeEnum.OPEN:
            return jsonify({'message': '题集式请用 JSON 提交'}), 400
        content = str(request.form.get('content') or '')[:50000]
        sub.content = content
        file = request.files.get('file')
        if file and file.filename:
            emsg = _save_attachment_to(sub, file)
            if emsg:
                return jsonify({'message': emsg}), 400
    else:
        data = request.get_json(silent=True) or {}
        _, option_map = ensure_submission_paper(hw, sub)   # v5.11 乱序：存答前反归
        hq_map = {hq.question_id: hq for hq in hw.hw_questions}
        for qid, text in (data.get('answers') or {}).items():
            try:
                qid = int(qid)
            except (TypeError, ValueError):
                continue
            if not any(hq.question_id == qid for hq in hw.hw_questions):
                continue
            a = next((x for x in sub.answers if x.question_id == qid), None)
            if a is None:
                a = HomeworkAnswer(submission_id=sub.id, question_id=qid)
                db.session.add(a)
                sub.answers.append(a)
            val = _canonical_choice_answer(hq_map, option_map, qid, text) if option_map else text
            a.answer = str(val if val is not None else '')[:50000]
        if hw.hw_type == HomeworkTypeEnum.OPEN and 'content' in data:
            sub.content = str(data.get('content') or '')[:50000]

    if hw.hw_type == HomeworkTypeEnum.OPEN and not (sub.content or '').strip() \
            and not (sub.attachment_json or {}).get('stored_name'):
        return jsonify({'message': '请至少填写内容或上传附件'}), 400

    finalize_submission(hw, sub)
    if resubmit or revision:
        sub.version = (sub.version or 1) + 1
    if revision:
        sub.revision_round = (sub.revision_round or 0) + 1
        sub.is_late = False   # 订正重做视为教师授权的返工，不按迟交处理
    db.session.commit()
    # 师生互动：学生提交/重交 → 实时通知教师去批改（经 ORM 事件自动推送）
    create_notification(
        hw.teacher_id, '收到作业订正重交' if revision else ('收到作业重交' if resubmit else '收到作业提交'),
        f'《{hw.title}》学生 {user.username} 已提交（第 {sub.version or 1} 版），待批改。',
        type='info', related_type='homework', related_id=hw.id)
    # v5.2 学习闭环：自动判分部分的错题收录 + 知识点掌握度（非关键路径，不阻塞提交）
    try:
        from homework.services import sync_learning_effects
        sync_learning_effects(hw, sub, scope='auto')
    except Exception:
        logger.exception('[homework] 学习闭环联动失败（非关键）hw=%s sub=%s', hw.id, sub.id)
    # v5.8 系列作业：提交即完成当日对应的 DailyTask
    try:
        complete_homework_daily_task(hw, user.id)
    except Exception:
        logger.debug('[homework] 每日任务标记失败（非关键）', exc_info=True)
    # v5.10 作业入账：最终提交发放基础积分（重交幂等，不重复计分）
    try:
        from homework.services import award_homework_submit_points
        award_homework_submit_points(hw, sub)
    except Exception:
        logger.exception('[homework] 提交积分入账失败（非关键）hw=%s sub=%s', hw.id, sub.id)
    return jsonify({'message': '提交成功' + ('（迟交已标记）' if sub.is_late else ''),
                    'submission': sub.to_dict()}), 201

@homework_bp.route('/homeworks/<int:hw_id>/result', methods=['GET'])
def api_result(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or not _in_roster(hw, user.id):
        return jsonify({'message': '作业不存在或未对你发布'}), 404
    sub = _my_submission(hw, user.id)
    if not sub or sub.status == SubmissionStatusEnum.DRAFT:
        return jsonify({'submitted': False, 'homework': hw.to_dict()})
    hq_map = {hq.question_id: hq for hq in hw.hw_questions}
    payload = {'submitted': True, 'homework': hw.to_dict(),
               'submission': sub.to_dict(),
               'answers': [a.to_dict(for_teacher=False,
                                     max_score=hq_map[a.question_id].score if a.question_id in hq_map else None)
                           for a in sub.answers]}
    # v5.3 AI 讲评：班级讲评仅发布后可见；单份讲评批改完成后可见
    class_rec = _get_class_review(hw)
    payload['class_review'] = (class_rec.to_dict(for_student=True)
                               if class_rec and class_rec.published_at else None)
    if sub.status == SubmissionStatusEnum.GRADED:
        own_rec = HomeworkAiReview.query.filter_by(
            homework_id=hw.id, scope_key=f'sub:{sub.id}').first()
        payload['ai_review'] = own_rec.to_dict(for_student=True) if own_rec else None
        # v5.5 互评结果：批改完成后才对本人披露（匿名）
        payload['peer_review'] = peer_review_received(sub)
    else:
        payload['ai_review'] = None
        payload['peer_review'] = None
    return jsonify(payload)