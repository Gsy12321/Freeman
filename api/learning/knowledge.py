"""自我学习模块 拆分产物（v8.0 Phase A）：子域 knowledge。

整段搬移自 api/learning_routes.py L548-L5219（14 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


def _kp_plan_map(user_id, kp_ids):
    """v7.62 KP→计划任务反查 {kp_id: [task]}：一次 IN join 批量。口径与前端「加入计划」
    选择器对齐（非 completed：active+paused 都算，否则挂进暂停计划会“加了但看不见”），
    只看未完成任务，截止日升序含逾期，单 KP 截 3 条防卡面长列表。"""
    ids = sorted({k for k in kp_ids if k})
    if not ids:
        return {}
    rows = db.session.query(StudyPlanTask, StudyPlan.title) \
        .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id) \
        .filter(StudyPlan.user_id == user_id, StudyPlan.status.in_(('active', 'paused')),
                StudyPlanTask.knowledge_point_id.in_(ids),
                StudyPlanTask.status != 'done') \
        .order_by(StudyPlanTask.knowledge_point_id,
                  func.coalesce(StudyPlanTask.due_date, date(9999, 12, 31))) \
        .all()
    today = local_today()
    out = defaultdict(list)
    for t, ptitle in rows:
        if len(out[t.knowledge_point_id]) >= 3:
            continue
        out[t.knowledge_point_id].append({
            'task_id': t.id, 'plan_id': t.plan_id, 'plan_title': ptitle, 'title': t.title,
            'due_date': t.due_date.isoformat() if t.due_date else None,
            'overdue': bool(t.due_date and t.due_date < today)})
    return out

# ── 专业学习路径 + 知识图谱（一期 MVP） ─────────────────────────────

_EDGE_RELATION_TYPES = ('prerequisite', 'related', 'derived')

def _kp_to_dict(kp, with_chapter=True):
    d = {
        'id': kp.id, 'chapter_id': kp.chapter_id, 'name': kp.name,
        'description': kp.description, 'order_num': kp.order_num,
        'difficulty': kp.difficulty, 'status': kp.status,
    }
    if with_chapter and kp.chapter:
        d['chapter_name'] = kp.chapter.name
        d['course_id'] = kp.chapter.course_id
    return d

# ── 知识点 CRUD（登录可读写，全民共建） ────────────────────────────

@api_learning_bp.route('/learning/knowledge-points', methods=['GET'])
def api_kp_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    chapter_id = request.args.get('chapter_id', type=int)
    major_id = request.args.get('major_id', type=int)
    show_all = request.args.get('all') == '1'  # 全民共建：含已下线知识点管理视图

    q = KnowledgePoint.query
    if chapter_id:
        q = q.filter(KnowledgePoint.chapter_id == chapter_id)
    elif major_id:
        q = q.join(Chapter, KnowledgePoint.chapter_id == Chapter.id) \
             .join(Course, Chapter.course_id == Course.id) \
             .filter(Course.major_id == major_id)
    if not show_all:
        q = q.filter(KnowledgePoint.status == 'active')

    kps = q.order_by(KnowledgePoint.chapter_id, KnowledgePoint.order_num, KnowledgePoint.id).all()
    return jsonify([_kp_to_dict(kp) for kp in kps])

@api_learning_bp.route('/learning/knowledge-points', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_kp_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    chapter_id = data.get('chapter_id')
    name = (data.get('name') or '').strip()
    if not chapter_id or not name:
        return jsonify({'message': '章节与知识点名称不能为空'}), 400
    if not db.session.get(Chapter, chapter_id):
        return jsonify({'message': '章节不存在'}), 404

    kp = KnowledgePoint(
        chapter_id=chapter_id, name=name[:80],
        description=(data.get('description') or '').strip() or None,
        order_num=int(data.get('order_num', 0) or 0),
        difficulty=data.get('difficulty', 'easy'),
    )
    db.session.add(kp)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该章节下已存在同名知识点'}), 400
    return jsonify({'id': kp.id, 'message': '创建成功'})

@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>', methods=['PUT'])
def api_kp_update(kp_id):
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    data = request.get_json(silent=True) or {}
    for k in ('name', 'description', 'order_num', 'difficulty', 'status'):
        if k in data:
            setattr(kp, k, data[k])
    if 'chapter_id' in data and data['chapter_id']:
        if not db.session.get(Chapter, data['chapter_id']):
            return jsonify({'message': '目标章节不存在'}), 404
        kp.chapter_id = data['chapter_id']
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该章节下已存在同名知识点'}), 400
    return jsonify({'message': '已更新'})

@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>', methods=['DELETE'])
def api_kp_delete(kp_id):
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    kp.status = 'deprecated'  # 软删，保留历史路径/图谱引用
    db.session.commit()
    return jsonify({'message': '已下线（软删除）'})

@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>/questions', methods=['GET'])
def api_kp_questions(kp_id):
    """知识点关联题目列表（_question_min_dict 不含答案/解析，学生可安全查看）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404
    return jsonify([_question_min_dict(q) for q in kp.questions])

