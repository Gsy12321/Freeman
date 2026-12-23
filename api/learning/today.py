"""自我学习模块 拆分产物（v8.0 Phase A）：子域 today。

整段搬移自 api/learning_routes.py L69-L6880（14 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


_FOCUS_TOPIC_MAX = 200      # FocusSession.topic       String(200)

_DAILY_TASK_TITLE_MAX = 200 # DailyTask.title          String(200)

# ── 今日学习聚合页 ────────────────────────────────────────────────
@api_learning_bp.route('/learning/today', methods=['GET'])
def api_today():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    now = utcnow()
    today = local_today()

    # 1) 打卡与连击
    streak = eng.compute_streak(user.id, today)
    week = eng.week_checkin_days(user.id, today)
    today_ci = StudyCheckin.query.filter_by(user_id=user.id, day=today).first()

    # 1.1) v4.4 今日专注计时概览（进行中会话 + 今日完成总时长；日窗口与打卡同为本地日历日）
    running_focus = FocusSession.query.filter_by(user_id=user.id, status='running') \
        .order_by(FocusSession.id.desc()).first()
    day_start = local_day_start(today)
    today_focus = FocusSession.query.filter_by(user_id=user.id, status='finished') \
        .filter(FocusSession.started_at >= day_start,
                FocusSession.started_at < day_start + timedelta(days=1)).all()
    focus_today_sec = sum(f.actual_sec or 0 for f in today_focus)

    # 2) 今日待办任务：active 计划未完成任务。v7.43 方案 A2：逾期优先 + 截止日升序
    #    （以前无排序取前 8，computed 了 overdue 却不置顶，逾期任务反而可能被截断看不见）
    plans = StudyPlan.query.filter_by(user_id=user.id, status='active').all()
    todo = []
    todo_total = 0
    for p in plans:
        for t in p.tasks:
            if t.status != 'done':
                todo_total += 1
                todo.append({
                    'task_id': t.id, 'plan_id': p.id, 'plan_title': p.title,
                    'title': t.title, 'task_type': t.task_type,
                    'knowledge_point_id': t.knowledge_point_id,
                    'question_count': t.question_count,
                    'progress_count': t.progress_count or 0,
                    'estimated_minutes': t.estimated_minutes,
                    'due_date': t.due_date.isoformat() if t.due_date else None,
                    'overdue': bool(t.due_date and t.due_date < today),
                })
    todo.sort(key=lambda x: (not x['overdue'],
                             x['due_date'] or '9999-12-31', x['task_id']))
    todo = todo[:8]

    # 2.1) v7.43 方案 A2：任务↔资料互认（material.task_id 外键 v7.9 就建好了，今日页一直没接）。
    #      一次 GROUP BY 批量计数后回填，严禁循环查询。
    if todo:
        mat_rows = db.session.query(StudyMaterial.task_id, func.count(StudyMaterial.id)) \
            .filter(StudyMaterial.user_id == user.id, StudyMaterial.status == 'active',
                    StudyMaterial.task_id.in_([x['task_id'] for x in todo])) \
            .group_by(StudyMaterial.task_id).all()
        mat_by_task = dict(mat_rows)
        for x in todo:
            x['material_count'] = mat_by_task.get(x['task_id'], 0)

    # 2.2) v7.43 方案 A2：我的知识资产概览——今日学习页以前只能看到任务，
    #      看不到自己沉淀的资料；最近 3 份 + 今日/近7天产出计数（单用户索引查询）。
    day_start_dt = day_start
    week_start = day_start - timedelta(days=6)
    recent_rows = StudyMaterial.query.filter_by(user_id=user.id, status='active') \
        .order_by(StudyMaterial.updated_at.desc()).limit(30).all()
    from ai_service import material_kind_name
    recent_materials = [{'id': m.id, 'kind': m.kind,
                         'kind_name': material_kind_name(m.kind), 'title': m.title,
                         'updated_at': iso_local(m.updated_at)} for m in recent_rows[:3]]
    material_stats = {
        'total': StudyMaterial.query.filter_by(user_id=user.id, status='active').count(),
        'today_new': sum(1 for m in recent_rows if m.created_at and m.created_at >= day_start_dt),
        'week_new': sum(1 for m in recent_rows if m.created_at and m.created_at >= week_start),
    }

    # 3) 到期复习队列（前 10 概览，完整队列走 /reviews/due）
    due_items = ReviewItem.query.filter_by(user_id=user.id, status='pending') \
        .filter(ReviewItem.due_at <= now).order_by(ReviewItem.due_at.asc()).limit(10).all()
    due_reviews = [{
        'review_id': r.id, 'question_id': r.question_id,
        'question_content': r.question.content if r.question else None,
        'question_type': r.question.type if r.question else None,
        'source_type': r.source_type,
    } for r in due_items]
    due_count = eng.due_review_count(user.id, now)

    # 4) 当前在读路径的下一个未掌握节点
    next_node = None
    enr = UserPathEnrollment.query.filter_by(user_id=user.id, status='active') \
        .order_by(UserPathEnrollment.enrolled_at.desc()).first()
    if enr:
        nid = enr.current_node_id
        if nid:
            node = db.session.get(LearningPathNode, nid)
            if node:
                next_node = {
                    'enrollment_id': enr.id, 'path_id': enr.path_id,
                    'path_title': enr.path.title if enr.path else None,
                    'node_id': node.id,
                    'title': (node.knowledge_point.name if node.knowledge_point_id and node.knowledge_point
                              else (node.chapter.name if node.chapter_id and node.chapter else '未命名节点')),
                    'order_num': node.order_num,
                }

    # 5) 每日任务（用户自建 + AI 建议采纳）
    daily_tasks = DailyTask.query.filter_by(user_id=user.id, day=today) \
        .order_by(DailyTask.id).all()

    # 6) 薄弱知识点自适应推荐：推已有题（非动态生成），异常不阻断整页
    try:
        weak_recommendations = eng.recommend_practice_questions(user.id, limit=5)
    except Exception:  # noqa: BLE001 推荐为非关键路径
        logger.exception('薄弱点推荐失败 user_id=%s', user.id)
        weak_recommendations = []

    return jsonify({
        'date': today.isoformat(),
        'streak_days': streak,
        'checked_in_today': bool(today_ci),
        'today_minutes': (today_ci.minutes if today_ci else 0),
        'today_mood': today_ci.mood if today_ci else None,
        'today_note': today_ci.content if today_ci else None,
        'focus_today_sec': focus_today_sec,
        'running_focus': _focus_to_dict(running_focus) if running_focus else None,
        'week_days': week,
        'todo_tasks': todo,
        'todo_total': todo_total,
        'recent_materials': recent_materials,
        'material_stats': material_stats,
        'daily_tasks': [_daily_task_to_dict(t) for t in daily_tasks],
        'due_reviews': due_reviews,
        'due_review_count': due_count,
        'next_node': next_node,
        'active_plans': len(plans),
        'weak_recommendations': weak_recommendations,
    })

# ── 每日任务（用户自建 + AI 学习建议） ────────────────────────────

def _daily_task_to_dict(t):
    return {'id': t.id, 'day': t.day.isoformat(), 'title': t.title,
            'source': t.source, 'status': t.status,
            'done_at': iso_local(t.done_at) if t.done_at else None}

def _parse_day(raw):
    """解析 YYYY-MM-DD；缺省/非法均回退到今天"""
    if raw:
        try:
            return date.fromisoformat(raw)
        except (ValueError, TypeError):
            pass
    return local_today()

def _today_snapshot(user):
    """聚合用户学习现状：返回（供 AI 的上下文文本，规则兑底建议列表）"""
    now = utcnow()
    today = local_today()
    lines = []
    fallback = []

    streak = eng.compute_streak(user.id, today)
    checked = StudyCheckin.query.filter_by(user_id=user.id, day=today).first() is not None
    lines.append(f"连续学习打卡 {streak} 天，今日{'已' if checked else '未'}打卡")
    if not checked:
        fallback.append("做 10 道自由刷题，完成今日打卡")

    due = eng.due_review_count(user.id, now)
    if due:
        lines.append(f"今日到期复习题 {due} 道")
        fallback.append(f"完成 {min(due, 20)} 道到期复习题")

    plans = StudyPlan.query.filter_by(user_id=user.id, status='active').all()
    todo_titles = [t.title for p in plans for t in p.tasks if t.status != 'done'][:5]
    if todo_titles:
        lines.append("学习计划未完成任务：" + "；".join(todo_titles))
        fallback.append(f"推进计划任务：{todo_titles[0][:30]}")

    enr = UserPathEnrollment.query.filter_by(user_id=user.id, status='active') \
        .order_by(UserPathEnrollment.enrolled_at.desc()).first()
    if enr and enr.current_node_id:
        node = db.session.get(LearningPathNode, enr.current_node_id)
        if node:
            name = (node.knowledge_point.name if node.knowledge_point_id and node.knowledge_point
                    else (node.chapter.name if node.chapter_id and node.chapter else '未命名节点'))
            lines.append(f"在读路径「{enr.path.title if enr.path else ''}」下一个节点：{name}")
            fallback.append(f"学完路径节点「{name[:20]}」")

    # 遗忘风险知识点：原始掌握达标但衰减跌破警戒线
    risks = []
    for m in KnowledgeMastery.query.filter_by(user_id=user.id) \
            .filter(KnowledgeMastery.level >= eng.DECAY_RISK_RAW).all():
        if eng.decayed_level(m.level, m.last_verified_at, now) < eng.DECAY_RISK_SHOWN:
            kp = db.session.get(KnowledgePoint, m.knowledge_point_id)
            if kp:
                risks.append(kp.name)
    if risks:
        lines.append("遗忘风险知识点：" + "；".join(risks[:5]))
        fallback.append(f"复刷遗忘风险知识点：{risks[0][:30]}")

    if not lines:
        lines.append("近期无活跃学习数据，建议从选一条专业学习路径开始")
        fallback.append("挑选一条专业学习路径并开始首个节点")
    fallback.append("自由刷题 15 分钟并整理错题笔记")
    return "\n".join(lines), fallback[:5]

@api_learning_bp.route('/learning/daily-tasks', methods=['GET'])
def api_daily_task_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    day = _parse_day(request.args.get('date'))
    items = DailyTask.query.filter_by(user_id=user.id, day=day) \
        .order_by(DailyTask.id).all()
    return jsonify({'day': day.isoformat(),
                    'items': [_daily_task_to_dict(t) for t in items]})

@api_learning_bp.route('/learning/daily-tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '任务标题不能为空'}), 400
    if len(title) > _DAILY_TASK_TITLE_MAX:
        return jsonify({'message': f'任务标题长度不能超过 {_DAILY_TASK_TITLE_MAX} 字符'}), 400
    t = DailyTask(user_id=user.id, day=_parse_day(data.get('date')),
                  title=title, source='manual')
    db.session.add(t)
    db.session.commit()
    return jsonify({'message': '已添加', 'task': _daily_task_to_dict(t)})

@api_learning_bp.route('/learning/daily-tasks/<int:tid>/toggle', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_toggle(tid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    t = db.session.get(DailyTask, tid)
    if not t or t.user_id != user.id:
        return jsonify({'message': '任务不存在'}), 404
    if t.status == 'done':
        t.status = 'pending'
        t.done_at = None
    else:
        t.status = 'done'
        t.done_at = utcnow()
        # 完成当日任务计一次有效学习（打卡 tasks_done 累加）
        if t.day == local_today():
            eng.touch_checkin(user.id, tasks_delta=1)
    db.session.commit()
    return jsonify({'message': '已更新', 'status': t.status})

@api_learning_bp.route('/learning/daily-tasks/<int:tid>', methods=['DELETE'])
def api_daily_task_delete(tid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    t = db.session.get(DailyTask, tid)
    if not t or t.user_id != user.id:
        return jsonify({'message': '任务不存在'}), 404
    db.session.delete(t)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/daily-tasks/ai-suggest', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_daily_task_ai_suggest():
    """AI 学习建议：基于今日学习状态生成任务建议（不直接入库，前端勾选后 batch 采纳）；
    AI 不可用时降级为规则建议"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    context, fallback = _today_snapshot(user)
    source = 'rule'
    suggestions = fallback
    try:
        from ai_service import ai_suggest_daily_tasks
        suggestions = ai_suggest_daily_tasks(db.session, context)
        source = 'ai'
    except Exception:
        logger.exception('AI 每日任务建议失败，降级规则建议')
    return jsonify({'basis': context, 'suggestions': suggestions, 'source': source})

