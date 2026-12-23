"""自我学习模块 拆分产物（v8.0 Phase A）：子域 practice。

整段搬移自 api/learning_routes.py L61-L522（6 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 同源常量（database/models.py String(N) 必须同步） ──────────────
_PRACTICE_TITLE_MAX = 100   # PracticeSession.title  String(100)

# ── 自由刷题 ──────────────────────────────────────────────────────

@api_learning_bp.route('/learning/practice/start', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_start():
    """开启一个自由刷题会话，返回本次会话的题目列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if title and len(title) > _PRACTICE_TITLE_MAX:
        return jsonify({'message': f'练习标题长度不能超过 {_PRACTICE_TITLE_MAX} 字符'}), 400
    major_id = data.get('major_id')
    course_id = data.get('course_id')
    chapter_id = data.get('chapter_id')
    knowledge_point_id = data.get('knowledge_point_id')  # 节点练习：按知识点关联表筛题
    count = min(max(int(data.get('count', 10) or 10), 1), 50)

    # v7.50 重做错题：question_ids 指定题号建会话（错题本「重做错题练习」入口），
    # 去重保序上限 50，不存在的题静默跳过（与存量筛选式建会话同一容错风格）
    question_ids = data.get('question_ids')
    if question_ids:
        seen = []
        for i in list(question_ids)[:50]:
            try:
                i = int(i)
            except (TypeError, ValueError):
                continue
            if i not in seen:
                seen.append(i)
        picked = [q for q in (db.session.get(Question, i) for i in seen) if q]
        if not picked:
            return jsonify({'message': '题目不存在或已删除'}), 404
        picked_count = len(picked)
        major_id = major_id or next((q.major_id for q in picked if q.major_id), None)
        course_id = course_id or next((q.course_id for q in picked if q.course_id), None)
    else:
        pool = Question.query
        if major_id:
            pool = pool.filter_by(major_id=major_id)
        if course_id:
            pool = pool.filter_by(course_id=course_id)
        if chapter_id:
            pool = pool.filter_by(chapter_id=chapter_id)
        if knowledge_point_id:
            pool = pool.join(
                question_knowledge_point,
                Question.id == question_knowledge_point.c.question_id,
            ).filter(question_knowledge_point.c.knowledge_point_id == knowledge_point_id)

        available = pool.all()
        if not available:
            return jsonify({'message': '未找到符合条件的题目，请选择不同的筛选条件'}), 404

        picked_count = min(count, len(available))
        import random
        picked = random.sample(available, picked_count)

    session = PracticeSession(
        user_id=user.id, title=title or f'练习 {fmt_local(utcnow(), "%m-%d %H:%M")}',
        major_id=major_id, course_id=course_id,
        questions_count=picked_count,
    )
    db.session.add(session)
    db.session.commit()
    db.session.refresh(session)

    # 预存题目关联到 PracticeAnswer（空答题，供刷新恢复）
    for q in picked:
        db.session.add(PracticeAnswer(session_id=session.id, question_id=q.id))
    db.session.commit()

    return jsonify({
        'session_id': session.id,
        'questions_count': picked_count,
        'questions': [_question_min_dict(q) for q in picked],
        'start_time': iso_local(session.start_time),
    })

@api_learning_bp.route('/learning/practice/<int:session_id>', methods=['GET'])
def api_practice_detail(session_id):
    """查询练习会话详情与答题情况"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    # v7.50 按 id 稳定排序（建会话时逐题插入，id 序即题序），避免重进后题目/答案顺序漂移
    answers = db.session.query(PracticeAnswer).filter_by(session_id=sess.id).order_by(PracticeAnswer.id).all()
    return jsonify({
        'id': sess.id, 'title': sess.title, 'status': sess.status,
        'questions_count': sess.questions_count,
        'correct_count': sess.correct_count,
        # v7.50 detail 与 history 口径对齐：前端已完成视图正确率依赖此字段
        'score_ratio': round((sess.correct_count or 0) / sess.questions_count, 4) if sess.questions_count else 0,
        'total_time_sec': sess.total_time_sec,
        'start_time': iso_local(sess.start_time),
        'end_time': iso_local(sess.end_time) if sess.end_time else None,
        # questions 数组用于前端恢复完整题目（含 options/type）
        'questions': [_question_min_dict(a.question) for a in answers if a.question],
        'answers': [{
            'question_id': a.question_id,
            'question_content': a.question.content if a.question else None,
            'student_answer': a.student_answer,
            'correct_answer': a.question.answer if a.question else None,
            'is_correct': a.is_correct,
            'analysis': a.question.analysis if a.question else None,
        } for a in answers],
    })

@api_learning_bp.route('/learning/practice/<int:session_id>/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_answer(session_id):
    """提交单题作答（练习模式，可反复提交，最后一次覆盖）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404
    if sess.status != 'in_progress':
        return jsonify({'message': '该练习已结束'}), 400

    data = request.get_json(silent=True) or {}
    question_id = data.get('question_id')
    student_answer = (data.get('student_answer') or '').strip()
    time_spent_sec = int(data.get('time_spent_sec', 0) or 0)

    question = db.session.get(Question, question_id)
    if not question:
        return jsonify({'message': '题目不存在'}), 404

    # v4.10 编程题 OJ 自动评测（与考试判分链路一致）：有用例且非空代码直接判 AC/WA，
    # 未作答判 CE；无用例/工具链不可用语言回落原链路（主观题 is_correct=None 待人工）
    oj_info = None
    is_correct = None
    if question.type == 'programming' and getattr(question, 'test_cases', None):
        from oj.services import grade as oj_grade
        if not student_answer:
            oj_info = {'verdict': 'CE', 'passed': 0,
                       'total': len(question.test_cases), 'score_ratio': 0}
            is_correct = False
        else:
            r = oj_grade(student_answer, getattr(question, 'language', None) or 'python', question.test_cases)
            if r['supported']:
                is_correct = r['verdict'] == 'AC'
                oj_info = {'verdict': r['verdict'], 'passed': r['passed'], 'total': r['total'],
                           'score_ratio': round(r['passed'] / r['total'], 4) if r['total'] else 0}
    if is_correct is None:
        is_correct = _check_answer(question.type, student_answer, question.answer)

    pa = PracticeAnswer.query.filter_by(session_id=sess.id, question_id=question_id).first()
    if pa:
        pa.student_answer = student_answer
        pa.is_correct = is_correct
        pa.time_spent_sec = time_spent_sec
        pa.answered_at = utcnow()
    else:
        pa = PracticeAnswer(
            session_id=sess.id, question_id=question_id,
            student_answer=student_answer, is_correct=is_correct,
            time_spent_sec=time_spent_sec,
        )
        db.session.add(pa)

    # 统计练习会话
    existing_answers = PracticeAnswer.query.filter_by(session_id=sess.id).all()
    sess.correct_count = sum(1 for a in existing_answers if a.is_correct)
    sess.total_time_sec = sum((a.time_spent_sec or 0) for a in existing_answers)

    # 掌握度驱动：按本题判分结果更新其关联知识点掌握度（主观题不自动判分则跳过）
    if is_correct is not None:
        kp_ids = eng.kp_ids_of_question(question_id)
        if kp_ids:
            eng.update_mastery(user.id, kp_ids, 1.0 if is_correct else 0.0)

    # 自动收录错题（仅客观题）
    if is_correct is False:
        sync_wrong_from_answers(user.id, 'practice', sess.id,
                                 [(question_id, student_answer, question.answer)])
    # v7.50 重做对题 → 错题本回写已掌握（口径同间隔复习答对，旧版只有复习能置 mastered）
    if is_correct is True:
        wr = WrongAnswerRecord.query.filter_by(user_id=user.id, question_id=question_id).first()
        if wr and not wr.is_mastered:
            wr.is_mastered = True
            wr.mastered_at = utcnow()
    db.session.commit()

    resp = {
        'is_correct': is_correct,
        'correct_answer': question.answer,
        'analysis': question.analysis,
        'knowledge': question.knowledge,
        'type': question.type,
    }
    if oj_info:
        resp['oj'] = oj_info
    return jsonify(resp)

