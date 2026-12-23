"""自我学习模块 拆分产物（v8.0 Phase A）：子域 paths。

整段搬移自 api/learning_routes.py L1658-L4414（18 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。

v8.18：旧学习资源 CRUD（GET/POST /learning/resources、PUT/DELETE /learning/resources/<id>）
随 LearningResource 下线，本文件余 14 个端点。
"""
from api.learning._shared import *  # noqa: F401,F403


_PROGRESS_STATUSES = ('not_started', 'in_progress', 'mastered', 'skipped')

def _sync_enrollment_totals(path_id):
    """节点增删后同步所有选课记录的节点总数快照；已完成的选课因新增节点回到进行中"""
    total = db.session.query(func.count(LearningPathNode.id)).filter_by(path_id=path_id).scalar() or 0
    enrs = UserPathEnrollment.query.filter_by(path_id=path_id).all()
    for enr in enrs:
        enr.total_count = total
        if total > (enr.completed_count or 0) and enr.status == 'completed':
            enr.status = 'active'
            enr.completed_at = None

def _node_display_title(n):
    """节点展示标题：显式 title 优先（v7.21 非结构化节点），否则回落主数据名"""
    if n.title:
        return n.title
    if n.knowledge_point:
        return n.knowledge_point.name
    if n.chapter:
        return n.chapter.name
    if n.course:
        return n.course.name
    if n.url:
        return n.url
    if n.file_name:
        return '附件资料'
    return '未命名节点'

def _node_has_ref(node):
    """节点是否挂了学习对象（与 DB CHECK 同口径：六类至少一种）"""
    return bool(node.knowledge_point_id or node.chapter_id or node.course_id
                or node.url or node.content or node.file_name)

def _node_to_dict(n, progress=None, extras=None):
    kp = n.knowledge_point
    chapter = n.chapter
    d = {
        'id': n.id, 'path_id': n.path_id, 'node_type': n.node_type,
        'knowledge_point_id': n.knowledge_point_id, 'chapter_id': n.chapter_id,
        'course_id': n.course_id,
        'title': _node_display_title(n),
        'description': kp.description if kp else (chapter.description if chapter else None),
        'difficulty': kp.difficulty if kp else None,
        'order_num': n.order_num, 'role': n.role,
        'estimated_minutes': n.estimated_minutes,
        'notebook_id': n.notebook_id,
        'notebook_title': n.notebook.title if n.notebook else None,
        # v7.21 非结构化素材（外链/富文本/附件）
        'url': n.url,
        'content': n.content,
        'file_name': n.file_name,
        'file_size': n.file_size,
        'file_url': f'/uploads/{n.file_name}' if n.file_name else None,
        'progress_status': progress.status if progress else None,
    }
    # v7.43 方案 A4：节点补「本人资料数 + 衰减后掌握度」，数据由调用方批量预取，
    # 这里只查表不发 SQL，防 N+1；掌握度口径与 my-knowledge 一致（走 eng 衰减，不裸读 level）
    if extras:
        mat_count, mastery = extras.get(n.knowledge_point_id, (0, None))
        d['material_count'] = mat_count
        d['mastery_shown'] = mastery
    return d

def _node_kp_extras(user_id, kp_ids):
    """批量取 {kp_id: (本人active资料数, 衰减后掌握度)}：两条 IN 查询，严禁逐节点查。"""
    ids = [k for k in set(kp_ids) if k]
    if not ids:
        return {}
    now = utcnow()
    mat_rows = db.session.query(StudyMaterial.knowledge_point_id, func.count(StudyMaterial.id)) \
        .filter(StudyMaterial.user_id == user_id, StudyMaterial.status == 'active',
                StudyMaterial.knowledge_point_id.in_(ids)) \
        .group_by(StudyMaterial.knowledge_point_id).all()
    mat_map = {k: c for k, c in mat_rows}
    mastery_map = {}
    for m in KnowledgeMastery.query.filter(KnowledgeMastery.user_id == user_id,
                                           KnowledgeMastery.knowledge_point_id.in_(ids)).all():
        mastery_map[m.knowledge_point_id] = eng.decayed_level(m.level, m.last_verified_at, now)
    return {k: (mat_map.get(k, 0), mastery_map.get(k)) for k in ids}

