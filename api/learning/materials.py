"""自我学习模块 拆分产物（v8.0 Phase A）：子域 materials。

整段搬移自 api/learning_routes.py L2187-L9605（24 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


def _get_or_create_topic_container(topic_title):
    """为自由主题取得/创建「专业→课程→章节」命名空间容器（幂等、服务端代建，无角色门禁）。"""
    major = Major.query.filter_by(name=SELF_LEARN_MAJOR_NAME).first()
    if not major:
        major = Major(name=SELF_LEARN_MAJOR_NAME[:50],
                      description=SELF_LEARN_DESC_TOPIC)
        db.session.add(major)
        db.session.flush()
    course_name = (topic_title or '自由主题')[:50]
    course = Course.query.filter_by(major_id=major.id, name=course_name).first()
    if not course:
        course = Course(name=course_name, major_id=major.id,
                        credit=resolve_course_credit(course_name, None))
        db.session.add(course)
        db.session.flush()
    chapter = Chapter.query.filter_by(course_id=course.id, name=TOPIC_CHAPTER_NAME).first()
    if not chapter:
        chapter = Chapter(name=TOPIC_CHAPTER_NAME, course_id=course.id, order_num=1)
        db.session.add(chapter)
        db.session.flush()
    return major, course, chapter

@api_learning_bp.route('/learning/topics/plan-full', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_topic_plan_full():
    """自由主题一键闭环：任意主题→服务端建命名空间容器→AI 生成学习路径+知识点+依赖边（知识图谱）
    →据这些真实知识点建学习计划+任务（任务绑定知识点→打通掌握度/错题本）。全民可用，不分教师/学生。"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    desc = (data.get('description') or '').strip()
    if not title and not desc:
        return jsonify({'message': '请填写学习主题或描述'}), 400
    topic = (title or desc)[:60]
    desc = desc or topic

    try:
        start = date.fromisoformat(data['start_date']) if data.get('start_date') else local_today()
    except (ValueError, TypeError):
        start = local_today()
    end = None
    if data.get('end_date'):
        try:
            end = date.fromisoformat(data['end_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '结束日期格式错误'}), 400
    if end and end < start:
        return jsonify({'message': '结束日期不能早于开始日期'}), 400
    if not end:
        end = start + timedelta(days=56)  # 未选周期默认两个月（八周）
    days = max(1, (end - start).days)

    # 1) 命名空间容器（专业→课程→章节）
    major, course, chapter = _get_or_create_topic_container(topic)

    # 2) 复用现成引擎生成路径骨架（知识点+依赖边+节点），AI 不可用则报错降级
    try:
        from ai_service import ai_generate_path_skeleton
        path, stats = ai_generate_path_skeleton(
            db.session, major.id, topic, [chapter.id],
            description=desc, creator_id=user.id, learning_goal=desc,
            start_date=start, target_end_date=end,
        )
    except Exception:
        logger.exception('自由主题闭环：AI 生成路径骨架失败')
        return jsonify({'message': 'AI 生成失败，请稍后重试，或改用“基于已有课程”模式'}), 502

    _enroll_creator(path, user.id)   # 自己的路径：生成即加入

    # 3) 学习计划：任务直接绑定骨架生成的知识点，与路径节点/图谱/掌握度同源
    plan = StudyPlan(user_id=user.id, title=topic, description=desc,
                     start_date=start, end_date=end, status='active')
    db.session.add(plan)
    db.session.flush()
    nodes = [n for n in path.nodes if n.node_type == 'knowledge_point' and n.knowledge_point_id]
    step = max(1, round(days / len(nodes))) if nodes else days
    order = 0
    for i, n in enumerate(nodes):
        kp = db.session.get(KnowledgePoint, n.knowledge_point_id)
        if not kp:
            continue
        order += 1
        due = start + timedelta(days=min(days, (i + 1) * step) - 1)
        db.session.add(StudyPlanTask(
            plan_id=plan.id, order_num=order,
            title=f'掌握「{kp.name}」并完成配套练习', task_type='knowledge_point',
            knowledge_point_id=kp.id, estimated_minutes=n.estimated_minutes or 45,
            question_count=5, due_date=due))
    path_id, plan_id, tasks_total = path.id, plan.id, order
    db.session.commit()

    # v7.18 需求 a：这类一键闭环要等 AI 30–60 秒，用户很可能已切页/刷新，
    # 仅靠当场 ElMessage 根本看不到；异常单独裹，不让通知写挂把已成功的生成报成失败
    try:
        create_notification(
            user.id, '学习规划已应用',
            f'主题《{topic}》已形成为你的学习计划：{tasks_total} 个任务，'
            f'同时生成学习路径与知识图谱（{stats["kp_created"] + stats["kp_existing"]} 个知识点'
            f'/{stats["edges_created"]} 条关联）。',
            type='success', related_type='plan', related_id=plan_id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 自由主题闭环应用通知创建失败 plan_id=%s', plan_id)

    return jsonify({
        'path_id': path_id, 'plan_id': plan_id, 'course_id': course.id,
        'kp_created': stats['kp_created'], 'kp_existing': stats['kp_existing'],
        'edges_created': stats['edges_created'], 'nodes_created': stats['nodes_created'],
        'tasks_total': tasks_total,
        'graph_url': f'/learning/graph?path_id={path_id}',
        'message': (f'已闭环生成：学习路径 + 知识图谱（{stats["kp_created"] + stats["kp_existing"]} 个知识点'
                    f'/{stats["edges_created"]} 条关联）+ 学习计划（{tasks_total} 个任务）'),
    })

@api_learning_bp.route('/learning/material-jobs/<string:batch_id>', methods=['GET'])
def api_material_batch_progress(batch_id):
    """批次进度轮询：{total, pending, running, done, failed, items}。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    from ai_service import batch_info
    info = batch_info(batch_id, user.id)
    info['finished'] = (info['total'] == 0
                        or (info['pending'] == 0 and info['running'] == 0))
    return jsonify(info)

@api_learning_bp.route('/learning/material-jobs/<string:batch_id>/retry', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_batch_retry(batch_id):
    """重试批内失败项（超限终态不自动复活，靠这里人工重放）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    from ai_service import retry_failed
    n = retry_failed(batch_id, user.id)
    return jsonify({'retried': n, 'message': f'已重投 {n} 份失败作业' if n else '没有失败项'})

# ═══════════ v4.5 学习社区：个人资料库 / 广场 / 社交 / AI 治理 ═══════════

# 资料形态全集：AI 可生成的形态（见 services.MATERIAL_TEMPLATES）+ 手写。新增 AI
# 形态需同时改模板、models 的 _material_kind_ck 与一条改 CHECK 的迁移（有护栏用例）。
_MATERIAL_KINDS = ('video_script', 'mindmap', 'lecture', 'summary', 'quiz',
                   'lesson_plan', 'manual')

def _get_own_material(user, mid):
    m = db.session.get(StudyMaterial, mid)
    if not m or m.user_id != user.id:
        return None, (jsonify({'message': '资料不存在'}), 404)
    return m, None

@api_learning_bp.route('/learning/materials/generate', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_material_generate():
    """AI 多形态资料生成：kind=auto 时先判体量再选形态；生成后自动入库（私有）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    prompt = str(data.get('prompt') or '').strip()
    if not prompt:
        return jsonify({'message': '请输入知识点主题'}), 400
    prompt = prompt[:500]
    kind = str(data.get('kind') or 'auto')
    subject = str(data.get('subject') or '').strip()[:50] or None
    difficulty = str(data.get('difficulty') or '').strip()[:20] or None

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    from ai_service import ai_generate_material, ai_decide_material_kind
    t0 = time.perf_counter()
    decided_by = kind
    if kind == 'auto':
        kind = ai_decide_material_kind(db.session, prompt)
    content, degraded = ai_generate_material(db.session, prompt, kind, subject, difficulty)

    # v7.53：知识点卡片就地生成时显式带 kp，不再靠「名字全等」猜归属——KnowledgePoint 的
    # 唯一约束是 (chapter_id, name)（models.py L514），同名 KP 可以跨章节存在，旧写法的
    # .first() 会任选一个（把资料挂到别人那节上去）；KP 改过名或 prompt 与名字差一个空格时
    # 则静默不绑定，资料进了库却在知识点卡片「关联文档」里永远看不见。带 id 时以 id 为准，
    # 仅当 id 无效（不存在/已软删）才回落按名匹配，保持旧调用方（资料库手动生成）行为不变。
    kp_id = data.get('knowledge_point_id')
    try:
        kp_id = int(kp_id) if kp_id not in (None, '') else None
    except (TypeError, ValueError):
        kp_id = None      # 前端传了字符串/脏值也不能让整次生成 500
    kp = db.session.get(KnowledgePoint, kp_id) if kp_id else None
    if kp is not None and kp.status != 'active':
        kp = None
    if kp is None:
        kp = KnowledgePoint.query.filter(func.lower(KnowledgePoint.name) == prompt.lower()).first()
    m = StudyMaterial(user_id=user.id,
                      folder_id=data.get('folder_id') or None,
                      kind=kind, title=prompt[:200], content=content[:30000],
                      subject=subject, difficulty=difficulty,
                      knowledge_point_id=kp.id if kp else None, source='ai')
    if m.folder_id:
        folder = db.session.get(StudyFolder, m.folder_id)
        if not folder or folder.user_id != user.id:
            m.folder_id = None
    db.session.add(m)
    charge_ai_quota(user)
    log_ai_usage(user.id, 'material:' + kind,
                 'degraded' if degraded else 'success',
                 (time.perf_counter() - t0) * 1000)
    db.session.commit()
    # v7.18 需求 b：单份生成也要进消息提示。用户点「开始生成」后动辄十几秒，
    # 中途切页/刷新就错过当场 toast；降级（AI 不可用）不发通知，否则是在误报成功
    if not degraded:
        try:
            from ai_service import material_kind_name
            create_notification(
                user.id, f'{material_kind_name(kind)}已生成',
                f'「{m.title}」已存入资料库，可在线阅读或在资料库设为公开。',
                type='success', related_type='material', related_id=m.id)
        except Exception:
            db.session.rollback()
            logger.exception('[learning] 资料生成通知创建失败 material_id=%s', m.id)
    from ai_service import material_kind_name as _mkn
    return jsonify({'material': _material_to_dict(m, with_content=True),
                    'kind': kind, 'kind_name': _mkn(kind), 'decided_by': decided_by,
                    'source': 'rule' if degraded else 'ai'})

# v7.66 主文件默认由“讲义”形态承担（lecture 结构化讲义 / mindmap 讲义+导图）。
_MATERIAL_HEAD_KINDS = ('lecture', 'mindmap')

def _material_group_key(m):
    """成组维度：知识点 > 文件夹 > 单份（无归属时每份自成一组）。"""
    if m.knowledge_point_id:
        return ('kp', m.knowledge_point_id)
    if m.folder_id:
        return ('folder', m.folder_id)
    return ('solo', m.id)

def _order_materials_by_group(mats):
    """把资料按「主文件打头 + 同主题成组」重排，返回 [(m, is_head, head_id)]。

    组内：手动 is_primary 优先→讲义形态优先→其余按更新时间倒序——即
    习题/摘要与其它文档与主文件联动成组、但不占首位。组间按各组的最大
    更新时间倒序（最近动过的主题置顶）。updated_at 列 NOT NULL，不担心空值比较。
    """
    from collections import OrderedDict
    groups = OrderedDict()
    for m in mats:
        groups.setdefault(_material_group_key(m), []).append(m)
    def _rank(m):
        return (1 if m.is_primary else 0,
                1 if m.kind in _MATERIAL_HEAD_KINDS else 0,
                m.updated_at)
    ordered = []
    for items in groups.values():
        items_sorted = sorted(items, key=_rank, reverse=True)
        ordered.append(items_sorted)
    ordered.sort(key=lambda g: max(m.updated_at for m in g), reverse=True)
    out = []
    for group in ordered:
        head_id = group[0].id
        for idx, m in enumerate(group):
            out.append((m, idx == 0, head_id))
    return out

@api_learning_bp.route('/learning/materials', methods=['GET'])
def api_material_list():
    """我的资料库：支持关键词/类型/文件夹/知识点/收藏（favorite=1 看收藏）筛选"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    kind = request.args.get('kind')
    folder_id = request.args.get('folder_id', type=int)
    kp_id = request.args.get('knowledge_point_id', type=int)
    fav_only = request.args.get('favorite') == '1'
    # v7.58 知识点索引：按 专业/课程/章节 层级筛选。只对「我的资料」生效——收藏栏走
    # MaterialFavorite、公开栏走 /explore，与 v7.53 不吃 knowledge_point_id 同一条口径
    major_id = request.args.get('major_id', type=int)
    course_id = request.args.get('course_id', type=int)
    chapter_id = request.args.get('chapter_id', type=int)
    untagged = request.args.get('untagged') == '1'

    if fav_only:
        # v7.54 修一个真缺陷：收藏栏此前只认 favorite=1，把顶部搜索框的 q 与形态
        # 分栏的 kind 直接丢弃（前端 MaterialLibrary.vue 是拿同一套 params 发的，
        # L309/316），所以在收藏栏搜关键词列表纹丝不动。folder_id / knowledge_point_id
        # 两项仍不吃：收藏的是别人的资料，其文件夹与知识点归属不属于「我的」口径。
        items = (MaterialFavorite.query.filter_by(user_id=user.id)
                 .order_by(MaterialFavorite.id.desc()).all())
        mats = [f.material for f in items
                if f.material and (f.material.status == 'active' or f.material.user_id == user.id)]
        if q:
            # Python 侧比而不是拼 LIKE：搜索词里允许出现 % 与 _，LIKE 会把它们当通配
            # 符用（与 api_note_list 的 tag_deep 同一处理，L6969-6974）
            mats = [m for m in mats if q in (m.title or '') or q in (m.content or '')]
        if kind in _MATERIAL_KINDS:
            mats = [m for m in mats if m.kind == kind]
    else:
        query = StudyMaterial.query.filter(StudyMaterial.user_id == user.id,\
                                           StudyMaterial.status == 'active')
        if q:
            query = query.filter(or_(StudyMaterial.title.like(f'%{q}%'),
                                     StudyMaterial.content.like(f'%{q}%')))
        if kind in _MATERIAL_KINDS:
            query = query.filter(StudyMaterial.kind == kind)
        if folder_id is not None:
            query = query.filter(StudyMaterial.folder_id == folder_id)
        # v7.43 方案 A1：节点学习页按知识点就地列本人资料（口径与 my-knowledge 的
        # 资料桥一致：只认本人 active，他人公开资料不混进「我的」视图）
        if kp_id:
            query = query.filter(StudyMaterial.knowledge_point_id == kp_id)
        if untagged:
            # 未挂知识点桶：层级筛选走 join，没挂的资料在任何一级都数不到它，
            # 必须有这个显式出口，否则「全部 15 份 / 树上共 9 份」对不上账
            query = query.filter(StudyMaterial.knowledge_point_id.is_(None))
        elif major_id or course_id or chapter_id:
            query = query.join(KnowledgePoint,
                               StudyMaterial.knowledge_point_id == KnowledgePoint.id)
            if chapter_id:
                query = query.filter(KnowledgePoint.chapter_id == chapter_id)
            if course_id or major_id:
                query = query.join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
                if course_id:
                    query = query.filter(Chapter.course_id == course_id)
                if major_id:
                    query = (query.join(Course, Chapter.course_id == Course.id)
                             .filter(Course.major_id == major_id))
        mats = query.order_by(StudyMaterial.updated_at.desc()).limit(200).all()
    if fav_only:
        # 收藏栏是平铺视图（收藏的是别人的资料，组归属不属于「我的」口径），不套主文件排序
        items = [_material_to_dict(m, current_user_id=user.id) for m in mats]
    else:
        # v7.66 主文件成组：同知识点/文件夹的资料联动排列，讲义/手动指定的主文件
        # 打头，习题与其它文档随其后但不占首位；group_id 下发组首 id 供前端画组
        items = [_material_to_dict(m, current_user_id=user.id, primary=head, group_id=gid)
                 for m, head, gid in _order_materials_by_group(mats)]
    return jsonify({'items': items, 'total': len(mats), 'kind_groups': _kind_groups(user)})

# 归档顺序与「生成学习文档」下拉一致（v7.18 需求 i）：教案一栏、练习题集一栏……
# 名字一律取自 ai_service.services.MATERIAL_KIND_NAMES，不在前端再抄一份，
# 免得改了模板显示名后两边对不上（用户看到的分栏和下拉说的不是一回事）。
_KIND_ORDER = ('mindmap', 'lesson_plan', 'lecture', 'summary', 'quiz', 'video_script', 'manual')

def _kind_groups(user):
    """按形态分组计数：[{kind, name, count}]，含 0 的档也返回。

    统计口径是「本人全部有效资料」，不随搜索词/文件夹/收藏变化：左侧分栏是导航
    骨架，数字乱跳会让人怀疑自己点错了。库里出现表外形态（历史数据或新增形态
    未入顺序表）也要尾随露出来，不能静默吞掉（资产驱动收录的同一条教训）。
    """
    from ai_service import material_kind_name
    rows = (db.session.query(StudyMaterial.kind, func.count(StudyMaterial.id))
            .filter(StudyMaterial.user_id == user.id,
                    StudyMaterial.status == 'active')
            .group_by(StudyMaterial.kind).all())
    counts = dict(rows)
    out = [{'kind': k, 'name': material_kind_name(k), 'count': counts.get(k, 0)}
           for k in _KIND_ORDER]
    # 表外形态直接露码，不拢到「学习文档」——否则看不出是哪个历史/新增形态
    out += [{'kind': k, 'name': k, 'count': c}
            for k, c in counts.items() if k not in _KIND_ORDER]
    return out

@api_learning_bp.route('/learning/materials/index', methods=['GET'])
def api_material_index():
    """v7.58 资料库知识点索引：专业→课程→章节→知识点 四级树 + 未挂知识点桶。

    与 /learning/my-knowledge 的树不是一份：那边是「我的知识资产全景」（掌握度 ∪
    笔记 ∪ 资料，含 0 资料的知识点），这边是纯导航——只收录真的沉淀过资料的知识点，
    树上每个数字都必须点得出对应列表，不然就是引导失败的空分支（v7.14 资产驱动的
    反向教训：资产页宁多勿空，导航页宁准勿空）。
    已下线（deprecated）知识点的资料是真资产，照挂进树并标状态，不静默藏——
    藏了之后「全部 N 份」与树上计数对不上，比多一个后缀难查得多。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (db.session.query(StudyMaterial.knowledge_point_id,
                             func.count(StudyMaterial.id))
            .filter(StudyMaterial.user_id == user.id,
                    StudyMaterial.status == 'active',
                    StudyMaterial.knowledge_point_id.isnot(None))
            .group_by(StudyMaterial.knowledge_point_id).all())
    counts = dict(rows)
    untagged_count = (StudyMaterial.query
                      .filter(StudyMaterial.user_id == user.id,
                              StudyMaterial.status == 'active',
                              StudyMaterial.knowledge_point_id.is_(None))
                      .count())

    tree = {}
    for kp in KnowledgePoint.query.filter(KnowledgePoint.id.in_(sorted(counts))).all():
        ch = kp.chapter
        course = ch.course if ch else None
        major = course.major if course else None
        # 0/「未分类」兜底链断的脏行（与 my-knowledge L5095 同法），这类节点前端不可点——
        # 层级筛选走 join，id=0 发不出有效请求，藏掉反而对不上账
        mk = (major.id if major else 0, major.name if major else '未分类')
        ck = (course.id if course else 0, course.name if course else '未分类')
        hk = (ch.id if ch else 0, ch.name if ch else '未分类',
              (ch.order_num or 0) if ch else 0)
        tree.setdefault(mk, {}).setdefault(ck, {}).setdefault(hk, []).append(kp)

    majors_out = []
    for (mid_, mname), courses in tree.items():
        courses_out = []
        for (cid, cname), chapters in courses.items():
            chapters_out = []
            for (hid, hname, horder), kp_list in chapters.items():
                kp_list.sort(key=lambda x: (x.order_num or 0, x.id))
                kp_out = [{'knowledge_point_id': k.id, 'name': k.name,
                          'material_count': counts.get(k.id, 0),
                          'kp_status': k.status} for k in kp_list]
                chapters_out.append({'chapter_id': hid, 'name': hname,
                                     '_order': horder,
                                     'material_count': sum(x['material_count'] for x in kp_out),
                                     'knowledge_points': kp_out})
            chapters_out.sort(key=lambda c: (c['_order'], c['chapter_id'] or 0))
            for c in chapters_out:
                c.pop('_order')
            courses_out.append({'course_id': cid, 'name': cname,
                                'material_count': sum(c['material_count'] for c in chapters_out),
                                'chapters': chapters_out})
        courses_out.sort(key=lambda c: c['name'])
        majors_out.append({'major_id': mid_, 'major_name': mname,
                           'material_count': sum(c['material_count'] for c in courses_out),
                           'courses': courses_out})
    majors_out.sort(key=lambda m: m['major_name'])
    return jsonify({'majors': majors_out, 'untagged_count': untagged_count,
                    'kp_count': len(counts),
                    'total': sum(counts.values()) + untagged_count})

def _material_kp_arg(data):
    """洗建/改资料 payload 里的 knowledge_point_id，回 (kp_id, 错误文案)。

    - 未传/空串/0/null → (None, None)：等价于「不挂知识点」。空串必须洗，否则
      进 Integer 外键列在 PostgreSQL 上直接 500（v7.56 收尾的同款坑）。
    - 传了但不存在/已下线 → 回错误文案让调用方打 400，不静默丢弃：用户以为挂上了、
      索引树里却永远找不到这份资料，比报一次错难查得多。
    """
    raw = data.get('knowledge_point_id')
    if raw is None or raw == '' or raw == 0 or raw == '0':
        return None, None
    try:
        kp_id = int(raw)
    except (TypeError, ValueError):
        return None, '知识点参数无效'
    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return None, '知识点不存在'
    if kp.status != 'active':
        return None, '该知识点已下线，请换一个选择'
    return kp_id, None

@api_learning_bp.route('/learning/materials', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_create():
    """手写资料入库"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '资料标题不能为空'}), 400
    kp_id, kp_err = _material_kp_arg(data)   # v7.58：不挂 kp 的资料进不了知识点索引
    if kp_err:
        return jsonify({'message': kp_err}), 400
    kind = data.get('kind') if data.get('kind') in _MATERIAL_KINDS else 'manual'
    folder_id = data.get('folder_id') or None
    if folder_id:
        folder = db.session.get(StudyFolder, folder_id)
        if not folder or folder.user_id != user.id:
            folder_id = None
    m = StudyMaterial(user_id=user.id, folder_id=folder_id, kind=kind,
                      title=title[:200], content=str(data.get('content') or '')[:30000],
                      subject=str(data.get('subject') or '').strip()[:50] or None,
                      difficulty=str(data.get('difficulty') or '').strip()[:20] or None,
                      knowledge_point_id=kp_id,
                      attachment_json=_normalize_attachments(data.get('attachments')) or None,
                      source='manual')
    db.session.add(m)
    db.session.commit()
    return jsonify({'message': '已保存', 'material': _material_to_dict(m)})

@api_learning_bp.route('/learning/materials/<int:mid>', methods=['GET'])
def api_material_detail(mid):
    """资料详情：本人可看私有；他人仅可看公开且浏览数 +1；教师可监管看 active"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    is_owner = m.user_id == user.id
    if not is_owner and not m.is_public and not user.is_teacher():
        return jsonify({'message': '资料不存在'}), 404
    if not is_owner:
        m.views = (m.views or 0) + 1
        db.session.commit()
    return jsonify({'material': _material_to_dict(m, with_content=True,
                                                  current_user_id=user.id)})

@api_learning_bp.route('/learning/materials/<int:mid>/attachments/<int:idx>/download',
                       methods=['GET'])
def api_material_attachment_download(mid, idx):
    """资料附件下载/预览（v7.18）：本人永久可用；公开资料任何登录用户可用。

    inline=1 时不给 Content-Disposition: attachment，让浏览器就地开 PDF/图片/视频/
    纯文本（mermaid 导图源文件）；Office 文档不带 inline 语义，统一走下载。
    不直接返 /uploads/ 路径是为了能卡权限：私有资料的附件不该被知道 UUID 的人拿走。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    if m.user_id != user.id and not (m.is_public or user.is_teacher()):
        return jsonify({'message': '无权访问该附件'}), 403
    atts = m.attachment_json or []
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx] if isinstance(atts[idx], dict) else {}
    stored = os.path.basename(str(att.get('stored_name') or ''))
    if not stored:
        # 链接类附件没有本体文件：前端应直接开 url，走到这里当作参数错误
        return jsonify({'message': '该附件是链接，请直接打开网址'}), 400
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, stored, as_attachment=not inline,
                               download_name=att.get('name') or stored)

@api_learning_bp.route('/learning/materials/<int:mid>/export.md', methods=['GET'])
def api_material_export_md(mid):
    """v7.66 导出资料正文为 Markdown：本人永久可用，公开资料与教师监管可见。

    补的是正文下载的缺口——附件一直有 /attachments/<idx>/download，但 Markdown
    正文没有导出口子（心得/笔记都有 export.md，资料库是对齐它们的做法）。权限
    口径与附件下载一致（L8433），但私有资料对他人返 404 而非 403——不暴露存在性，
    与详情接口 L8411 同形。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    if m.user_id != user.id and not (m.is_public or user.is_teacher()):
        return jsonify({'message': '资料不存在'}), 404
    from ai_service import material_kind_name
    meta = [f'> 形态：{material_kind_name(m.kind)}']
    if m.subject:
        meta.append(f'> 学科：{m.subject}')
    meta.append(f'> 更新时间：{fmt_local(m.updated_at, "%Y-%m-%d %H:%M")}')
    lines = [f'# {m.title}', ''] + meta + ['']
    body_md = (m.content or '').strip()
    if body_md:
        lines += [body_md, '']
    atts = _normalize_attachments(m.attachment_json or [])
    if atts:
        lines += ['## 附件', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
        lines.append('')
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', m.title or 'material').strip()[:60] or 'material'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})

@api_learning_bp.route('/learning/materials/<int:mid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_update(mid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        t = str(data.get('title') or '').strip()
        if not t:
            return jsonify({'message': '资料标题不能为空'}), 400
        m.title = t[:200]
    if 'content' in data:
        m.content = str(data.get('content') or '')[:30000]
    if 'folder_id' in data:
        fid = data.get('folder_id') or None
        if fid:
            folder = db.session.get(StudyFolder, fid)
            if not folder or folder.user_id != user.id:
                return jsonify({'message': '文件夹不存在'}), 400
        m.folder_id = fid
    if 'subject' in data:
        m.subject = str(data.get('subject') or '').strip()[:50] or None
    if 'difficulty' in data:
        m.difficulty = str(data.get('difficulty') or '').strip()[:20] or None
    if 'is_public' in data:
        m.is_public = bool(data.get('is_public'))
    if 'knowledge_point_id' in data:
        # v7.58 补挂/改挂/解挂都走这里：显式传 null/空串即解挂（与 subject 等列同一套
        # 「in data 才动」语义），校验不过回 400，不把用户选的知识点静默吞掉
        kp_id, kp_err = _material_kp_arg(data)
        if kp_err:
            return jsonify({'message': kp_err}), 400
        m.knowledge_point_id = kp_id
    if 'attachments' in data:
        # 整列重写而非追加：附件增删都走这里，避免两套口径（前端传全量列表）
        m.attachment_json = _normalize_attachments(data.get('attachments')) or None
    db.session.commit()
    return jsonify({'message': '已保存', 'material': _material_to_dict(m)})

@api_learning_bp.route('/learning/materials/<int:mid>/primary', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_primary(mid):
    """v7.66 设/取消主文件：同组（知识点 > 文件夹 > 单份）内互斥。

    互斥清理逐条取 ORM 对象赋值，不用 `Query.update()`：实时镜像只认 session 的
    new/dirty/deleted（_detach_material_refs 同一条教训），bulk 写会让拷走的
    SQLite 留下多个 is_primary=true 的脏组。primary=false 即取消，允许一组暂无主文件
    （排序自动回退到讲义形态打头）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    want = bool(data.get('primary', True))
    if want:
        key = _material_group_key(m)
        if key[0] != 'solo':
            q = StudyMaterial.query.filter(StudyMaterial.user_id == user.id,
                                           StudyMaterial.status == 'active',
                                           StudyMaterial.id != m.id)
            if key[0] == 'kp':
                q = q.filter(StudyMaterial.knowledge_point_id == m.knowledge_point_id)
            else:
                q = q.filter(StudyMaterial.knowledge_point_id.is_(None),
                             StudyMaterial.folder_id == m.folder_id)
            for sib in q.all():
                sib.is_primary = False
    m.is_primary = want
    db.session.commit()
    return jsonify({'message': '已设为主文件' if want else '已取消主文件',
                    'material': _material_to_dict(m)})

def _detach_material_refs(m):
    """断开指着这份资料的外链：收藏、举报、批量生成作业。

    三条都逐条取 ORM 对象再删/改，不用 `Query.delete()`：实时镜像只认 session 的
    new/dirty/deleted（`utils/sqlite_mirror.py` L280），bulk 写不进捕获，拷走的
    SQLite 里会留下一批指向空号的收藏与举报行（隐患 #24 同形状）。旧单条删除里
    收藏/举报正是走的 bulk，只有 v7.9 补的 MaterialGenJob 改成了 ORM——本版把三条
    收进一个函数，单条与批量共用，免得两份口径各自漂。
    """
    from database.models import MaterialGenJob
    for fav in MaterialFavorite.query.filter_by(material_id=m.id).all():
        db.session.delete(fav)
    for rep in MaterialReport.query.filter_by(material_id=m.id).all():
        db.session.delete(rep)
    for job in MaterialGenJob.query.filter_by(material_id=m.id).all():
        job.material_id = None

@api_learning_bp.route('/learning/materials/<int:mid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_delete(mid):
    """删资料：收藏、举报与生成作业的反向引用一并清理（无级联，手动删）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    # v7.9 批量队列的 material_gen_job.material_id 反向指着本行：不清空则 PG 直接
    # ForeignKeyViolation（删一份批量生成的教案就 500）。SQLite 不强制外键，测试门里
    # 一直看不见——与隐患 #23 同形状。
    _detach_material_refs(m)
    db.session.delete(m)
    db.session.commit()
    return jsonify({'message': '已删除'})

# 一次批量最多处理多少份：与 `api_practice_start` 的 question_ids 上限同形（防一次
# 勾住整库把事务撑大），超出部分直接截断并在响应里回报
_MATERIAL_BATCH_LIMIT = 50

@api_learning_bp.route('/learning/materials/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_admin_batch():
    """批量管理本人资料：删除 / 移到文件夹 / 公开或取消公开（v7.54）。

    函数名不叫 `api_material_batch`：那个 endpoint 名已被 L2275 的「计划批量生成资料」
    占用，重名会在 import 期直接 `AssertionError: View function mapping is overwriting
    an existing endpoint function`（实测撞过，app 连起都起不来）。

    为什么要单独一个端点而不是前端循环发单条请求：`api_material_delete` /
    `api_material_update` 都挂 `DATA_WRITE = 20 per minute`，勾 30 份逐条发必然
    撞 429，用户只看到「请求过多」而列表已经改了一半。这里一次事务办完，
    不可逆的删除与可重做的改档共用一份「只认本人」的口径。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    if action not in ('delete', 'move', 'public'):
        return jsonify({'message': 'action 须为 delete / move / public'}), 400
    ids = []
    for i in (data.get('ids') or [])[:_MATERIAL_BATCH_LIMIT]:
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if i not in ids:
            ids.append(i)
    if not ids:
        return jsonify({'message': '请先选择要操作的资料'}), 400

    folder_id = None
    if action == 'move':
        raw_fid = data.get('folder_id')
        try:
            folder_id = int(raw_fid) if raw_fid else None
        except (TypeError, ValueError):
            return jsonify({'message': '文件夹 id 须为整数或留空'}), 400
        if folder_id:
            folder = db.session.get(StudyFolder, folder_id)
            if not folder or folder.user_id != user.id:
                return jsonify({'message': '文件夹不存在'}), 400

    done, skipped = [], []
    for mid in ids:
        m = db.session.get(StudyMaterial, mid)
        # 不是自己的、或已经不在的：记进 skipped 回报，不能静默吞也不能顺手改
        # 别人的资料（越权写在 v7.32 上传隔离那轮定过口径）
        if not m or m.user_id != user.id:
            skipped.append(mid)
            continue
        if action == 'delete':
            _detach_material_refs(m)
            db.session.delete(m)
        elif action == 'move':
            m.folder_id = folder_id
        else:
            m.is_public = bool(data.get('is_public'))
        done.append(mid)
    db.session.commit()
    label = {'delete': '已删除', 'move': '已移动', 'public': '已更新公开状态'}[action]
    return jsonify({'message': f'{label} {len(done)} 份', 'done': done,
                    'skipped': skipped, 'total': len(ids)})

@api_learning_bp.route('/learning/materials/<int:mid>/favorite', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_favorite_toggle(mid):
    """收藏/取消收藏：仅对公开且未下架的资料生效，自己的资料不可收藏"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active' or not m.is_public:
        return jsonify({'message': '资料不存在或未公开'}), 404
    if m.user_id == user.id:
        return jsonify({'message': '不能收藏自己的资料'}), 400
    exist = MaterialFavorite.query.filter_by(user_id=user.id, material_id=mid).first()
    if exist:
        db.session.delete(exist)
        db.session.commit()
        return jsonify({'message': '已取消收藏', 'favorited': False,
                        'fav_count': len(m.favorites)})
    db.session.add(MaterialFavorite(user_id=user.id, material_id=mid))
    db.session.commit()
    return jsonify({'message': '已收藏', 'favorited': True, 'fav_count': len(m.favorites)})

# ── 资料库文件夹 ────────────────────────────────

def _folder_to_dict(f, count_map=None):
    d = {'id': f.id, 'name': f.name, 'parent_id': f.parent_id,
         'created_at': iso_local(f.created_at)}
    if count_map is not None:
        d['material_count'] = count_map.get(f.id, 0)
    return d

@api_learning_bp.route('/learning/folders', methods=['GET'])
def api_folder_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    folders = StudyFolder.query.filter_by(user_id=user.id).order_by(StudyFolder.id).all()
    rows = db.session.query(StudyMaterial.folder_id, func.count(StudyMaterial.id)) \
        .filter(StudyMaterial.user_id == user.id,
                StudyMaterial.status == 'active',
                StudyMaterial.folder_id.isnot(None)) \
        .group_by(StudyMaterial.folder_id).all()
    count_map = {r[0]: r[1] for r in rows}
    return jsonify({'items': [_folder_to_dict(f, count_map) for f in folders]})

@api_learning_bp.route('/learning/folders', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    if not name:
        return jsonify({'message': '文件夹名称不能为空'}), 400
    parent_id = data.get('parent_id') or None
    if parent_id:
        parent = db.session.get(StudyFolder, parent_id)
        if not parent or parent.user_id != user.id:
            return jsonify({'message': '父文件夹不存在'}), 400
    f = StudyFolder(user_id=user.id, name=name[:50], parent_id=parent_id)
    db.session.add(f)
    db.session.commit()
    return jsonify({'message': '已创建', 'folder': _folder_to_dict(f)})

@api_learning_bp.route('/learning/folders/<int:fid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_update(fid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(StudyFolder, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '文件夹不存在'}), 404
    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    if name:
        f.name = name[:50]
    db.session.commit()
    return jsonify({'message': '已保存', 'folder': _folder_to_dict(f)})

@api_learning_bp.route('/learning/folders/<int:fid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_delete(fid):
    """删文件夹：子文件夹提根，夹内资料归根不连带删"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(StudyFolder, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '文件夹不存在'}), 404
    StudyFolder.query.filter_by(parent_id=fid, user_id=user.id) \
        .update({'parent_id': f.parent_id}, synchronize_session=False)
    StudyMaterial.query.filter_by(folder_id=fid, user_id=user.id) \
        .update({'folder_id': None}, synchronize_session=False)
    db.session.delete(f)
    db.session.commit()
    return jsonify({'message': '已删除'})

# ── 公开资料广场与举报 ────────────────────────────

@api_learning_bp.route('/learning/explore', methods=['GET'])
def api_material_explore():
    """资料广场：全员浏览公开且未下架的资料，支持搜索/筛选/最热最新排序"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    kind = request.args.get('kind')
    subject = (request.args.get('subject') or '').strip()
    sort = request.args.get('sort') or 'latest'

    query = StudyMaterial.query.filter(StudyMaterial.is_public.is_(True),
                                       StudyMaterial.status == 'active')
    if q:
        query = query.filter(or_(StudyMaterial.title.like(f'%{q}%'),
                                 StudyMaterial.content.like(f'%{q}%')))
    if kind in _MATERIAL_KINDS:
        query = query.filter(StudyMaterial.kind == kind)
    if subject:
        query = query.filter(StudyMaterial.subject == subject)
    if sort == 'hot':
        # 热度 = 浏览量 + 收藏数×5，在应用层算（量级小，避免复杂 SQL）
        mats = query.limit(500).all()
        mats.sort(key=lambda m: (m.views or 0) + len(m.favorites) * 5,
                  reverse=True)
        mats = mats[:60]
    else:
        mats = query.order_by(StudyMaterial.updated_at.desc()).limit(60).all()
    subjects = [r[0] for r in db.session.query(StudyMaterial.subject)
                .filter(StudyMaterial.is_public.is_(True),
                        StudyMaterial.status == 'active',
                        StudyMaterial.subject.isnot(None)).distinct().limit(50).all()]
    return jsonify({'items': [_material_to_dict(m, current_user_id=user.id) for m in mats],
                    'subjects': subjects})

@api_learning_bp.route('/learning/materials/<int:mid>/report', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_report(mid):
    """举报公开资料：同一人对同一资料待处理举报幂等"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active' or not m.is_public:
        return jsonify({'message': '资料不存在或未公开'}), 404
    if m.user_id == user.id:
        return jsonify({'message': '不能举报自己的资料'}), 400
    exist = MaterialReport.query.filter_by(material_id=mid, reporter_id=user.id,
                                           status='pending').first()
    if exist:
        return jsonify({'message': '您已举报过该资料，正在处理中'}), 409
    data = request.get_json(silent=True) or {}
    r = MaterialReport(material_id=mid, reporter_id=user.id,
                       reason=str(data.get('reason') or '').strip()[:200])
    db.session.add(r)
    db.session.commit()
    return jsonify({'message': '举报已提交，教师会尽快处理', 'report_id': r.id})

@api_learning_bp.route('/learning/material-reports', methods=['GET'])
def api_material_report_list():
    """教师端：举报列表（默认待处理）"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    status = request.args.get('status') or 'pending'
    rows = (MaterialReport.query.filter_by(status=status)
            .order_by(MaterialReport.created_at.desc()).limit(100).all())
    items = [{'id': r.id, 'material_id': r.material_id,
              'material_title': r.material.title if r.material else None,
              'author': r.material.user.username if r.material and r.material.user else None,
              'reporter': r.reporter.username if r.reporter else None,
              'reason': r.reason, 'status': r.status,
              'note': r.note, 'created_at': iso_local(r.created_at)}
             for r in rows]
    return jsonify({'items': items})

@api_learning_bp.route('/learning/material-reports/<int:rid>/handle', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_report_handle(rid):
    """教师处理举报：remove 下架资料并通知作者；reject 驳回"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    r = db.session.get(MaterialReport, rid)
    if not r or r.status != 'pending':
        return jsonify({'message': '举报不存在或已处理'}), 404
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    if action not in ('remove', 'reject'):
        return jsonify({'message': '参数错误：action 须为 remove/reject'}), 400
    note = str(data.get('note') or '').strip()[:200]
    r.status = 'removed' if action == 'remove' else 'rejected'
    r.handler_id = user.id
    r.note = note
    r.handled_at = utcnow()
    if action == 'remove' and r.material:
        r.material.status = 'removed'
        r.material.is_public = False
        create_notification(r.material.user_id, '您的公开资料已被下架',
                            '《' + (r.material.title or '') + '》因举报经核实被下架，原因：'
                            + (note or '违规内容') + '。修改后可重新公开。',
                            type='warning',
                            related_type='material', related_id=r.material.id, commit=False)
    db.session.commit()
    return jsonify({'message': '已下架' if action == 'remove' else '已驳回举报'})

# ── v7.67 练习题集→题库同步（自我学习产物经共享单一题库进在线考试/作业练习）──

def _material_sync_chain(m):
    """同步建题的专业链：资料自身 KP→章→课→专业，退来源计划的专业。

    返回 (major_id, course_id, chapter_id)；Question.major_id 非空是硬前置，
    推不出时返回 (None, None, None) 由端点引导用户手选（不静默塞默认专业）。"""
    kp = db.session.get(KnowledgePoint, m.knowledge_point_id) if m.knowledge_point_id else None
    if kp:
        chapter = db.session.get(Chapter, kp.chapter_id) if kp.chapter_id else None
        course = db.session.get(Course, chapter.course_id) if chapter and chapter.course_id else None
        if course and course.major_id:
            return course.major_id, course.id, (chapter.id if chapter else None)
    plan = db.session.get(StudyPlan, m.plan_id) if m.plan_id else None
    if plan and plan.major_id:
        return plan.major_id, plan.course_id, None
    return None, None, None

@api_learning_bp.route('/learning/materials/<int:mid>/to-questions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_to_questions(mid):
    """把「练习题集」资料同步进共享题库：creator=本人 / 私有 / source=ai，按题干幂等。

    拍板口径（v7.67）：只同步 kind=quiz；只落 Question——考试/作业与题库同源，
    入表后两模块走既有「选题」流程自然可用，不越权自动建考试/建作业。
    解析走规则主路（quiz 模板本版已定死固定格式），与 Word 导入共用同一解析器，
    确定性路径不耗 AI 额度；重复点击按题干去重不堆题。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    if m.kind != 'quiz':
        return jsonify({'message': '仅「练习题集」类资料可同步题库；讲义课后习题请先另存为练习题集'}), 400
    data = request.get_json(silent=True) or {}
    from api.question_routes import (_parse_question_lines, _normalize_options,
                                     _normalize_knowledge)
    items = [q for q in _parse_question_lines((m.content or '').splitlines())
             if (q.get('content') or '').strip() and (q.get('answer') or '').strip()]
    if not items:
        return jsonify({'message': '正文未解析出题目：旧模板/降级生成的题集请先按新口径重新生成'}), 400
    try:
        explicit = int(data.get('major_id')) if data.get('major_id') not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'message': 'major_id 必须为整数'}), 400
    chain_major, course_id, chapter_id = _material_sync_chain(m)
    if explicit is not None and not db.session.get(Major, explicit):
        return jsonify({'message': '专业不存在'}), 400
    major_id = explicit if explicit is not None else chain_major
    if major_id is None:
        return jsonify({'message': '未能推导专业（资料未挂知识点且无专业计划来源），请选一个专业',
                        'need_major': True}), 400
    kp_fallback = None
    if m.knowledge_point_id:
        kp0 = db.session.get(KnowledgePoint, m.knowledge_point_id)
        kp_fallback = kp0.name if kp0 and kp0.status == 'active' else None
    contents = [it['content'] for it in items]
    exist = {r[0] for r in db.session.query(Question.content).filter(
        Question.creator_id == user.id, Question.content.in_(contents)).all()}
    created, skipped, ids = 0, 0, []
    linked = None            # 本轮未建新题时保持 None：没挂新题也没得可报，区别于 0（挂了但没匹配上）
    for it in items:
        if it['content'] in exist:
            skipped += 1
            continue
        knowledge = _normalize_knowledge(it.get('knowledge') or kp_fallback or '')
        q = Question(content=it['content'],
                     options=_normalize_options(it['options']),
                     answer=it['answer'],
                     analysis=it['analysis'],
                     knowledge=knowledge,
                     major_id=major_id, course_id=course_id, chapter_id=chapter_id,
                     type=it['type'], difficulty=it['difficulty'],
                     source='ai', creator_id=user.id, is_public=False)
        db.session.add(q)
        db.session.flush()
        ids.append(q.id)
        created += 1
    if created:
        db.session.commit()
        # 挂接口径与手动建题/AI 出题完全同源：只认同专业 active 知识点、单题上限 5、
        # 匹配不到绝不自动建 KP；题目已独立 commit，挂接属附带收益，失败不误报入库失败。
        linked = 0
        try:
            for qid in ids:
                q = db.session.get(Question, qid)
                if q is not None and q.knowledge:
                    linked += len(eng.link_question_kps_by_names(
                        db.session, q, q.knowledge, major_id=major_id))
            db.session.commit()
        except Exception:
            db.session.rollback()
            linked = None
            logger.exception('[learning] 题集同步挂知识点失败（题目已正常入库）material=%s', mid)
        try:
            from utils.redis_cache import invalidate_question_cache
            invalidate_question_cache(major_id=major_id, course_id=course_id)
        except Exception:
            logger.exception('[learning] 题集同步题库缓存失效失败 material=%s', mid)
    return jsonify({'message': '已同步 %s 题入题库，跳过重复 %s 题' % (created, skipped),
                    'created': created, 'skipped': skipped, 'major_id': major_id,
                    'question_ids': ids, 'kp_linked': linked})