@api_learning_bp.route('/learning/practice/<int:session_id>/submit', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_submit(session_id):
    """结束练习会话：状态置 completed，写 StudyLog"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    sess.status = 'completed'
    sess.end_time = utcnow()

    # 补统计
    pa_list = PracticeAnswer.query.filter_by(session_id=sess.id).all()
    sess.correct_count = sum(1 for a in pa_list if a.is_correct)
    sess.total_time_sec = sum((a.time_spent_sec or 0) for a in pa_list)

    correct = sess.correct_count
    total = sess.questions_count or max(len(pa_list), 1)

    db.session.add(StudyLog(
        user_id=user.id, log_type='practice', reference_id=sess.id,
        total_questions=total, correct_count=correct,
        score_ratio=round(correct / total, 4) if total else 0,
        time_spent_sec=sess.total_time_sec or 0,
        studied_at=utcnow(),
    ))

    # 掌握度二次校准：按本次会话每题对错聚合到其 KP
    from collections import defaultdict
    kp_hits = defaultdict(lambda: [0, 0])  # kp_id -> [correct, total]
    for a in pa_list:
        if a.is_correct is None:
            continue
        for kp in eng.kp_ids_of_question(a.question_id):
            kp_hits[kp][1] += 1
            if a.is_correct:
                kp_hits[kp][0] += 1
    practiced_kps = set(kp_hits.keys())
    for kp, (c, t) in kp_hits.items():
        eng.update_mastery(user.id, [kp], c / t if t else 0)

    # 学习计划任务自动核销 + 打卡（旧题量式字段同步保留）
    newly_done = eng.auto_complete_tasks(user.id, kp_ids=practiced_kps,
                                         practiced_delta=total)
    eng.touch_checkin(user.id, minutes=round((sess.total_time_sec or 0) / 60),
                      tasks_delta=newly_done)

    # 学习计划进度（旧题量式字段，保留兼容）
    if sess.major_id:
        for plan in StudyPlan.query.filter_by(user_id=user.id, status='active').all():
            if plan.major_id and plan.major_id == sess.major_id:
                plan.completed_count = (plan.completed_count or 0) + total
                if plan.completed_count >= plan.target_count:
                    plan.status = 'completed'
                break

    db.session.commit()
    return jsonify({
        'message': '练习完成',
        'correct_count': correct,
        'total': total,
        'score_ratio': round(correct / total, 4) if total else 0,
        'total_time_sec': sess.total_time_sec,
    })

@api_learning_bp.route('/learning/practice/<int:session_id>', methods=['DELETE'])
def api_practice_delete(session_id):
    """删除练习会话"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    db.session.delete(sess)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/practice/history', methods=['GET'])
def api_practice_history():
    """练习历史列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sessions = PracticeSession.query.filter_by(user_id=user.id) \
        .order_by(PracticeSession.start_time.desc()).limit(30).all()

    return jsonify([{
        'id': s.id, 'title': s.title, 'status': s.status,
        'questions_count': s.questions_count,
        'correct_count': s.correct_count,
        'total_time_sec': s.total_time_sec,
        'start_time': iso_local(s.start_time),
        'score_ratio': round(s.correct_count / s.questions_count, 4) if s.questions_count else 0,
        'major_id': s.major_id,
        'course_id': s.course_id,
    } for s in sessions])