# 单次可挂题上限：与下游练习会话的取题上限（practice/start 的 50）对齐，
# 挂再多也用不上，只会让卡片列表与节点小测抽题变慢
_KP_BIND_LIMIT = 50

@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>/questions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_kp_bind_questions(kp_id):
    """绑定题目到知识点（全量同步：question_ids 为最终关联集合）。

    v7.54 接线说明：这个端点写了好几个版本，但**全站没有任何页面调用过它**（前端只有
    两处读、零处写），于是 question_knowledge_point 在真实库里一直是 0 行（实测
    KP=25 / Question=23 / 关联=0），而按知识点练题、节点小测、错题计数、做题后写
    掌握度全都从这张表取题——不是缺后端，是后端与前端中间断了。本版在「我的知识点」
    卡片上补上挂题面板接回它，并顺便加 50 道上限（旧版不截断，一次能挂进整个题库，
    而下游练习会话最多只取 50 道，挂多了只会让卡片列表和节点小测抽题变慢）。
    写门保持与同组 KP  PUT/DELETE 一致（全民共建、登录可写），不在本版改口径。
    """
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    data = request.get_json(silent=True) or {}
    qids = data.get('question_ids') or []
    if not isinstance(qids, list):
        return jsonify({'message': 'question_ids 须为数组'}), 400
    qids = qids[:_KP_BIND_LIMIT]

    questions = Question.query.filter(Question.id.in_(qids)).all() if qids else []
    kp.questions = questions
    db.session.commit()
    return jsonify({'message': '已更新关联题目', 'count': len(questions)})

# ── 知识点关系边 CRUD（登录可读写，全民共建） ──────────────────────

@api_learning_bp.route('/learning/knowledge-edges', methods=['GET'])
def api_edge_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    major_id = request.args.get('major_id', type=int)
    q = KnowledgeEdge.query
    if major_id:
        q = q.join(KnowledgePoint, KnowledgeEdge.source_id == KnowledgePoint.id) \
             .join(Chapter, KnowledgePoint.chapter_id == Chapter.id) \
             .join(Course, Chapter.course_id == Course.id) \
             .filter(Course.major_id == major_id)

    edges = q.all()
    return jsonify([{
        'id': e.id, 'source_id': e.source_id, 'target_id': e.target_id,
        'source_name': e.source.name if e.source else None,
        'target_name': e.target.name if e.target else None,
        'relation_type': e.relation_type, 'weight': e.weight,
    } for e in edges])

