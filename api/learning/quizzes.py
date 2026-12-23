"""自我学习模块 拆分产物（v8.0 Phase A）：子域 quizzes。

整段搬移自 api/learning_routes.py L4826-L5043（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 节点小测 / 路径终测 ───────────────────────────

def _kp_objective_question_ids(kp_id, limit):
    ids = [row[0] for row in db.session.query(question_knowledge_point.c.question_id)
           .filter(question_knowledge_point.c.knowledge_point_id == kp_id).all()]
    qs = Question.query.filter(Question.id.in_(ids), Question.type.in_(_OBJECTIVE_TYPES)).all() \
        if ids else []
    import random
    random.shuffle(qs)
    return [q.id for q in qs[:limit]]

@api_learning_bp.route('/learning/quizzes/start', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_start():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    node_id = data.get('node_id')
    path_id = data.get('path_id')

    question_ids = []
    if node_id:
        node = db.session.get(LearningPathNode, node_id)
        if not node:
            return jsonify({'message': '节点不存在'}), 404
        if not node.knowledge_point_id:
            return jsonify({'message': '章节型节点不支持小测，请用配套练习'}), 400
        question_ids = _kp_objective_question_ids(node.knowledge_point_id, 8)
        if len(question_ids) < 3:
            return jsonify({'message': '该知识点关联客观题不足 3 道，暂不能组卷小测'}), 409
        scope_type, path_id_ = 'node', node.path_id
    elif path_id:
        path = db.session.get(LearningPath, path_id)
        if not path:
            return jsonify({'message': '学习路径不存在'}), 404
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
        if not enr:
            return jsonify({'message': '请先加入该学习路径'}), 400
        seen = set()
        for n in path.nodes:
            if n.role != 'core' or not n.knowledge_point_id:
                continue
            for qid in _kp_objective_question_ids(n.knowledge_point_id, 2):
                if qid not in seen:
                    seen.add(qid)
                    question_ids.append(qid)
        if len(question_ids) < 3:
            return jsonify({'message': '路径核心知识点客观题不足，暂不能生成终测'}), 409
        question_ids = question_ids[:20]
        scope_type, path_id_ = 'path_final', path_id
    else:
        return jsonify({'message': '需提供 node_id 或 path_id'}), 400

    attempt = QuizAttempt(user_id=user.id, scope_type=scope_type,
                         node_id=node_id, path_id=path_id_,
                         question_ids=question_ids, questions_count=len(question_ids))
    db.session.add(attempt)
    db.session.commit()

    qs = Question.query.filter(Question.id.in_(question_ids)).all()
    qmap = {q.id: q for q in qs}
    ordered = [qmap[qid] for qid in question_ids if qid in qmap]
    return jsonify({
        'attempt_id': attempt.id, 'scope_type': scope_type,
        'questions': [_question_min_dict(q) for q in ordered],
    })

@api_learning_bp.route('/learning/quizzes/<int:attempt_id>/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_answer(attempt_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    att = db.session.get(QuizAttempt, attempt_id)
    if not att or att.user_id != user.id:
        return jsonify({'message': '小测不存在'}), 404
    if att.status != 'in_progress':
        return jsonify({'message': '该小测已交卷'}), 400

    data = request.get_json(silent=True) or {}
    q = db.session.get(Question, data.get('question_id'))
    if not q or q.id not in (att.question_ids or []):
        return jsonify({'message': '题目不在本次小测范围'}), 400

    student_answer = (data.get('student_answer') or '').strip()
    is_correct = _check_answer(q.type, student_answer, q.answer)

    qa = QuizAttemptAnswer.query.filter_by(attempt_id=att.id, question_id=q.id).first()
    if qa:
        qa.student_answer, qa.is_correct, qa.answered_at = student_answer, is_correct, utcnow()
    else:
        db.session.add(QuizAttemptAnswer(attempt_id=att.id, question_id=q.id,
                                        student_answer=student_answer, is_correct=is_correct))
    db.session.commit()
    return jsonify({'is_correct': is_correct, 'question_id': q.id})

@api_learning_bp.route('/learning/quizzes/<int:attempt_id>/submit', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_submit(attempt_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    att = db.session.get(QuizAttempt, attempt_id)
    if not att or att.user_id != user.id:
        return jsonify({'message': '小测不存在'}), 404
    if att.status == 'completed':
        return jsonify({'message': '已交卷', 'score_ratio': att.score_ratio,
                       'passed': (att.score_ratio or 0) >= eng.PASS_RATIO})

    answers = QuizAttemptAnswer.query.filter_by(attempt_id=att.id).all()
    answered_ids = {a.question_id for a in answers}
    total = att.questions_count or len(att.question_ids or [])
    correct = sum(1 for a in answers if a.is_correct)
    # 未作答的题计入总题数（得 0）
    ratio = round(correct / total, 4) if total else 0
    passed = ratio >= eng.PASS_RATIO

    att.correct_count = correct
    att.score_ratio = ratio
    att.status = 'completed'
    att.completed_at = utcnow()

    # 逐题更新掌握度
    from collections import defaultdict
    kp_hits = defaultdict(lambda: [0, 0])
    for a in answers:
        if a.is_correct is None:
            continue
        for kp in eng.kp_ids_of_question(a.question_id):
            kp_hits[kp][1] += 1
            if a.is_correct:
                kp_hits[kp][0] += 1
    for kp, (c, t) in kp_hits.items():
        eng.update_mastery(user.id, [kp], c / t if t else 0)

    node_title = None
    enrolled_completed = False
    if att.scope_type == 'node' and att.node_id:
        node = db.session.get(LearningPathNode, att.node_id)
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=att.path_id).first()
        if node and enr and passed:
            _apply_node_status(user, enr, node, 'mastered')
            node_title = node.knowledge_point.name if node.knowledge_point else None
    elif att.scope_type == 'path_final' and passed:
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=att.path_id).first()
        if enr and enr.status == 'completed':
            cert = _issue_certificate(user, att.path_id, ratio)
            enrolled_completed = bool(cert)

    eng.auto_complete_tasks(user.id, kp_ids=set(kp_hits.keys()))
    eng.touch_checkin(user.id)
    db.session.commit()

    return jsonify({
        'message': '已交卷', 'correct_count': correct, 'total': total,
        'score_ratio': ratio, 'passed': passed,
        'node_title': node_title,
        'certificate_issued': enrolled_completed,
    })

@api_learning_bp.route('/learning/quizzes/attempts', methods=['GET'])
def api_quiz_attempts():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    scope = request.args.get('scope_type')
    q = QuizAttempt.query.filter_by(user_id=user.id)
    if scope:
        q = q.filter_by(scope_type=scope)
    items = q.order_by(QuizAttempt.started_at.desc()).limit(30).all()
    return jsonify([{
        'id': a.id, 'scope_type': a.scope_type, 'node_id': a.node_id,
        'path_id': a.path_id, 'status': a.status,
        'correct_count': a.correct_count, 'questions_count': a.questions_count,
        'score_ratio': a.score_ratio,
        'passed': (a.score_ratio or 0) >= eng.PASS_RATIO,
        'started_at': iso_local(a.started_at), 'completed_at': iso_local(a.completed_at) if a.completed_at else None,
    } for a in items])

def _issue_certificate(user, path_id, final_score):
    """颁发路径证书（幂等）：已存在则只更新最高终测分，返回证书或 None"""
    path = db.session.get(LearningPath, path_id)
    if not path:
        return None
    cert = PathCertificate.query.filter_by(user_id=user.id, path_id=path_id).first()
    kps = {n.knowledge_point_id for n in path.nodes if n.knowledge_point_id}
    minutes = sum((p.time_spent_sec or 0) for p in UserNodeProgress.query.filter_by(
        user_id=user.id, path_id=path_id).all()) // 60
    summary = {
        'path_title': path.title,
        'major_name': path.major.name if path.major else None,
        'nodes': len(path.nodes), 'kps': len(kps), 'minutes': minutes,
        'earned_date': local_today().isoformat(),
    }
    if cert:
        if (final_score or 0) > (cert.final_score or 0):
            cert.final_score = final_score
            cert.summary = summary
        return cert
    cert = PathCertificate(user_id=user.id, path_id=path_id,
                          serial_no=eng.gen_serial_no(), final_score=final_score,
                          summary=summary)
    db.session.add(cert)
    db.session.flush()
    try:
        create_notification(user.id, f'恭喜获得结业证书：{path.title}',
                           f'您已完成学习路径「{path.title}」并通过结业测评（{round((final_score or 0)*100)}%）。',
                           type='success', related_type='certificate', related_id=cert.id, commit=False)
    except Exception:
        logger.exception('证书通知创建失败')
    return cert