@api_learning_bp.route('/learning/daily-tasks/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_batch():
    """批量采纳建议（source=ai）：按天去重，单次上限 10 条"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    items = data.get('items')
    if not isinstance(items, list) or not items:
        return jsonify({'message': '请提供 items 建议列表'}), 400
    day = _parse_day(data.get('date'))
    existing = {t.title for t in DailyTask.query.filter_by(user_id=user.id, day=day).all()}
    added = 0
    for raw in items[:10]:
        title = str(raw or '').strip()[:200]
        if not title or title in existing:
            continue
        db.session.add(DailyTask(user_id=user.id, day=day, title=title, source='ai'))
        existing.add(title)
        added += 1
    db.session.commit()
    out = DailyTask.query.filter_by(user_id=user.id, day=day).order_by(DailyTask.id).all()
    return jsonify({'added': added, 'items': [_daily_task_to_dict(t) for t in out]})

# ── 间隔复习 ──────────────────────────────────────────────────────
@api_learning_bp.route('/learning/reviews/due', methods=['GET'])
def api_reviews_due():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    now = utcnow()
    base = ReviewItem.query.filter_by(user_id=user.id, status='pending') \
        .filter(ReviewItem.due_at <= now)
    # v7.53：知识点页的「⚠ 需温习」要只温习这一节到期的题。复习卡是按**题目**存的
    # （`_question_min_dict` 不下发 kp），故经 KP↔题目关联表反查题目集合再过滤；
    # total 必须与 items 同口径，否则页面会报「还有 N 题」却一道列不出来。
    # 不带该参数时 base 与原实现等价（total 仍等于 eng.due_review_count 的同源计数）。
    kp_id = request.args.get('knowledge_point_id', type=int)
    if kp_id:
        qids = [row[0] for row in db.session.query(question_knowledge_point.c.question_id)
                .filter(question_knowledge_point.c.knowledge_point_id == kp_id).all()]
        if not qids:
            return jsonify({'total': 0, 'items': [], 'knowledge_point_id': kp_id})
        base = base.filter(ReviewItem.question_id.in_(qids))
    items = base.order_by(ReviewItem.due_at.asc()).limit(20).all()
    return jsonify({
        'total': base.count(),
        'items': [{
            'review_id': r.id,
            'question': _question_min_dict(r.question) if r.question else None,
            'interval_days': r.interval_days, 'repetitions': r.repetitions,
            'source_type': r.source_type,
            'due_at': iso_local(r.due_at),
        } for r in items]
    })

@api_learning_bp.route('/learning/reviews/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_review_answer():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    ri = db.session.get(ReviewItem, data.get('review_id'))
    if not ri or ri.user_id != user.id:
        return jsonify({'message': '复习卡不存在'}), 404
    q = db.session.get(Question, ri.question_id)
    if not q:
        return jsonify({'message': '题目不存在'}), 404

    student_answer = (data.get('student_answer') or '').strip()
    is_correct = _check_answer(q.type, student_answer, q.answer)
    # 主观题无法本地判分：前端须回传 self_correct（自评），否则拒绝
    if is_correct is None:
        self_correct = data.get('self_correct')
        if self_correct is None:
            return jsonify({'message': '主观题请自评（self_correct true/false）'}), 400
        is_correct = bool(self_correct)

    eng.schedule_next_review(ri, is_correct)

    # 掌握度 + 错题本联动
    kp_ids = eng.kp_ids_of_question(q.id)
    if kp_ids:
        eng.update_mastery(user.id, kp_ids, 1.0 if is_correct else 0.0)
    if is_correct:
        wr = WrongAnswerRecord.query.filter_by(user_id=user.id, question_id=q.id).first()
        if wr and not wr.is_mastered:
            wr.is_mastered = True
            wr.mastered_at = utcnow()
    eng.touch_checkin(user.id)
    db.session.commit()

    return jsonify({
        'is_correct': is_correct,
        'correct_answer': q.answer,
        'analysis': q.analysis,
        'next_interval_days': ri.interval_days,
        'next_due_at': iso_local(ri.due_at),
        'status': ri.status,
        'repetitions': ri.repetitions,
    })

# ── 专注计时（番茄钟/正计时） ──────────────────────────────────

_FOCUS_MAX_MIN = 180   # 单次计划上限 3 小时

def _focus_to_dict(f):
    elapsed = None
    if f.status == 'running' and f.started_at:
        elapsed = max(0, int((utcnow() - f.started_at).total_seconds()))
    return {'id': f.id, 'topic': f.topic, 'mode': f.mode,
            'planned_min': f.planned_min, 'actual_sec': f.actual_sec,
            'status': f.status, 'elapsed_sec': elapsed,
            'started_at': iso_local(f.started_at),
            'ended_at': iso_local(f.ended_at) if f.ended_at else None}

@api_learning_bp.route('/learning/focus/sessions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_focus_start():
    """开始专注会话：已有进行中会话则自动作废（dropped）后新建"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    mode = data.get('mode') if data.get('mode') in ('pomodoro', 'stopwatch') else 'pomodoro'
    try:
        planned = int(data.get('planned_min') or 25)
    except (TypeError, ValueError):
        planned = 25
    planned = max(1, min(planned, _FOCUS_MAX_MIN))
    topic = str(data.get('topic') or '').strip() or None
    if topic and len(topic) > _FOCUS_TOPIC_MAX:
        return jsonify({'message': f'专注主题长度不能超过 {_FOCUS_TOPIC_MAX} 字符'}), 400

    stale = FocusSession.query.filter_by(user_id=user.id, status='running').all()
    now = utcnow()
    for s in stale:
        s.status = 'dropped'
        s.actual_sec = max(0, int((now - s.started_at).total_seconds()))
        s.ended_at = now
    f = FocusSession(user_id=user.id, topic=topic,
                     mode=mode, planned_min=planned)
    db.session.add(f)
    db.session.commit()
    return jsonify({'message': '已开始', 'session': _focus_to_dict(f)})

@api_learning_bp.route('/learning/focus/sessions/<int:fid>/finish', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_focus_finish(fid):
    """结束专注会话：服务端按起止时间结算时长；有效专注（≥1分钟）计入当日打卡分钟数"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(FocusSession, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '专注会话不存在'}), 404
    if f.status != 'running':
        return jsonify({'message': '该会话已结束', 'session': _focus_to_dict(f)})
    data = request.get_json(silent=True) or {}
    abort_early = bool(data.get('abandoned'))
    now = utcnow()
    f.actual_sec = max(0, int((now - f.started_at).total_seconds()))
    f.ended_at = now
    f.status = 'dropped' if abort_early else 'finished'
    minutes = f.actual_sec // 60
    if f.status == 'finished' and minutes >= 1:
        eng.touch_checkin(user.id, minutes=minutes)
    db.session.commit()
    return jsonify({'message': '已结束', 'session': _focus_to_dict(f),
                    'checkin_minutes': minutes if f.status == 'finished' else 0})

@api_learning_bp.route('/learning/focus/stats', methods=['GET'])
def api_focus_stats():
    """近 N 日专注时长统计（默认 14 天）：每日分钟数 + 计划达成率"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    try:
        days = max(1, min(int(request.args.get('days') or 14), 90))
    except (TypeError, ValueError):
        days = 14
    since = utcnow() - timedelta(days=days)
    items = FocusSession.query.filter_by(user_id=user.id, status='finished') \
        .filter(FocusSession.started_at >= since).all()
    per_day = defaultdict(lambda: {'sec': 0, 'planned_sec': 0, 'sessions': 0})
    for f in items:
        # 与打卡一致：UTC 日口径
        key = f.started_at.astimezone(timezone.utc).date().isoformat() if f.started_at else None
        if not key:
            continue
        per_day[key]['sec'] += f.actual_sec or 0
        per_day[key]['planned_sec'] += (f.planned_min or 0) * 60
        per_day[key]['sessions'] += 1
    total_sec = sum(v['sec'] for v in per_day.values())
    return jsonify({'days': days, 'total_min': total_sec // 60,
                    'per_day': [{'day': k, 'minutes': v['sec'] // 60,
                                 'planned_minutes': v['planned_sec'] // 60,
                                 'sessions': v['sessions']} for k, v in sorted(per_day.items())]})

# ── 打卡心情与日志 ──────────────────────────────────────

_MOODS = ('happy', 'calm', 'tired', 'frustrated')

@api_learning_bp.route('/learning/checkin-feel', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_checkin_feel():
    """提交/更新今日打卡心情与总结（行为打卡之外的主动记录，可反复修改）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    mood = str(data.get('mood') or '').strip()
    content = str(data.get('content') or '').strip()
    if mood and mood not in _MOODS:
        return jsonify({'message': '心情取值不合法'}), 400
    if len(content) > 1000:
        return jsonify({'message': '今日总结不能超过 1000 字'}), 400
    if not mood and not content:
        return jsonify({'message': '请至少选择心情或填写总结'}), 400
    c = eng.touch_checkin(user.id)
    if mood:
        c.mood = mood
    if content:
        c.content = content[:1000]
    db.session.commit()
    return jsonify({'message': '已记录', 'day': c.day.isoformat(),
                    'mood': c.mood, 'content': c.content})

@api_learning_bp.route('/learning/checkin-calendar', methods=['GET'])
def api_checkin_calendar():
    """月度打卡日历：每日分钟数/心情/是否打卡，驱动热力图与心情趋势"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    raw = request.args.get('month') or local_today().strftime('%Y-%m')
    try:
        y, m = (int(x) for x in raw.split('-')[:2])
        first = date(y, m, 1)
    except (ValueError, TypeError):
        return jsonify({'message': 'month 格式应为 YYYY-MM'}), 400
    nxt = date(y + (m == 12), (m % 12) + 1, 1)
    rows = StudyCheckin.query.filter_by(user_id=user.id) \
        .filter(StudyCheckin.day >= first, StudyCheckin.day < nxt).all()
    return jsonify({'month': raw, 'days': [{
        'day': c.day.isoformat(), 'minutes': c.minutes or 0,
        'tasks_done': c.tasks_done or 0, 'mood': c.mood,
        'content': (c.content or '')[:120] or None,
    } for c in sorted(rows, key=lambda x: x.day)]})