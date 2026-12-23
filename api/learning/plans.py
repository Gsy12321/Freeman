"""自我学习模块 拆分产物（v8.0 Phase A）：子域 plans。

整段搬移自 api/learning_routes.py L63-L2414（15 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


_PLAN_TITLE_MAX = 100       # StudyPlan.title         String(100)

# ── 学习计划（任务清单式：计划 = 多个可打卡的具体任务） ────────────

_TASK_TYPES = ('knowledge_point', 'resource', 'practice', 'custom')

def _task_to_dict(t, kp_paths=None):
    kp = t.knowledge_point
    return {
        'id': t.id, 'plan_id': t.plan_id, 'title': t.title,
        'task_type': t.task_type,
        'knowledge_point_id': t.knowledge_point_id,
        'knowledge_point_name': kp.name if kp else None,
        'question_count': t.question_count,
        'progress_count': t.progress_count or 0,
        'auto_done': bool(t.auto_done),
        'estimated_minutes': t.estimated_minutes,
        'due_date': t.due_date.isoformat() if t.due_date else None,
        'overdue': bool(t.due_date and t.status != 'done' and t.due_date < local_today()),
        'status': t.status,
        'done_at': iso_local(t.done_at) if t.done_at else None,
        'order_num': t.order_num,
        # v7.43 方案 A7一期：任务KP反查所在路径，计划卡上给「🛤 路径」互认入口
        'in_paths': (kp_paths or {}).get(t.knowledge_point_id, []),
    }

def _plan_to_dict(p, kp_paths=None):
    tasks = p.tasks
    done = sum(1 for t in tasks if t.status == 'done')
    total = len(tasks)
    # 全部任务完成 → 计划自动标记完成（仅 active 状态流转，paused 不动）
    if total and done == total and p.status == 'active':
        p.status = 'completed'
    elif total and done < total and p.status == 'completed':
        p.status = 'active'
    # 时间进度（供前端时间轴双条对比）与落后预警：时间进度超出完成率 30 个百分点以上
    today = local_today()
    time_pct = None
    if p.start_date and p.end_date:
        span = (p.end_date - p.start_date).days
        if span > 0:
            time_pct = min(100, max(0, round((today - p.start_date).days / span * 100)))
    lagging = bool(p.status == 'active' and total and time_pct is not None
                   and time_pct - round(done / total * 100) > 30)
    # 近 14 天完成热力点（按任务 done_at 聚合）与逾期任务数
    heat = {}
    overdue_count = 0
    for t in tasks:
        if t.status == 'done' and t.done_at:
            d = local_date(t.done_at)
            if today - timedelta(days=13) <= d <= today:
                key = d.isoformat()
                heat[key] = heat.get(key, 0) + 1
        if t.due_date and t.status != 'done' and t.due_date < today:
            overdue_count += 1
    return {
        'id': p.id, 'title': p.title, 'description': p.description,
        'status': p.status,
        'tasks_done': done, 'tasks_total': total,
        'progress': round(done / total * 100, 1) if total else 0,
        'lagging': lagging,
        'time_pct': time_pct,
        'heat': heat,
        'overdue_count': overdue_count,
        'total_minutes': sum(t.estimated_minutes or 0 for t in tasks),
        'start_date': p.start_date.isoformat() if p.start_date else None,
        'end_date': p.end_date.isoformat() if p.end_date else None,
        'created_at': iso_local(p.created_at),
        'tasks': [_task_to_dict(t, kp_paths) for t in tasks],
    }

@api_learning_bp.route('/learning/plans', methods=['GET'])
def api_plan_list():
    """学习计划列表（含任务清单与打卡进度）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plans = StudyPlan.query.filter_by(user_id=user.id) \
        .order_by(StudyPlan.created_at.desc()).all()
    # v7.43 方案 A7一期：全部任务一次 IN 批量反查所在路径（_kp_path_map），严禁逐任务查
    kp_paths = _kp_path_map([t.knowledge_point_id for p in plans for t in p.tasks])
    out = []
    changed = False
    for p in plans:
        d = _plan_to_dict(p, kp_paths)  # 内部会按任务实况流转 plan.status
        if p in db.session.dirty:
            changed = True
        out.append(d)
    if changed:
        db.session.commit()
    return jsonify(out)