def _path_to_dict(p, enrollment=None, current_user_id=None):
    nodes = p.nodes
    d = {
        'id': p.id, 'major_id': p.major_id,
        'major_name': p.major.name if p.major else None,
        'title': p.title, 'description': p.description,
        'learning_goal': p.learning_goal,
        'start_date': p.start_date.isoformat() if p.start_date else None,
        'target_end_date': p.target_end_date.isoformat() if p.target_end_date else None,
        'target_hours': p.target_hours, 'difficulty': p.difficulty,
        'version': p.version, 'status': p.status,
        'creator_id': p.creator_id,
        'creator_name': p.creator.username if p.creator else None,
        'is_creator': bool(current_user_id and p.creator_id == current_user_id),
        'created_at': iso_local(p.created_at),
        'updated_at': iso_local(p.updated_at) if p.updated_at else None,
        'nodes_count': len(nodes),
        'total_minutes': sum(n.estimated_minutes or 0 for n in nodes),
    }
    if enrollment:
        total = enrollment.total_count or 0
        d['my_enrollment'] = {
            'id': enrollment.id, 'status': enrollment.status,
            'completed_count': enrollment.completed_count or 0,
            'total_count': total,
            'current_node_id': enrollment.current_node_id,
            'progress': round((enrollment.completed_count or 0) / total * 100, 1) if total else 0,
        }
    return d

# ── 学习路径 CRUD（登录可读写，全民共建） ──────────────────────────

@api_learning_bp.route('/learning/paths', methods=['GET'])
def api_path_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    major_id = request.args.get('major_id', type=int)
    status = request.args.get('status')

    q = LearningPath.query
    if major_id:
        q = q.filter(LearningPath.major_id == major_id)
    if status:
        q = q.filter(LearningPath.status == status)

    # 个人学习路径：已发布对所有人可见；草稿/归档仅创建者本人或已选课者可见
    enr_map = {e.path_id: e for e in UserPathEnrollment.query.filter_by(user_id=user.id).all()}
    visible = [LearningPath.status == 'published', LearningPath.creator_id == user.id]
    enrolled_ids = {pid for pid, e in enr_map.items() if e.status != 'abandoned'}
    if enrolled_ids:
        visible.append(LearningPath.id.in_(enrolled_ids))
    q = q.filter(or_(*visible))

    paths = q.order_by(LearningPath.created_at.desc()).all()
    return jsonify([_path_to_dict(p, enr_map.get(p.id), user.id) for p in paths])

@api_learning_bp.route('/learning/paths', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_path_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id')
    title = (data.get('title') or '').strip()
    if not major_id or not title:
        return jsonify({'message': '专业与路径标题不能为空'}), 400
    if not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404

    try:
        start_date = _parse_plan_date(data.get('start_date'))
        end_date = _parse_plan_date(data.get('target_end_date'))
    except ValueError:
        return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
    if start_date and end_date and end_date < start_date:
        return jsonify({'message': '计划完成日期不能早于开始日期'}), 400

    path = LearningPath(
        major_id=major_id, title=title[:100],
        description=(data.get('description') or '').strip() or None,
        learning_goal=(data.get('learning_goal') or '').strip() or None,
        start_date=start_date, target_end_date=end_date,
        target_hours=int(data.get('target_hours') or 0) or None,
        difficulty=data.get('difficulty', 'medium'),
        creator_id=user.id,
    )
    db.session.add(path)
    # 自己的学习路径：创建即加入
    db.session.flush()
    _enroll_creator(path, user.id)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '同专业下已存在同名同版本路径'}), 400
    return jsonify({'id': path.id, 'message': '创建成功，已加入我的学习路径'})