@api_learning_bp.route('/learning/knowledge-edges', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_edge_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    source_id = data.get('source_id')
    target_id = data.get('target_id')
    relation_type = data.get('relation_type', 'prerequisite')
    if not source_id or not target_id:
        return jsonify({'message': 'source_id 与 target_id 不能为空'}), 400
    if source_id == target_id:
        return jsonify({'message': '不允许自环关系'}), 400
    if relation_type not in _EDGE_RELATION_TYPES:
        return jsonify({'message': '无效的关系类型'}), 400
    if not db.session.get(KnowledgePoint, source_id) or not db.session.get(KnowledgePoint, target_id):
        return jsonify({'message': '知识点不存在'}), 404

    edge = KnowledgeEdge(
        source_id=source_id, target_id=target_id,
        relation_type=relation_type,
        weight=float(data.get('weight', 1.0) or 1.0),
    )
    db.session.add(edge)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该关系已存在'}), 400
    return jsonify({'id': edge.id, 'message': '创建成功'})

@api_learning_bp.route('/learning/knowledge-edges/<int:edge_id>', methods=['DELETE'])
def api_edge_delete(edge_id):
    user, err = _require_login()
    if err:
        return err

    edge = db.session.get(KnowledgeEdge, edge_id)
    if not edge:
        return jsonify({'message': '关系不存在'}), 404
    db.session.delete(edge)
    db.session.commit()
    return jsonify({'message': '已删除'})

# ── 知识图谱查询 ───────────────────────────────────────────────────

def _my_kp_ids(user_id):
    """「我的知识点」唯一口径：掌握度记录 ∪ 我写过的笔记 ∪ 我沉淀过资料的知识点。

    v7.51 抽成单一来源：此前这个集合只在 my-knowledge 里内联算了一份，图谱接口
    的 mine=1 只叠加字段不过滤，于是同一页出现「共 5 个知识点」与「25 个知识点」
    两个数（真库实测：knowledge_mastery/user_kp_note 均 0 行，5 个来自资料，
    25 个是整个专业的存量节点）—— 用户看到的是同一个页面的两个互相打脸的口径。
    """
    ids = {m.knowledge_point_id for m in KnowledgeMastery.query.filter_by(user_id=user_id).all()}
    ids |= {n.knowledge_point_id for n in UserKpNote.query.filter_by(user_id=user_id).all()}
    ids |= {r[0] for r in db.session.query(StudyMaterial.knowledge_point_id).filter(
        StudyMaterial.user_id == user_id,
        StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.isnot(None)).distinct().all()}
    return ids

@api_learning_bp.route('/learning/knowledge-graph', methods=['GET'])
def api_knowledge_graph():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path_id = request.args.get('path_id', type=int)
    major_id = request.args.get('major_id', type=int)

    if path_id:
        path = db.session.get(LearningPath, path_id)
        if not path:
            return jsonify({'message': '学习路径不存在'}), 404
        enrollment = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
        if not _can_view_path(path, user.id, enrollment):
            return jsonify({'message': '该路径未公开，无法查看'}), 403
        kp_ids = {n.knowledge_point_id for n in path.nodes
                  if n.node_type == 'knowledge_point' and n.knowledge_point_id}
    elif major_id:
        kp_ids = {row[0] for row in db.session.query(KnowledgePoint.id)
                  .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
                  .join(Course, Chapter.course_id == Course.id)
                  .filter(Course.major_id == major_id,
                          KnowledgePoint.status == 'active').all()}
    else:
        return jsonify({'message': '请提供 major_id 或 path_id'}), 400

    # mine=1：为节点叠加当前用户掌握度/笔记/着色信息（个人掌握地图）
    # only_mine=1：把范围收敛到「我的知识点」，与本页顶部计数同口径；不带则维持
    # 全专业拓扑（教师端/图谱视图仍要看完整关系网，不能被个人口径截断）
    mine = request.args.get('mine') in ('1', 'true', 'True')
    mine_ids = _my_kp_ids(user.id) if mine else set()
    scope_total = len(kp_ids)
    if mine and request.args.get('only_mine') in ('1', 'true', 'True'):
        kp_ids = kp_ids & mine_ids

    def _payload(node_list, edge_list):
        return jsonify({
            'nodes': node_list, 'edges': edge_list,
            'total': scope_total,          # 所选范围（专业/路径）的知识点总数
            'mine_total': len(mine_ids),   # 我名下有资产的知识点总数
        })

    if not kp_ids:
        return _payload([], [])

    kps = KnowledgePoint.query.filter(KnowledgePoint.id.in_(kp_ids)).all()
    edges = KnowledgeEdge.query.filter(
        KnowledgeEdge.source_id.in_(kp_ids),
        KnowledgeEdge.target_id.in_(kp_ids)).all()

    now = utcnow() if mine else None
    mmap = nmap = None
    if mine:
        mmap = {m.knowledge_point_id: m for m in KnowledgeMastery.query.filter_by(user_id=user.id).all()}
        nmap = {n.knowledge_point_id for n in UserKpNote.query.filter_by(user_id=user.id).all()}

    def _node_extra(kp):
        if not mine:
            return {}
        m = mmap.get(kp.id)
        raw = (m.level if m else 0) or 0.0
        shown = eng.decayed_level(raw, m.last_verified_at if m else None, now)
        return {
            'mastery': shown,
            'mastery_raw': round(raw, 1),
            'level_status': ('mastered' if shown >= eng.MASTERED_LEVEL else
                             'learning' if shown > 0 else 'untouched'),
            'decay_risk': raw >= eng.DECAY_RISK_RAW and shown < eng.DECAY_RISK_SHOWN,
            'has_note': kp.id in nmap,
            'is_mine': kp.id in mine_ids,
        }

    return _payload([
        dict({
            'id': kp.id, 'name': kp.name, 'description': kp.description,
            'difficulty': kp.difficulty, 'chapter_id': kp.chapter_id,
            'chapter_name': kp.chapter.name if kp.chapter else None,
        }, **_node_extra(kp)) for kp in kps
    ], [{
        'id': e.id, 'source': e.source_id, 'target': e.target_id,
        'relation_type': e.relation_type, 'weight': e.weight,
    } for e in edges])

# ── 知识库：我的知识点 / 笔记 / 证书 / 图谱着色 ──────────────

# 单个知识点卡片携带的资料条数上限：总数由 material_count 给出，列表只截最近几条
_KNOWLEDGE_MATERIAL_LIMIT = 8

@api_learning_bp.route('/learning/my-knowledge', methods=['GET'])
def api_my_knowledge():
    """我沉淀过的一切知识点（掌握度/笔记/关联资料/错题数），按 专业→课程→章节 层级"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    masteries = KnowledgeMastery.query.filter_by(user_id=user.id).all()
    mmap = {m.knowledge_point_id: m for m in masteries}
    notes = UserKpNote.query.filter_by(user_id=user.id).all()
    nmap = {n.knowledge_point_id: n for n in notes}

    # 预加载涉及的知识点及其章节/课程/专业链。收录口径见 _my_kp_ids()（资产驱动：
    # 只用 AI 生成过教案、还没刷过题的账号也要看得见自己的资产，v7.14 定案）。
    kp_ids = sorted(_my_kp_ids(user.id))
    if not kp_ids:
        return jsonify({'majors': [], 'total': 0})
    kps = KnowledgePoint.query.filter(KnowledgePoint.id.in_(kp_ids)).all()

    # 资料库反向索引：我的 active 资料按知识点归组（v7.14 打通知识库↔资料库）。
    # 只取本人资料，他人公开资料不混进「我的」；单 KP 截断避免树里塞长篇目录。
    mat_map = defaultdict(list)
    from ai_service import material_kind_name
    mats = StudyMaterial.query.filter(
        StudyMaterial.user_id == user.id,
        StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.in_(kp_ids)
    ).order_by(StudyMaterial.updated_at.desc()).all()
    for mt in mats:
        mat_map[mt.knowledge_point_id].append(
            {'id': mt.id, 'kind': mt.kind, 'kind_name': material_kind_name(mt.kind),
             'title': mt.title})

    # v7.43 方案 A6：反链「该 KP 属于哪些学习路径」，一次 IN join 批量（A7 的 _kp_path_map 同源）
    paths_map = _kp_path_map(kp_ids)
    # v7.62 「我的知识点」↔「学习计划」联动：KP 卡反查进行中计划未完成任务（同款批量口径）
    plans_map = _kp_plan_map(user.id, kp_ids)

    # v7.54 该知识点名下挂了几道题：决定前端「练 5 题」是真能点还是该换成「挂题」。
    # 一次 GROUP BY 取齐，不逐 KP 查（旧口径在这栽过 N+1，见 L5051 的批量写法）
    qcnt = dict(db.session.query(question_knowledge_point.c.knowledge_point_id,
                                 db.func.count(question_knowledge_point.c.question_id))
                .filter(question_knowledge_point.c.knowledge_point_id.in_(kp_ids))
                .group_by(question_knowledge_point.c.knowledge_point_id).all())

    now = utcnow()
    # 未掌握错题总数（按题目→KP 映射累加，仅作风险参考）
    wrong_qids = [w.question_id for w in WrongAnswerRecord.query.filter_by(
        user_id=user.id, is_mastered=False).all()]
    wrong_kp_count = defaultdict(int)
    if wrong_qids:
        rows = db.session.query(question_knowledge_point.c.question_id,
                               question_knowledge_point.c.knowledge_point_id) \
            .filter(question_knowledge_point.c.question_id.in_(wrong_qids)).all()
        wq2kp = defaultdict(list)
        for qid, kp in rows:
            wq2kp[qid].append(kp)
        counted = set()
        for qid in wrong_qids:
            for kp in wq2kp.get(qid, []):
                if (qid, kp) not in counted:
                    wrong_kp_count[kp] += 1
                    counted.add((qid, kp))

    tree = {}
    for kp in kps:
        ch = kp.chapter
        course = ch.course if ch else None
        major = course.major if course else None
        m = mmap.get(kp.id)
        raw = (m.level if m else 0) or 0.0
        shown = eng.decayed_level(raw, m.last_verified_at if m else None, now)
        risk = raw >= eng.DECAY_RISK_RAW and shown < eng.DECAY_RISK_SHOWN
        major_key = (major.id if major else 0, major.name if major else '未分类')
        course_key = (course.id if course else 0, course.name if course else '未分类')
        chapter_key = (ch.id if ch else 0, ch.name if ch else '未分类')
        tree.setdefault(major_key, {}).setdefault(course_key, {}).setdefault(chapter_key, []).append({
            'knowledge_point_id': kp.id, 'name': kp.name,
            'difficulty': kp.difficulty,
            'mastery_raw': round(raw, 1), 'mastery_shown': shown,
            'level_status': ('mastered' if shown >= eng.MASTERED_LEVEL else
                             'learning' if shown > 0 else 'untouched'),
            'decay_risk': risk,
            'has_note': kp.id in nmap,
            'note_excerpt': (nmap[kp.id].content[:80] if kp.id in nmap else None),
            'materials': mat_map.get(kp.id, [])[:_KNOWLEDGE_MATERIAL_LIMIT],
            'material_count': len(mat_map.get(kp.id, [])),
            'wrong_count': wrong_kp_count.get(kp.id, 0),
            'question_count': qcnt.get(kp.id, 0),   # v7.54：0 道题的知识点练不了，前端据此换文案
            'in_paths': paths_map.get(kp.id, []),   # v7.43 A6：路径反链
            'in_plans': plans_map.get(kp.id, []),   # v7.62：计划任务反链
            'last_verified_at': iso_local(m.last_verified_at) if m else None,
        })

    out = []
    total = 0
    for (mid, mname), courses in tree.items():
        courses_out = []
        for (cid, cname), chapters in courses.items():
            chapters_out = []
            for (hid, hname), kp_list in chapters.items():
                kp_list.sort(key=lambda x: -x['mastery_shown'])
                total += len(kp_list)
                chapters_out.append({'chapter_id': hid, 'name': hname,
                                     'knowledge_points': kp_list})
            courses_out.append({'course_id': cid, 'name': cname, 'chapters': chapters_out})
        out.append({'major_id': mid, 'major_name': mname, 'courses': courses_out})
    out.sort(key=lambda x: x['major_name'])
    return jsonify({'majors': out, 'total': total})

@api_learning_bp.route('/learning/kp-notes', methods=['GET'])
def api_note_get():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kp_id = request.args.get('knowledge_point_id', type=int)
    if not kp_id:
        return jsonify({'message': '请提供 knowledge_point_id'}), 400
    note = UserKpNote.query.filter_by(user_id=user.id, knowledge_point_id=kp_id).first()
    return jsonify({
        'knowledge_point_id': kp_id,
        'content': note.content if note else '',
        'updated_at': iso_local(note.updated_at) if note else None,
    })

@api_learning_bp.route('/learning/kp-notes/<int:kp_id>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_upsert(kp_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if not db.session.get(KnowledgePoint, kp_id):
        return jsonify({'message': '知识点不存在'}), 404
    data = request.get_json(silent=True) or {}
    content = (data.get('content') or '').strip()
    if len(content) > 5000:
        return jsonify({'message': '笔记内容不能超过 5000 字'}), 400
    note = UserKpNote.query.filter_by(user_id=user.id, knowledge_point_id=kp_id).first()
    if not note:
        note = UserKpNote(user_id=user.id, knowledge_point_id=kp_id, content=content)
        db.session.add(note)
    else:
        note.content = content
    db.session.commit()
    return jsonify({'message': '已保存', 'updated_at': iso_local(note.updated_at)})

@api_learning_bp.route('/learning/kp-notes/<int:kp_id>/ai-polish', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_note_polish(kp_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404
    data = request.get_json(silent=True) or {}
    text = (data.get('content') or '').strip()
    if not text:
        return jsonify({'message': '请先输入笔记内容'}), 400
    try:
        from ai_service import ai_polish_note
        polished = ai_polish_note(db.session, kp.name, text)
    except Exception:
        logger.exception('AI 润色笔记失败')
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500
    return jsonify({'polished': polished})