@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['GET'])
def api_plan_detail(plan_id):
    """单份计划详情（供 /learning/plan?plan=id 深链直达，字段与列表项一致）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    # 计划是私人账本，别人的 id 与不存在同返回，不泄漏标题
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    d = _plan_to_dict(plan, _kp_path_map([t.knowledge_point_id for t in plan.tasks]))
    if plan in db.session.dirty:
        db.session.commit()   # 同上：任务全完时这里会落库状态流转
    return jsonify(d)

@api_learning_bp.route('/learning/plans', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_create():
    """创建学习计划（任务清单式：标题+日期+描述，任务后续添加/从路径导入）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    start_raw = data.get('start_date')
    try:
        start_date = date.fromisoformat(start_raw) if start_raw else local_today()
    except (ValueError, TypeError):
        start_date = local_today()
    end_date = None
    if data.get('end_date'):
        try:
            end_date = date.fromisoformat(data['end_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '结束日期格式错误'}), 400

    raw_title = (data.get('title') or '').strip()
    if raw_title and len(raw_title) > _PLAN_TITLE_MAX:
        return jsonify({'message': f'学习计划标题长度不能超过 {_PLAN_TITLE_MAX} 字符'}), 400
    plan = StudyPlan(
        user_id=user.id,
        title=raw_title or '未命名计划',
        description=(data.get('description') or '').strip() or None,
        start_date=start_date,
        end_date=end_date,
        status='active',
    )
    db.session.add(plan)
    db.session.commit()
    return jsonify({'id': plan.id, 'message': '创建成功'})

@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['PUT'])
def api_plan_update(plan_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = (data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '标题不能为空'}), 400
        if len(title) > _PLAN_TITLE_MAX:
            return jsonify({'message': f'学习计划标题长度不能超过 {_PLAN_TITLE_MAX} 字符'}), 400
        plan.title = title
    if 'description' in data:
        plan.description = data['description']
    if data.get('start_date'):
        try:
            plan.start_date = date.fromisoformat(data['start_date'])
        except ValueError:
            return jsonify({'message': '开始日期格式错误'}), 400
    if 'end_date' in data:
        if data['end_date']:
            try:
                plan.end_date = date.fromisoformat(data['end_date'])
            except ValueError:
                return jsonify({'message': '结束日期格式错误'}), 400
        else:
            plan.end_date = None
    db.session.commit()
    return jsonify({'message': '已更新'})

@api_learning_bp.route('/learning/plans/<int:plan_id>/pause', methods=['POST'])
def api_plan_pause(plan_id):
    """暂停/恢复学习计划"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    if plan.status == 'active':
        plan.status = 'paused'
    elif plan.status == 'paused':
        tasks = plan.tasks
        done = sum(1 for t in tasks if t.status == 'done')
        plan.status = 'completed' if (tasks and done == len(tasks)) else 'active'
    db.session.commit()
    return jsonify({'status': plan.status})

@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['DELETE'])
def api_plan_delete(plan_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    # v7.9 之后 study_material/material_gen_job 反向指着计划与任务，不清会让 PG 直接
    # 拒绝删除（文档本身保留，只摘反链）
    from ai_service import purge_refs
    purge_refs(plan_id, [t.id for t in (plan.tasks or [])])
    db.session.delete(plan)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_create(plan_id):
    """给计划添加一个任务条目"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    task_type = data.get('task_type', 'custom')
    if not title:
        return jsonify({'message': '任务标题不能为空'}), 400
    if task_type not in _TASK_TYPES:
        return jsonify({'message': '无效的任务类型'}), 400

    kp_id = data.get('knowledge_point_id')
    if kp_id and not db.session.get(KnowledgePoint, kp_id):
        return jsonify({'message': '知识点不存在'}), 404

    max_order = db.session.query(func.max(StudyPlanTask.order_num)) \
        .filter_by(plan_id=plan_id).scalar() or 0
    due_date = None
    if data.get('due_date'):
        try:
            due_date = date.fromisoformat(data['due_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '截止日格式应为 YYYY-MM-DD'}), 400
    task = StudyPlanTask(
        plan_id=plan_id, title=title[:200], task_type=task_type,
        knowledge_point_id=kp_id,
        question_count=data.get('question_count'),
        estimated_minutes=data.get('estimated_minutes'),
        due_date=due_date,
        order_num=max_order + 1,
    )
    db.session.add(task)
    if plan.status == 'completed':
        plan.status = 'active'  # 加了新任务，计划重新激活
    db.session.commit()
    return jsonify({'id': task.id, 'message': '任务已添加'})

@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/<int:task_id>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_update(plan_id, task_id):
    """任务更新：打卡 done ↔ pending（传 status），和/或编辑字段
    （title/estimated_minutes/question_count/due_date/knowledge_point_id）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    task = db.session.get(StudyPlanTask, task_id)
    if not task or task.plan_id != plan_id:
        return jsonify({'message': '任务不存在'}), 404

    data = request.get_json(silent=True) or {}
    status = data.get('status')
    if status is not None and status not in ('pending', 'done'):
        return jsonify({'message': 'status 须为 pending 或 done'}), 400

    if 'title' in data:
        new_title = (data.get('title') or '').strip()
        if not new_title:
            return jsonify({'message': '任务标题不能为空'}), 400
        task.title = new_title[:200]
    for field in ('estimated_minutes', 'question_count'):
        if field in data:
            try:
                setattr(task, field, int(data[field]) if data[field] is not None else None)
            except (TypeError, ValueError):
                return jsonify({'message': f'{field} 须为整数'}), 400
    if 'knowledge_point_id' in data:
        kp_id = data.get('knowledge_point_id')
        if kp_id and not db.session.get(KnowledgePoint, kp_id):
            return jsonify({'message': '知识点不存在'}), 404
        task.knowledge_point_id = kp_id or None
    if 'due_date' in data:
        if data['due_date']:
            try:
                task.due_date = date.fromisoformat(data['due_date'])
            except (ValueError, TypeError):
                return jsonify({'message': '截止日格式应为 YYYY-MM-DD'}), 400
        else:
            task.due_date = None

    if status is not None:
        task.status = status
        task.done_at = utcnow() if status == 'done' else None

    tasks = plan.tasks
    done = sum(1 for t in tasks if t.status == 'done')
    if tasks and done == len(tasks):
        if plan.status != 'paused':
            plan.status = 'completed'
    elif plan.status == 'completed':
        plan.status = 'active'

    db.session.commit()
    return jsonify({
        'message': ('已打卡' if status == 'done' else '已取消打卡') if status else '已更新',
        'status': task.status,
        'task': _task_to_dict(task),
        'tasks_done': done, 'tasks_total': len(tasks),
        'plan_status': plan.status,
    })

@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/<int:task_id>', methods=['DELETE'])
def api_plan_task_delete(plan_id, task_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    task = db.session.get(StudyPlanTask, task_id)
    if not task or task.plan_id != plan_id:
        return jsonify({'message': '任务不存在'}), 404

    from ai_service import purge_refs
    purge_refs(task_ids=[task_id])           # 同上：该任务的作业行与成品反链
    db.session.delete(task)
    db.session.commit()
    return jsonify({'message': '任务已删除'})

@api_learning_bp.route('/learning/plans/from-path', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_from_path():
    """从学习路径一键生成计划：每个路径节点生成一个任务（学知识点+建议刷题数）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    path_id = data.get('path_id')
    node_ids = data.get('node_ids')  # 可选：只导入勾选的节点
    if not path_id:
        return jsonify({'message': 'path_id 不能为空'}), 400

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404

    nodes = [n for n in path.nodes
             if not node_ids or n.id in node_ids]
    if not nodes:
        return jsonify({'message': '该路径没有可导入的节点'}), 400

    plan = StudyPlan(
        user_id=user.id,
        title=(data.get('title') or '').strip() or f'路径计划：{path.title}'[:100],
        description=(data.get('description') or '').strip() or
        f'由学习路径「{path.title}」生成的任务清单，共 {len(nodes)} 个节点',
        start_date=local_today(),
        status='active',
    )
    db.session.add(plan)
    db.session.flush()  # 拿 plan.id

    for idx, n in enumerate(nodes, 1):
        # LearningPathNode 无 title 字段，标题由挂载对象动态决定（同 _node_to_dict）
        node_title = n.knowledge_point.name if (n.knowledge_point_id and n.knowledge_point) \
            else (n.chapter.name if n.chapter_id and n.chapter else '未命名节点')
        db.session.add(StudyPlanTask(
            plan_id=plan.id,
            title=f'{idx}. 学习 {node_title}'[:200],
            task_type='knowledge_point' if n.node_type == 'knowledge_point' else 'custom',
            knowledge_point_id=n.knowledge_point_id,
            question_count=5,  # 每节点建议配套刷 5 题
            estimated_minutes=n.estimated_minutes or 30,
            order_num=idx,
        ))
    db.session.commit()
    return jsonify({'id': plan.id, 'tasks_created': len(nodes), 'message': '已从路径生成计划'})

# ── 任务排序 / 批量采纳 / AI 拆计划 ────────────────────────────────
@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/reorder', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_reorder(plan_id):
    """任务拖拽排序：按传入 id 顺序依次赋 order_num"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    data = request.get_json(silent=True) or {}
    task_ids = data.get('task_ids')
    if not isinstance(task_ids, list) or not task_ids:
        return jsonify({'message': '请提供 task_ids 列表'}), 400
    tmap = {t.id: t for t in plan.tasks}
    if any(tid not in tmap for tid in task_ids):
        return jsonify({'message': '存在不属于该计划的任务'}), 400
    for i, tid in enumerate(task_ids, 1):
        tmap[tid].order_num = i
    db.session.commit()
    return jsonify({'message': '顺序已更新'})

def _clean_task_item(raw):
    """校验/清洗一条任务建议，非法返回 None"""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get('title') or '').strip()[:200]
    if not title:
        return None
    ttype = raw.get('task_type') if raw.get('task_type') in _TASK_TYPES else 'custom'
    kp_id = raw.get('knowledge_point_id')
    if kp_id and not db.session.get(KnowledgePoint, kp_id):
        kp_id = None
    if ttype == 'knowledge_point' and not kp_id:
        ttype = 'custom'
    due_date = None
    if raw.get('due_date'):
        try:
            due_date = date.fromisoformat(str(raw['due_date']))
        except (ValueError, TypeError):
            due_date = None
    def _int_or_none(v):
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None
    return {'title': title, 'task_type': ttype, 'knowledge_point_id': kp_id,
            'question_count': _int_or_none(raw.get('question_count')),
            'estimated_minutes': _int_or_none(raw.get('estimated_minutes')),
            'due_date': due_date}

@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_batch(plan_id):
    """批量添加任务（AI 拆解建议采纳）：单次上限 10 条，按标题去重

    notify=True（v7.18）：学习规划台「确认应用」最后一块提交时带上，应用成功后落
    一条站内通知。放在这里而不是建计划接口：此时任务已全部落库，通知里的条数是真的；
    手动新建计划不传该标志，不产噪音。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    data = request.get_json(silent=True) or {}
    items = data.get('items')
    if not isinstance(items, list) or not items:
        return jsonify({'message': '请提供 items 任务列表'}), 400
    existing_titles = {t.title for t in plan.tasks}
    max_order = db.session.query(func.max(StudyPlanTask.order_num)) \
        .filter_by(plan_id=plan_id).scalar() or 0
    added = []
    for raw in items[:10]:
        item = _clean_task_item(raw)
        if not item or item['title'] in existing_titles:
            continue
        max_order += 1
        t = StudyPlanTask(plan_id=plan_id, order_num=max_order, **item)
        db.session.add(t)
        existing_titles.add(item['title'])
        added.append(t)
    if plan.status == 'completed' and added:
        plan.status = 'active'  # 加了新任务，计划重新激活
    db.session.commit()
    if data.get('notify') and added:
        _notify_plan_applied(user, plan)
    return jsonify({'added': len(added), 'tasks': [_task_to_dict(t) for t in added]})

def _notify_plan_applied(user, plan):
    """学习规划应用成功的站内通知（v7.18 需求 a）。

    非关键路径单独裹异常：通知写挂不能把已落库的计划报成「应用失败」（同 AI 出题那次教训）。
    related_type='plan' + related_id 让铃铛点下去直达那一份计划（深链 /learning/plan?plan=id）。"""
    try:
        create_notification(
            user.id, '学习规划已应用',
            f'《{plan.title}》已写入你的学习计划，共 {len(plan.tasks or [])} 个任务'
            f'（{plan.start_date} 起），可在「学习计划」页逐项开始。',
            type='success', related_type='plan', related_id=plan.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 学习规划应用通知创建失败 plan_id=%s', plan.id)

def _match_plan_kps(keyword_text, limit=15):
    """从目标文本分词模糊匹配候选知识点，返回 [(id, name)]"""
    words = [w for w in re.split(r'[\s,，、;；/。.:：()（）\[\]【】\-+]+', keyword_text or '')
             if len(w) >= 2][:10]
    found = {}
    for w in words:
        rows = KnowledgePoint.query.filter(
            KnowledgePoint.name.like(f'%{w}%'),
            KnowledgePoint.status == 'active').limit(8).all()
        for kp in rows:
            found[kp.id] = kp.name
        if len(found) >= limit:
            break
    return list(found.items())[:limit]

def _plan_rule_tasks(kp_pairs, days, base_date):
    """规则兜底拆解：匹配到知识点则按知识点均摊截止日，否则用通用五阶段里程碑"""
    tasks = []
    if kp_pairs:
        step = max(1, round(days / len(kp_pairs)))
        for i, (kid, name) in enumerate(kp_pairs[:8]):
            due = base_date + timedelta(days=min(days, (i + 1) * step) - 1)
            tasks.append({'title': f'掌握「{name}」并完成配套练习', 'task_type': 'knowledge_point',
                          'knowledge_point_id': kid, 'question_count': 5,
                          'estimated_minutes': 45, 'due_date': due.isoformat()})
    else:
        milestones = ['通览材料，梳理整体知识框架', '精学核心章节并完成配套题',
                      '专项刷题，巩固薄弱知识点', '整理错题与笔记，查漏补缺',
                      '综合模拟自测，复盘冲刺']
        n = len(milestones)
        for i, m in enumerate(milestones):
            due = base_date + timedelta(days=max(1, round((i + 1) * days / n)) - 1)
            tasks.append({'title': m, 'task_type': 'custom', 'estimated_minutes': 60,
                          'question_count': 10 if ('刷题' in m or '配套题' in m) else None,
                          'due_date': due.isoformat()})
    return tasks

@api_learning_bp.route('/learning/plans/ai-suggest-tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_ai_suggest_tasks():
    """AI 拆计划：目标文本→任务建议列表（前端勾选后经 tasks/batch 采纳）；
    AI 不可用时降级为规则拆解（知识点匹配或五阶段模板）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    desc = (data.get('description') or '').strip()
    goal = f'{title} {desc}'.strip()
    if not goal:
        return jsonify({'message': '请先填写计划标题或目标描述'}), 400
    try:
        start = date.fromisoformat(data['start_date']) if data.get('start_date') else local_today()
    except (ValueError, TypeError):
        start = local_today()
    days = 56  # 未选周期时默认按两个月（八周）拆解，预留知识图谱/知识点整理/预习复习的空间
    if data.get('end_date'):
        try:
            days = max(1, min((date.fromisoformat(data['end_date']) - start).days or 1, 365))
        except (ValueError, TypeError):
            pass

    kps = _match_plan_kps(goal)
    basis = f'目标：{goal[:200]}；周期 {days} 天'
    if kps:
        basis += '；匹配到候选知识点：' + '、'.join(n for _, n in kps[:10])
    else:
        basis += '；未匹配到题库知识点，按通用阶段模板拆解'

    source, tasks = 'rule', _plan_rule_tasks(kps, days, start)
    try:
        from ai_service import ai_suggest_plan_tasks
        kp_lines = '\n'.join(f'{i}|{n}' for i, n in kps)
        arr = ai_suggest_plan_tasks(db.session, goal, kp_lines, days, {i for i, _ in kps})
        n = len(arr)
        out = []
        for idx, it in enumerate(arr):
            due_day = it.pop('due_day', None) or max(1, min(round((idx + 1) * days / n), days))
            it['due_date'] = (start + timedelta(days=due_day - 1)).isoformat()
            out.append(it)
        if out:
            tasks, source = out, 'ai'
    except Exception:
        logger.exception('AI 拆计划失败，降级规则拆解')
    return jsonify({'basis': basis, 'tasks': tasks, 'source': source, 'days': days})

# ── v7.9 批量讲义：一条计划任务一份详细文档（后台队列，不同步等 AI）──

def _get_own_plan(user, plan_id):
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return None, (jsonify({'message': '学习计划不存在'}), 404)
    return plan, None

@api_learning_bp.route('/learning/plans/<int:plan_id>/materials/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_batch(plan_id):
    """为计划的每条任务投一份文档生成作业，立即返回 batch_id 由前端轮询进度。

    不在请求里做 AI 调用：8 条任务×单次 4000 token 输出，同步必然超过前端/网关超时。
    额度只做「今日完全用尽」拦截，不够跑完整批时照收——未跑的作业留在 pending，
    次日额度惰性重置后自动续跑，比拒绝受理对用户更有利。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan, err = _get_own_plan(user, plan_id)
    if err:
        return err
    if not (plan.tasks or []):
        return jsonify({'message': '该计划还没有任务条目，无需生成文档'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    data = request.get_json(silent=True) or {}
    force = bool(data.get('force'))

    # v8.5 批次②：这里原先是 `from ai_service import material_queue as mq` 拿整个子模块
    # 再点内部名字（enqueue/wake/PENDING…），等于绕过公开面；改成逐个名字
    from ai_service import (DEFAULT_KIND, PENDING, RUNNING, MATERIAL_TEMPLATES,
                            enqueue, kind_name, wake)
    kind = str(data.get('kind') or DEFAULT_KIND)
    if kind not in MATERIAL_TEMPLATES:
        # 形态传错属于调用方 bug，静默换成别的形态会让用户拿到不看的东西
        return jsonify({'message': '未知文档形态：' + kind,
                        'kinds': sorted(MATERIAL_TEMPLATES)}), 400
    batch_id, queued, skipped = enqueue(user, plan, kind=kind, force=force)
    name = kind_name(kind)
    if not queued:
        # 上一批还在后台跑时（pending/running），告诉前端「正在生成」而不是「已生成」，
        # 否则用户以为文档丢了、还会误点「强制重做」白花额度
        from database.models import MaterialGenJob
        waiting = db.session.query(MaterialGenJob.id).filter(
            MaterialGenJob.plan_id == plan.id, MaterialGenJob.kind == kind,
            MaterialGenJob.status.in_([PENDING, RUNNING])).count()
        # 只挡同形态：已有讲义不该拦住生成教案（v7.18 需求 c），文案得把「哪一形态」说清；
        # 全部在排队时（后台还没跑完）也不能说「已生成」，否则用户以为文档丢了
        return jsonify({'message': f'每条任务的「{name}」都已生成或正在后台生成，无需重复提交；'
                                   f'如需重新请确认强制重做，换其他形态会另起一份、不动已有文档',
                        'batch_id': batch_id, 'queued': 0, 'skipped': skipped,
                        'waiting': waiting, 'kind': kind, 'kind_name': name}), 200
    wake()
    quota = get_quota_info(user)
    need, remain = queued, quota.get('remaining')
    note = (None if remain is None or remain >= need
            else f'今日剩余 AI 额度 {remain} 次，不足 {need} 份，未跑完的部分将在次日自动续跑')
    return jsonify({'batch_id': batch_id, 'queued': queued, 'skipped': skipped,
                    'total_tasks': len(plan.tasks), 'kind': kind, 'kind_name': name,
                    'quota_remaining': remain, 'note': note,
                    'message': f'已受理 {queued} 份「{name}」生成，后台逐份进行中'}), 202

@api_learning_bp.route('/learning/plans/<int:plan_id>/materials', methods=['GET'])
def api_plan_materials(plan_id):
    """本计划已产出的文档清单（计划页就地列出，不必去资料库翻）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan, err = _get_own_plan(user, plan_id)
    if err:
        return err
    from ai_service import plan_documents
    mats = plan_documents(plan.id, user.id)
    task_titles = {t.id: t.title for t in (plan.tasks or [])}
    items = []
    for m in mats:
        d = _material_to_dict(m, current_user_id=user.id)
        d['task_title'] = task_titles.get(m.task_id)
        items.append(d)
    return jsonify({'items': items, 'total': len(items)})