@api_learning_bp.route('/learning/paths/ai-generate', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_path_ai_generate():
    """AI 生成路径骨架：按章节拆解知识点+依赖边+推荐顺序，落库为草稿路径（全民可用）"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id')
    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip() or None
    learning_goal = (data.get('learning_goal') or '').strip() or None
    chapter_ids = data.get('chapter_ids')
    if not major_id or not title:
        return jsonify({'message': '专业与路径标题不能为空'}), 400
    if not isinstance(chapter_ids, list) or not chapter_ids:
        return jsonify({'message': '请至少选择一个章节'}), 400
    try:
        chapter_ids = [int(c) for c in chapter_ids]
    except (TypeError, ValueError):
        return jsonify({'message': '章节参数错误'}), 400
    try:
        start_date = _parse_plan_date(data.get('start_date'))
        end_date = _parse_plan_date(data.get('target_end_date'))
    except ValueError:
        return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
    if start_date and end_date and end_date < start_date:
        return jsonify({'message': '计划完成日期不能早于开始日期'}), 400

    try:
        from ai_service import ai_generate_path_skeleton
        path, stats = ai_generate_path_skeleton(
            db.session, major_id, title[:100], chapter_ids,
            description=description, creator_id=user.id,
            learning_goal=learning_goal,
            start_date=start_date, target_end_date=end_date,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成路径骨架失败')
        return jsonify({'message': 'AI 生成失败，请稍后重试'}), 500

    # 自己的学习路径：生成后自动加入
    _enroll_creator(path, user.id)
    db.session.commit()

    return jsonify({
        'id': path.id, 'title': path.title,
        'kp_created': stats['kp_created'], 'kp_existing': stats['kp_existing'],
        'edges_created': stats['edges_created'], 'nodes_created': stats['nodes_created'],
        'message': 'AI 生成完成，已创建草稿路径',
    })

@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['GET'])
def api_path_detail(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404

    enrollment = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    # 个人学习路径：草稿/归档仅创建者本人或已选课者可见
    if not _can_view_path(path, user.id, enrollment):
        return jsonify({'message': '该路径未公开，无法查看'}), 403

    progs = {p.node_id: p for p in UserNodeProgress.query.filter_by(user_id=user.id, path_id=path_id).all()}
    extras = _node_kp_extras(user.id, [n.knowledge_point_id for n in path.nodes])
    d = _path_to_dict(path, enrollment, user.id)
    d['nodes'] = [_node_to_dict(n, progs.get(n.id), extras) for n in path.nodes]
    # v7.43 方案 A7一期：路径↔计划互认——本路径 KP 命中的我进行中计划任务（一次 IN join，截 8 条防长列表）
    kp_ids = sorted({n.knowledge_point_id for n in path.nodes if n.knowledge_point_id})
    linked = []
    if kp_ids:
        lt_rows = db.session.query(StudyPlanTask, StudyPlan) \
            .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id) \
            .filter(StudyPlan.user_id == user.id, StudyPlan.status == 'active',
                    StudyPlanTask.knowledge_point_id.in_(kp_ids),
                    StudyPlanTask.status != 'done') \
            .order_by(func.coalesce(StudyPlanTask.due_date, date(9999, 12, 31))) \
            .limit(8).all()
        today = local_today()
        linked = [{'task_id': t.id, 'title': t.title, 'plan_id': pl.id, 'plan_title': pl.title,
                   'due_date': t.due_date.isoformat() if t.due_date else None,
                   'overdue': bool(t.due_date and t.due_date < today),
                   'knowledge_point_id': t.knowledge_point_id}
                  for t, pl in lt_rows]
    d['linked_tasks'] = linked
    return jsonify(d)

@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['PUT'])
def api_path_update(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以修改'}), 403

    data = request.get_json(silent=True) or {}
    for k in ('title', 'description', 'learning_goal', 'target_hours', 'difficulty'):
        if k in data:
            setattr(path, k, data[k])
    # 计划周期（校验格式与先后顺序）
    if 'start_date' in data or 'target_end_date' in data:
        try:
            start_date = _parse_plan_date(data.get('start_date', path.start_date))
            end_date = _parse_plan_date(data.get('target_end_date', path.target_end_date))
        except ValueError:
            return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
        if start_date and end_date and end_date < start_date:
            return jsonify({'message': '计划完成日期不能早于开始日期'}), 400
        path.start_date = start_date
        path.target_end_date = end_date

    # 状态流转：published → draft 禁止（会破坏已选课学生的可见性）
    if 'status' in data:
        new_status = data['status']
        allowed = {'draft': {'published', 'archived'},
                   'published': {'draft', 'archived'},
                   'archived': {'published', 'draft'}}
        if new_status not in ('draft', 'published', 'archived'):
            return jsonify({'message': '无效的状态'}), 400
        if new_status == 'draft' and path.status == 'published':
            return jsonify({'message': '已发布路径不能退回草稿，请改为归档'}), 400
        if new_status == 'published' and len(path.nodes) == 0:
            return jsonify({'message': '发布前请先添加至少一个节点'}), 400
        if new_status in allowed.get(path.status, set()):
            path.status = new_status

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '同专业下已存在同名同版本路径'}), 400
    return jsonify({'message': '已更新', 'status': path.status})

@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['DELETE'])
def api_path_delete(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以删除'}), 403

    if path.status == 'draft':
        # 草稿可硬删（防御性清理进度/选课，避免孤儿行）
        UserNodeProgress.query.filter_by(path_id=path_id).delete()
        UserPathEnrollment.query.filter_by(path_id=path_id).delete()
        db.session.delete(path)
        db.session.commit()
        return jsonify({'message': '草稿已删除'})
    # 已发布/归档路径不可删（用户进度挂在上面），转为归档
    path.status = 'archived'
    db.session.commit()
    return jsonify({'message': '已发布路径不可删除，已转为归档'})

# ── 路径节点 CRUD ──────────────────────────────────────────────────

@api_learning_bp.route('/learning/paths/<int:path_id>/nodes', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_node_create(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403

    data = request.get_json(silent=True) or {}
    node_type = data.get('node_type', 'knowledge_point')
    kp_id = data.get('knowledge_point_id')
    chapter_id = data.get('chapter_id')
    course_id = data.get('course_id')
    title = (data.get('title') or '').strip()[:200] or None
    url = (data.get('url') or '').strip()[:500] or None
    content = (data.get('content') or '').strip() or None
    file_name = (data.get('file_name') or '').strip()[:255] or None

    if node_type == 'knowledge_point':
        if not kp_id or not db.session.get(KnowledgePoint, kp_id):
            return jsonify({'message': '知识点不存在'}), 404
        chapter_id = None
    elif node_type == 'chapter':
        if not chapter_id or not db.session.get(Chapter, chapter_id):
            return jsonify({'message': '章节不存在'}), 404
        kp_id = None
    elif node_type == 'course':
        if not course_id or not db.session.get(Course, course_id):
            return jsonify({'message': '课程不存在'}), 404
    elif node_type == 'link':
        if not url:
            return jsonify({'message': '外链节点需要填写链接地址'}), 400
    elif node_type == 'text':
        if not content:
            return jsonify({'message': '富文本节点需要填写内容'}), 400
    elif node_type == 'file':
        if not file_name:
            return jsonify({'message': '附件节点需要先上传文件'}), 400
    else:
        return jsonify({'message': '无效的节点类型'}), 400

    notebook_id = data.get('notebook_id')
    if notebook_id and not db.session.get(Notebook, notebook_id):
        return jsonify({'message': '笔记本不存在'}), 404

    max_order = db.session.query(func.max(LearningPathNode.order_num)) \
        .filter_by(path_id=path_id).scalar() or 0
    node = LearningPathNode(
        path_id=path_id, node_type=node_type,
        knowledge_point_id=kp_id, chapter_id=chapter_id, course_id=course_id,
        title=title, url=url, content=content,
        file_name=file_name,
        file_size=int(data.get('file_size') or 0) or None,
        order_num=max_order + 1,
        role=data.get('role', 'core'),
        estimated_minutes=int(data.get('estimated_minutes', 30) or 30),
        notebook_id=notebook_id,
    )
    db.session.add(node)
    db.session.flush()
    _sync_enrollment_totals(path_id)
    db.session.commit()
    return jsonify({'id': node.id, 'order_num': node.order_num, 'message': '已添加节点'})

@api_learning_bp.route('/learning/paths/<int:path_id>/nodes/<int:node_id>', methods=['PUT'])
def api_node_update(path_id, node_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != path_id:
        return jsonify({'message': '节点不存在'}), 404

    data = request.get_json(silent=True) or {}
    for k in ('role', 'estimated_minutes', 'node_type'):
        if k in data:
            setattr(node, k, data[k])
    for k, limit in (('title', 200), ('url', 500), ('file_name', 255)):
        if k in data:
            setattr(node, k, (str(data.get(k) or '').strip()[:limit]) or None)
    if 'content' in data:
        node.content = (str(data.get('content') or '').strip()) or None
    if 'file_size' in data:
        node.file_size = int(data.get('file_size') or 0) or None
    if 'course_id' in data:
        if data['course_id'] and not db.session.get(Course, data['course_id']):
            return jsonify({'message': '课程不存在'}), 404
        node.course_id = data['course_id']
    if 'knowledge_point_id' in data:
        if data['knowledge_point_id'] and not db.session.get(KnowledgePoint, data['knowledge_point_id']):
            return jsonify({'message': '知识点不存在'}), 404
        node.knowledge_point_id = data['knowledge_point_id']
    if 'chapter_id' in data:
        if data['chapter_id'] and not db.session.get(Chapter, data['chapter_id']):
            return jsonify({'message': '章节不存在'}), 404
        node.chapter_id = data['chapter_id']
    if 'notebook_id' in data:
        if data['notebook_id'] and not db.session.get(Notebook, data['notebook_id']):
            return jsonify({'message': '笔记本不存在'}), 404
        node.notebook_id = data['notebook_id']
    if not _node_has_ref(node):
        return jsonify({'message': '节点必须挂课程/章节/知识点/外链/富文本/附件之一'}), 400

    # 位置调整：先置负数临时值再落最终值（规避顺序号唯一约束的换位冲突）
    if 'order_num' in data:
        try:
            new_pos = max(int(data['order_num']), 1)
        except (TypeError, ValueError):
            return jsonify({'message': '无效的顺序号'}), 400
        siblings = [n for n in path.nodes if n.id != node_id]
        new_pos = min(new_pos, len(siblings) + 1)
        siblings.insert(new_pos - 1, node)
        for i, n in enumerate(siblings):
            n.order_num = -(i + 1)
        db.session.flush()
        for i, n in enumerate(siblings):
            n.order_num = i + 1

    db.session.commit()
    return jsonify({'message': '已更新'})

@api_learning_bp.route('/learning/paths/<int:path_id>/nodes/<int:node_id>', methods=['DELETE'])
def api_node_delete(path_id, node_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != path_id:
        return jsonify({'message': '节点不存在'}), 404

    if path.status != 'draft':
        # 已发布路径节点上有用户进度，禁止直接删（防破坏进度）；先归档再调整
        return jsonify({'message': '已发布路径不可删除节点，请先归档'}), 400

    UserNodeProgress.query.filter_by(node_id=node_id).delete()
    db.session.delete(node)
    db.session.flush()
    _sync_enrollment_totals(path_id)
    db.session.commit()
    return jsonify({'message': '节点已删除'})

# ── 用户选课与节点进度 ─────────────────────────────────────────────

@api_learning_bp.route('/learning/paths/enrollments/mine', methods=['GET'])
def api_my_enrollments():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enrs = UserPathEnrollment.query.filter_by(user_id=user.id) \
        .order_by(UserPathEnrollment.enrolled_at.desc()).all()
    out = []
    for e in enrs:
        if not e.path:
            continue
        d = _path_to_dict(e.path, e, user.id)
        d['enrollment_id'] = e.id
        d['my_enrollment'] = {
            'status': e.status,
            'completed_count': e.completed_count or 0,
            'total_count': e.total_count or 0,
            'current_node_id': e.current_node_id,
            'enrolled_at': iso_local(e.enrolled_at),
        }
        out.append(d)
    return jsonify(out)

@api_learning_bp.route('/learning/paths/<int:path_id>/enrollments', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_path_enroll(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    # 未发布路径仅创建者本人可加入（自己的草稿随时可以学）
    if path.status != 'published' and path.creator_id != user.id:
        return jsonify({'message': '该路径未发布，暂不可加入'}), 400

    existing = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    if existing:
        if existing.status == 'abandoned':
            existing.status = 'active'
            db.session.commit()
            return jsonify({'id': existing.id, 'message': '已重新加入'})
        return jsonify({'id': existing.id, 'message': '已加入该路径', 'idempotent': True})

    enr = _enroll_creator(path, user.id)
    db.session.commit()
    return jsonify({'id': enr.id, 'message': '加入成功'})

@api_learning_bp.route('/learning/paths/<int:path_id>/abandon', methods=['POST'])
def api_path_abandon(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    if not enr:
        return jsonify({'message': '未加入该路径'}), 404
    enr.status = 'abandoned'
    db.session.commit()
    return jsonify({'message': '已退出该路径'})

@api_learning_bp.route('/learning/enrollments/<int:eid>/progress', methods=['GET'])
def api_enrollment_progress(eid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = db.session.get(UserPathEnrollment, eid)
    if not enr or enr.user_id != user.id:
        return jsonify({'message': '选课记录不存在'}), 404

    progs = {p.node_id: p for p in
             UserNodeProgress.query.filter_by(user_id=user.id, path_id=enr.path_id).all()}
    nodes = LearningPathNode.query.filter_by(path_id=enr.path_id) \
        .order_by(LearningPathNode.order_num).all()

    extras = _node_kp_extras(user.id, [n.knowledge_point_id for n in nodes])
    return jsonify({
        'enrollment': {
            'id': enr.id, 'path_id': enr.path_id, 'status': enr.status,
            'completed_count': enr.completed_count or 0,
            'total_count': enr.total_count or 0,
            'current_node_id': enr.current_node_id,
            'enrolled_at': iso_local(enr.enrolled_at),
        },
        'nodes': [_node_to_dict(n, progs.get(n.id), extras) for n in nodes],
    })

@api_learning_bp.route('/learning/enrollments/<int:eid>/nodes/<int:node_id>/progress', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_node_progress(eid, node_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = db.session.get(UserPathEnrollment, eid)
    if not enr or enr.user_id != user.id:
        return jsonify({'message': '选课记录不存在'}), 404
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != enr.path_id:
        return jsonify({'message': '节点不属于该学习路径'}), 400

    data = request.get_json(silent=True) or {}
    status = data.get('status', '')
    if status not in _PROGRESS_STATUSES:
        return jsonify({'message': '无效的节点状态'}), 400
    try:
        time_spent = max(int(data.get('time_spent_sec', 0) or 0), 0)
    except (TypeError, ValueError):
        time_spent = 0

    _apply_node_status(user, enr, node, status, time_spent)
    db.session.commit()
    return jsonify({
        'message': '进度已更新',
        'node_status': status,
        'completed_count': enr.completed_count,
        'total_count': enr.total_count,
        'current_node_id': enr.current_node_id,
        'enrollment_status': enr.status,
    })
