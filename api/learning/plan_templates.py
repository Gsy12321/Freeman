"""自我学习模块 拆分产物（v8.0 Phase A）：子域 plan_templates。

整段搬移自 api/learning_routes.py L2696-L4030（23 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 学习规划仓（v7.21）：专业课程库 + 模板库 + 一键生成个人路径 ─────────
# v7.32 升级为「学习架构」：按学段分类 + 学科目录，框架模板只给阶段/模块骨架

_TPL_ITEM_TYPES = ('course', 'chapter', 'knowledge_point', 'link', 'text', 'file', 'module')

def _tpl_item_title(it):
    """模板条目展示标题：显式 title 优先，否则按挂载对象取主数据名"""
    if it.title:
        return it.title
    if it.course:
        return it.course.name
    if it.chapter:
        return it.chapter.name
    if it.knowledge_point:
        return it.knowledge_point.name
    if it.url:
        return it.url
    if it.file_name:
        return '附件资料'
    return '未命名条目'

def _tpl_item_to_dict(it):
    return {
        'id': it.id,
        'template_id': it.template_id,
        'item_type': it.item_type,
        'title': _tpl_item_title(it),
        'raw_title': it.title,
        'course_id': it.course_id,
        'chapter_id': it.chapter_id,
        'knowledge_point_id': it.knowledge_point_id,
        'course_name': it.course.name if it.course else None,
        'chapter_name': it.chapter.name if it.chapter else None,
        'knowledge_point_name': it.knowledge_point.name if it.knowledge_point else None,
        'url': it.url,
        'content': it.content,
        'file_name': it.file_name,
        'file_size': it.file_size,
        'file_url': f'/uploads/{it.file_name}' if it.file_name else None,
        'required': bool(it.required),
        'estimated_minutes': it.estimated_minutes,
        'order_num': it.order_num,
    }

def _tpl_to_dict(t, current_user=None, with_items=False, items=None):
    # items 可由列表接口批量预取后传入，避免每行都触发一次关联查询（N+1）
    # current_user 传用户对象而非裸 id：内置框架的可编辑性要看角色（v7.45），
    # 判定只在这两处（后端算 can_edit / can_restore）出现，前端不再重复一套角色规则。
    items = list(items) if items is not None else t.items
    uid = current_user.id if current_user is not None else None
    d = {
        'id': t.id,
        'title': t.title,
        'description': t.description,
        'major_id': t.major_id,
        'major_name': t.major.name if t.major else None,
        'subject_id': t.subject_id,
        'subject_name': t.subject.name if t.subject else None,
        'category': t.category or PlanCategoryEnum.UNIVERSITY,
        'category_label': PlanCategoryEnum.label(t.category),
        'is_framework': bool(t.is_framework),
        'is_builtin': bool(t.is_builtin),
        'seed_key': t.seed_key,
        'template_type': t.template_type,
        'visibility': t.visibility,
        'difficulty': t.difficulty,
        'target_hours': t.target_hours,
        'use_count': t.use_count or 0,
        'owner_id': t.owner_id,
        'owner_name': t.owner.username if t.owner else None,
        'is_mine': bool(uid and t.owner_id == uid),
        'can_edit': _tpl_can_edit(t, current_user),
        'can_restore': bool(t.seed_key) and bool(current_user is not None and current_user.is_teacher()),
        'items_count': len(items),
        'total_minutes': sum(i.estimated_minutes or 0 for i in items),
        'created_at': iso_local(t.created_at),
        'updated_at': iso_local(t.updated_at) if t.updated_at else None,
    }
    if t.is_framework:
        # 卡片直接展示「这套架构长什么样」：只给前 6 个阶段标题与时长，
        # 详情页再拉全量条目；避免用户只看到「4 个阶段」却不知道是哪四段。
        d['stages'] = [{
            'title': _tpl_item_title(i),
            'minutes': i.estimated_minutes or 0,
            'required': bool(i.required),
        } for i in items[:6]]
        d['stages_more'] = max(0, len(items) - 6)
    else:
        d['stages'] = []
        d['stages_more'] = 0
    if with_items:
        d['items'] = [_tpl_item_to_dict(i) for i in items]
    return d

def _normalize_category(raw):
    cat = (str(raw or '')).strip()
    return cat if cat in PlanCategoryEnum.ALL else PlanCategoryEnum.UNIVERSITY

def _resolve_plan_subject(data, category, owner_id):
    """模板归属学科：优先 subject_id；也接受 subject_name（不存在则代建，便于自行添加专业）"""
    sid = data.get('subject_id') or None
    if sid:
        subj = db.session.get(PlanSubject, sid)
        if not subj or subj.category != category:
            raise ValueError('学科不存在，或与所选分类不一致')
        return subj
    name = (str(data.get('subject_name') or '')).strip()[:50]
    if not name:
        return None
    subj = PlanSubject.query.filter_by(category=category, name=name).first()
    if not subj:
        subj = PlanSubject(name=name, category=category, owner_id=owner_id)
        db.session.add(subj)
        db.session.flush()
    return subj

def _normalize_tpl_item(data, order_num):
    """校验并规整一条模板条目；非法抛 ValueError（消息可直接回前端）"""
    item_type = data.get('item_type') or 'course'
    if item_type not in _TPL_ITEM_TYPES:
        raise ValueError('无效的条目类型')
    title = (str(data.get('title') or '').strip())[:200] or None
    url = (str(data.get('url') or '').strip())[:500] or None
    content = (str(data.get('content') or '').strip()) or None
    file_name = (str(data.get('file_name') or '').strip())[:255] or None
    course_id = data.get('course_id') or None
    chapter_id = data.get('chapter_id') or None
    kp_id = data.get('knowledge_point_id') or None

    if item_type == 'course':
        if not course_id or not db.session.get(Course, course_id):
            raise ValueError('课程条目指向的课程不存在')
    elif item_type == 'chapter':
        if not chapter_id or not db.session.get(Chapter, chapter_id):
            raise ValueError('章节条目指向的章节不存在')
    elif item_type == 'knowledge_point':
        if not kp_id or not db.session.get(KnowledgePoint, kp_id):
            raise ValueError('知识点条目指向的知识点不存在')
    elif item_type == 'link':
        if not url:
            raise ValueError('外链条目需要填写链接地址')
    elif item_type == 'text':
        if not content:
            raise ValueError('富文本条目需要填写内容')
    elif item_type == 'file':
        if not file_name:
            raise ValueError('附件条目需要先上传文件')
    elif item_type == 'module':
        # 学习架构条目：只写阶段/模块骨架，content 存「阶段目标与产出」的框架说明
        if not title:
            raise ValueError('阶段/模块需要填写名称')
        if not content:
            raise ValueError('阶段/模块需要填写框架说明（阶段目标与产出）')

    return PlanTemplateItem(
        item_type=item_type, title=title,
        course_id=course_id if item_type == 'course' else None,
        chapter_id=chapter_id if item_type == 'chapter' else None,
        knowledge_point_id=kp_id if item_type == 'knowledge_point' else None,
        url=url if item_type == 'link' else None,
        content=content if item_type in ('text', 'module') else None,
        file_name=file_name if item_type == 'file' else None,
        file_size=int(data.get('file_size') or 0) or None,
        required=bool(data.get('required', True)),
        estimated_minutes=int(data.get('estimated_minutes') or 60),
        order_num=order_num,
    )

def _replace_tpl_items(tpl, raw_items, framework=False):
    """整列重写模板条目（删旧建新）：条目顺序即学习顺序

    framework=True 时只允许 module 条目——学习架构模板不挂讲义/知识点。
    """
    if not isinstance(raw_items, list):
        raise ValueError('条目列表格式错误')
    # 先删后建：order_num 的唯一约束不允许新旧混存。
    # 逐条 ORM 删除而非 bulk delete——SQLite 离线镜像靠会话事件捕获删除，
    # bulk delete 不触发事件会让镜像残留旧行，撞上 (template_id, order_num) 唯一约束。
    for old in PlanTemplateItem.query.filter_by(template_id=tpl.id).all():
        db.session.delete(old)
    db.session.flush()
    for idx, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            raise ValueError('条目格式错误')
        if framework and (raw.get('item_type') or 'course') != 'module':
            raise ValueError('学习架构模板只能包含阶段/模块条目')
        item = _normalize_tpl_item(raw, idx)
        item.template_id = tpl.id
        db.session.add(item)

def _tpl_can_edit(t, user):
    """这套模板当前用户能不能改（唯一判定处，接口闸门 _get_own_template 与此同口径）。

    内置框架对教师开放编辑（保存即本地化），对学生只读；非内置行仍归创建者。
    """
    if user is None:
        return False
    if t.is_builtin:
        return bool(user.is_teacher())
    return t.owner_id == user.id

def _localize_builtin(tpl, user):
    """教师改动内置框架 → 本地化：脱离内置身份、归属该教师，seed_key 保留作恢复锚点。

    本地化后 `ensure_plan_frameworks` 按 seed_key 判重会认这套已存在、不再覆盖教师的改动，
    而没被改过的仍能在版本升级时补种；想回到出厂内容走「恢复内置」接口。
    """
    tpl.is_builtin = False
    tpl.owner_id = user.id
    # 瞬时属性：让本次保存的回复能说清「这套原本是内置的」，避免教师误以为自己改坏了系统模板
    tpl._just_localized = True

def _get_own_template(user, tid, deny_builtin=False):
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return None, (jsonify({'message': '模板不存在'}), 404)
    if tpl.is_builtin:
        # v7.45 起内置框架不再冻结（旧口径是一律 403，教师想改只能等改代码，形成死路）：
        # 教师可直接编辑，命中即本地化；学生仍只读，其入口是「复制成我的」。
        # 删除保持拦截——出厂种子会在下次启动按 seed_key 补回，静默补回比报错更难解释。
        if not user.is_teacher():
            return None, (jsonify({'message': '系统内置框架仅教师可维护，学生请使用「复制成我的」'}), 403)
        if deny_builtin:
            return None, (jsonify({'message': '内置框架删除后会在下次启动按出厂内容补回；'
                                              '需要定制请直接编辑（编辑后即为你的本地版本），'
                                              '或用「恢复内置」回到出厂内容'}), 403)
        _localize_builtin(tpl, user)
        return tpl, None
    if tpl.owner_id != user.id:
        return None, (jsonify({'message': '只有模板创建者可以修改'}), 403)
    return tpl, None

@api_learning_bp.route('/learning/plan-templates/categories', methods=['GET'])
def api_plan_categories():
    """学习架构分类总览：五类学段 + 各分类下可见模板数"""
    user, err = _require_login()
    if err:
        return err

    framework = (request.args.get('framework') or '').strip().lower()
    q = db.session.query(PlanTemplate.category, func.count(PlanTemplate.id)) \
        .filter(or_(PlanTemplate.visibility == 'public',
                    PlanTemplate.owner_id == user.id))
    # 学习架构页只列框架模板：计数口径必须与列表的 framework=1 一致，
    # 否则分类标签显示 3 篇、点进去却是 0 篇。
    if framework in ('1', 'true'):
        q = q.filter(PlanTemplate.is_framework.is_(True))
    rows = q.group_by(PlanTemplate.category).all()
    counts = dict(rows)
    return jsonify([{
        'key': key,
        'label': PlanCategoryEnum.label(key),
        'count': counts.get(key, 0),
    } for key in PlanCategoryEnum.ALL])

def _major_index():
    """专业目录一次取齐：name → [id]（用于判同名是否唯一）、id → name、id → 课程数。

    规划仓的映射回显与同名建议都读它，避免逐行查专业再数课程（N+1）。"""
    by_name, names = {}, {}
    for mid, mname in Major.query.with_entities(Major.id, Major.name).all():
        by_name.setdefault(mname, []).append(mid)
        names[mid] = mname
    courses = dict(db.session.query(Course.major_id, func.count(Course.id))
                   .group_by(Course.major_id).all())
    return by_name, names, courses

def _resolve_major(raw):
    """把传进来的 major_id 归一成 (Major 或 None, 错误文案)；留空表示不映射/解绑。"""
    if raw is None or raw == '' or raw == 0 or raw == '0':
        return None, None
    try:
        mid = int(raw)
    except (TypeError, ValueError):
        return None, '专业须为整数或留空'
    major = db.session.get(Major, mid)
    if not major:
        return None, '所选专业不存在'
    return major, None

@api_learning_bp.route('/learning/plan-templates/subjects', methods=['GET'])
def api_plan_subjects():
    """学科/专业目录：内置 + 我的自建，按分类筛选并带模板数

    v7.47 起附带与教学侧专业的映射（major_id/major_name/major_courses）与同名建议，
    让规划仓看得见他模块共用的那套专业/课程。"""
    user, err = _require_login()
    if err:
        return err

    category = _normalize_category(request.args.get('category'))
    rows = PlanSubject.query.filter(
        PlanSubject.category == category,
        or_(PlanSubject.owner_id.is_(None), PlanSubject.owner_id == user.id),
    ).order_by(PlanSubject.is_builtin.desc(), PlanSubject.id).all()

    framework = (request.args.get('framework') or '').strip().lower()
    cnt_q = db.session.query(PlanTemplate.subject_id, func.count(PlanTemplate.id)) \
        .filter(PlanTemplate.subject_id.isnot(None),
                or_(PlanTemplate.visibility == 'public',
                    PlanTemplate.owner_id == user.id))
    if framework in ('1', 'true'):
        cnt_q = cnt_q.filter(PlanTemplate.is_framework.is_(True))
    counts = dict(cnt_q.group_by(PlanTemplate.subject_id).all())

    by_name, major_names, major_courses = _major_index()
    out = []
    for s in rows:
        # 同名只对应一个专业才给建议：major.name 仅在 department_id 内唯一，
        # 多个同名不猜归属，交人工绑定。
        cand = by_name.get(s.name) or []
        suggested = cand[0] if len(cand) == 1 else None
        mapped = bool(s.major_id)
        out.append({
            'id': s.id,
            'name': s.name,
            'category': s.category,
            'is_builtin': bool(s.is_builtin),
            'is_mine': bool(s.owner_id and s.owner_id == user.id),
            'templates_count': counts.get(s.id, 0),
            'major_id': s.major_id,
            'major_name': major_names.get(s.major_id) if mapped else None,
            'major_courses': major_courses.get(s.major_id, 0) if mapped else 0,
            'suggested_major_id': None if mapped else suggested,
            'suggested_major_name': major_names.get(suggested) if (suggested and not mapped) else None,
        })
    return jsonify(out)

@api_learning_bp.route('/learning/plan-templates/subjects', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_subject_create():
    """自行添加学科/专业：同一分类下名称唯一，归创建者所有

    可带 major_id 手工指向教学侧专业；不指定时按同名自动关联（仅唯一同名），
    让自我学习/考试侧已有的专业立即在规划仓里接上。"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = (str(data.get('name') or '')).strip()
    if not name:
        return jsonify({'message': '学科名称不能为空'}), 400
    if len(name) > 50:
        return jsonify({'message': '学科名称长度不能超过 50 字符'}), 400
    category = _normalize_category(data.get('category'))
    if PlanSubject.query.filter_by(category=category, name=name).first():
        return jsonify({'message': '该分类下已有同名学科'}), 400

    major, merr = _resolve_major(data.get('major_id'))
    if merr:
        return jsonify({'message': merr}), 400
    if not major and data.get('major_id') in (None, '', 0, '0'):
        cand = Major.query.filter_by(name=name).all()
        if len(cand) == 1:
            # 多个同名专业不猜归属，保持无映射由用户自己在列表里绑
            major = cand[0]

    subj = PlanSubject(name=name, category=category, owner_id=user.id,
                       major_id=major.id if major else None)
    db.session.add(subj)
    db.session.commit()
    return jsonify({
        'id': subj.id, 'name': subj.name, 'category': subj.category,
        'is_builtin': False, 'is_mine': True, 'templates_count': 0,
        'major_id': subj.major_id,
        'major_name': major.name if major else None,
        'major_courses': Course.query.filter_by(major_id=subj.major_id).count() if subj.major_id else 0,
        'suggested_major_id': None, 'suggested_major_name': None,
        'message': '学科已添加' + (f'，已关联专业「{major.name}」' if major else ''),
    }), 201

@api_learning_bp.route('/learning/plan-templates/subjects/<int:sid>/major', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_subject_bind_major(sid):
    """绑定/解绑教学侧专业（v7.47 主数据映射）

    权限跟“谁能动这个学科”一致：自建学科仅本人，内置学科仅教师。"""
    user, err = _require_login()
    if err:
        return err

    subj = db.session.get(PlanSubject, sid)
    if not subj:
        return jsonify({'message': '学科不存在'}), 404
    if subj.owner_id is None:
        if not user.is_teacher():
            return jsonify({'message': '内置学科的专业映射只能由教师调整'}), 403
    elif subj.owner_id != user.id:
        return jsonify({'message': '只能调整自己添加的学科'}), 403

    data = request.get_json(silent=True) or {}
    major, merr = _resolve_major(data.get('major_id'))
    if merr:
        return jsonify({'message': merr}), 400

    subj.major_id = major.id if major else None
    db.session.commit()
    return jsonify({
        'id': subj.id, 'major_id': subj.major_id,
        'major_name': major.name if major else None,
        'major_courses': Course.query.filter_by(major_id=subj.major_id).count() if subj.major_id else 0,
        'message': (f'已关联专业「{major.name}」' if major else '已解除专业关联'),
    })

@api_learning_bp.route('/learning/plan-templates/subjects/<int:sid>', methods=['DELETE'])
def api_plan_subject_delete(sid):
    """删除自建学科：内置不可删；仍挂模板时拒绝，避免目录悬挂"""
    user, err = _require_login()
    if err:
        return err

    subj = db.session.get(PlanSubject, sid)
    if not subj:
        return jsonify({'message': '学科不存在'}), 404
    if subj.is_builtin or subj.owner_id != user.id:
        return jsonify({'message': '只能删除自己添加的学科'}), 403
    used = PlanTemplate.query.filter_by(subject_id=subj.id).count()
    if used:
        return jsonify({'message': f'该学科下还有 {used} 个模板，先移走或删除模板'}), 400

    db.session.delete(subj)
    db.session.commit()
    return jsonify({'message': '学科已删除'})

@api_learning_bp.route('/learning/plan-templates/catalog', methods=['GET'])
def api_plan_catalog():
    """专业课程库：全量专业 → 课程（含章节/知识点规模），供规划仓左侧选材"""
    user, err = _require_login()
    if err:
        return err

    kw = (request.args.get('q') or '').strip()
    courses = Course.query.order_by(Course.name).all()
    if kw:
        like = f'%{kw}%'
        courses = [c for c in courses if kw in (c.name or '')]

    chapter_rows = db.session.query(Chapter.course_id, func.count(Chapter.id)) \
        .group_by(Chapter.course_id).all()
    chapter_count = dict(chapter_rows)
    kp_rows = db.session.query(Chapter.course_id, func.count(KnowledgePoint.id)) \
        .join(KnowledgePoint, KnowledgePoint.chapter_id == Chapter.id) \
        .filter(KnowledgePoint.status == 'active') \
        .group_by(Chapter.course_id).all()
    kp_count = dict(kp_rows)

    by_major = defaultdict(list)
    for c in courses:
        by_major[c.major_id].append({
            'id': c.id, 'name': c.name, 'description': c.description,
            'credit': c.credit, 'semester': c.semester,
            'chapters_count': chapter_count.get(c.id, 0),
            'knowledge_points_count': kp_count.get(c.id, 0),
        })

    majors = Major.query.order_by(Major.name).all()
    out = []
    for m in majors:
        cl = by_major.get(m.id, [])
        if not cl:
            continue
        out.append({
            'id': m.id, 'name': m.name, 'description': m.description,
            'department_name': m.department.name if m.department else None,
            'courses': cl, 'courses_count': len(cl),
        })

    return jsonify({
        'majors': out,
        'totals': {
            'majors': len(out),
            'courses': len(courses),
            'chapters': sum(chapter_count.values()),
            'knowledge_points': sum(kp_count.values()),
        },
    })

@api_learning_bp.route('/learning/plan-templates', methods=['GET'])
def api_plan_template_list():
    """模板列表：scope=market 公开模板 / mine 我的模板 / all 两者合并"""
    user, err = _require_login()
    if err:
        return err

    scope = (request.args.get('scope') or 'market').strip()
    major_id = request.args.get('major_id', type=int)
    subject_id = request.args.get('subject_id', type=int)
    category = (request.args.get('category') or '').strip()
    framework = (request.args.get('framework') or '').strip().lower()
    tpl_type = request.args.get('type')
    kw = (request.args.get('q') or '').strip()
    page = max(int(request.args.get('page', 1) or 1), 1)
    per_page = min(max(int(request.args.get('per_page', 24) or 24), 1), 100)

    q = PlanTemplate.query
    if scope == 'mine':
        q = q.filter(PlanTemplate.owner_id == user.id)
    elif scope == 'all':
        q = q.filter(or_(PlanTemplate.visibility == 'public',
                         PlanTemplate.owner_id == user.id))
    else:
        q = q.filter(PlanTemplate.visibility == 'public')
    if major_id:
        q = q.filter(PlanTemplate.major_id == major_id)
    if subject_id:
        q = q.filter(PlanTemplate.subject_id == subject_id)
    if category in PlanCategoryEnum.ALL:
        q = q.filter(PlanTemplate.category == category)
    if framework in ('1', 'true'):
        q = q.filter(PlanTemplate.is_framework.is_(True))
    elif framework in ('0', 'false'):
        q = q.filter(PlanTemplate.is_framework.is_(False))
    if tpl_type in ('structured', 'unstructured'):
        q = q.filter(PlanTemplate.template_type == tpl_type)
    if kw:
        q = q.filter(or_(PlanTemplate.title.ilike(f'%{kw}%'),
                         PlanTemplate.description.ilike(f'%{kw}%')))

    total = q.count()
    rows = q.order_by(PlanTemplate.is_builtin.desc(),
                      PlanTemplate.use_count.desc(),
                      PlanTemplate.created_at.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()
    # 一次性把本页条目的条目行取回：既给学习架构卡片取阶段预览，
    # 也顺带消掉 _tpl_to_dict 里 len(t.items) 的 N+1 查询。
    item_map = defaultdict(list)
    ids = [t.id for t in rows]
    if ids:
        for it in PlanTemplateItem.query.filter(PlanTemplateItem.template_id.in_(ids)) \
                .order_by(PlanTemplateItem.template_id, PlanTemplateItem.order_num).all():
            item_map[it.template_id].append(it)
    return jsonify({
        'total': total, 'page': page, 'per_page': per_page,
        'items': [_tpl_to_dict(t, user, items=item_map.get(t.id, [])) for t in rows],
    })

@api_learning_bp.route('/learning/plan-templates/upload', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_upload():
    """模板附件上传：复用统一白名单与 50MB 上限，返回 stored_name 供条目引用"""
    user, err = _require_login()
    if err:
        return err
    file = request.files.get('file')
    try:
        stored, size = save_upload(file, 'plan_tpl', _UPLOAD_DIR)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    return jsonify({
        'message': '已上传',
        'file_name': stored,
        'original_name': file.filename[:200],
        'file_size': size,
        'file_url': f'/uploads/{stored}',
    }), 201

@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['GET'])
def api_plan_template_detail(tid):
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404
    return jsonify(_tpl_to_dict(tpl, user, with_items=True))

@api_learning_bp.route('/learning/plan-templates/<int:tid>/fork', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_fork(tid):
    """复制为我的模板：他人公开架构不改原件，一键拷贝成私有副本再调整。

    副本不带 seed_key（不是出厂行），因此不会被内置补种/恢复逻辑牵连。
    """
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip() or f'{tpl.title}（副本）'
    copy = PlanTemplate(
        title=title[:100],
        description=tpl.description,
        major_id=tpl.major_id,
        subject_id=tpl.subject_id,
        category=tpl.category,
        is_framework=bool(tpl.is_framework),
        is_builtin=False,
        template_type=tpl.template_type,
        visibility='private',
        difficulty=tpl.difficulty,
        target_hours=tpl.target_hours,
        owner_id=user.id,
    )
    db.session.add(copy)
    db.session.flush()
    for it in tpl.items:
        db.session.add(PlanTemplateItem(
            template_id=copy.id, item_type=it.item_type, title=it.title,
            course_id=it.course_id, chapter_id=it.chapter_id,
            knowledge_point_id=it.knowledge_point_id,
            url=it.url, content=it.content,
            file_name=it.file_name, file_size=it.file_size,
            required=it.required, estimated_minutes=it.estimated_minutes,
            order_num=it.order_num,
        ))
    db.session.commit()
    return jsonify({
        'message': f'已复制为「{copy.title}」，可继续调整阶段',
        'template_id': copy.id,
        'template': _tpl_to_dict(copy, user, with_items=True),
    }), 201

@api_learning_bp.route('/learning/plan-templates', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '模板标题不能为空'}), 400
    major_id = data.get('major_id') or None
    if major_id and not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404
    tpl_type = data.get('template_type') if data.get('template_type') in ('structured', 'unstructured') else 'structured'
    visibility = data.get('visibility') if data.get('visibility') in ('public', 'private') else 'private'
    category = _normalize_category(data.get('category'))
    is_framework = bool(data.get('is_framework'))
    try:
        subject = _resolve_plan_subject(data, category, user.id)
    except ValueError as e:
        db.session.rollback()
        return jsonify({'message': str(e)}), 400

    tpl = PlanTemplate(
        title=title[:100],
        description=(data.get('description') or '').strip() or None,
        major_id=major_id,
        subject_id=subject.id if subject else None,
        category=category,
        is_framework=is_framework,
        template_type=tpl_type,
        visibility=visibility,
        difficulty=data.get('difficulty') or 'medium',
        target_hours=int(data.get('target_hours') or 0) or None,
        owner_id=user.id,
    )
    db.session.add(tpl)
    db.session.flush()
    if 'items' in data:
        try:
            _replace_tpl_items(tpl, data.get('items') or [], framework=is_framework)
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
    db.session.commit()
    return jsonify({'id': tpl.id, 'message': '模板已创建'}), 201

@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_update(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = (data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '模板标题不能为空'}), 400
        tpl.title = title[:100]
    if 'description' in data:
        tpl.description = (data.get('description') or '').strip() or None
    if 'category' in data:
        tpl.category = _normalize_category(data.get('category'))
    if 'subject_id' in data or 'subject_name' in data:
        try:
            subject = _resolve_plan_subject(data, tpl.category, user.id)
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
        tpl.subject_id = subject.id if subject else None
    if 'is_framework' in data:
        tpl.is_framework = bool(data.get('is_framework'))
    if 'major_id' in data:
        major_id = data.get('major_id') or None
        if major_id and not db.session.get(Major, major_id):
            return jsonify({'message': '专业不存在'}), 404
        tpl.major_id = major_id
    if data.get('template_type') in ('structured', 'unstructured'):
        tpl.template_type = data['template_type']
    if data.get('visibility') in ('public', 'private'):
        tpl.visibility = data['visibility']
    if 'difficulty' in data:
        tpl.difficulty = data.get('difficulty') or 'medium'
    if 'target_hours' in data:
        tpl.target_hours = int(data.get('target_hours') or 0) or None
    if 'items' in data:
        try:
            _replace_tpl_items(tpl, data.get('items') or [], framework=bool(tpl.is_framework))
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
    elif tpl.is_framework:
        # 只改形态、不重写条目时也要保证存量条目全是阶段/模块
        bad = PlanTemplateItem.query.filter(
            PlanTemplateItem.template_id == tpl.id,
            PlanTemplateItem.item_type != 'module').count()
        if bad:
            db.session.rollback()
            return jsonify({'message': '学习架构模板只能包含阶段/模块条目'}), 400
    db.session.commit()
    localized = getattr(tpl, '_just_localized', False)
    msg = ('已保存（内置框架已转为你的本地版本，后续启动不再覆盖，可用「恢复内置」回到出厂内容）'
           if localized else '已保存')
    return jsonify({'message': msg, 'template': _tpl_to_dict(tpl, user, with_items=True)})

@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['DELETE'])
def api_plan_template_delete(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid, deny_builtin=True)
    if err:
        return err

    seed_key = tpl.seed_key          # 先取：行删掉后属性不可靠
    db.session.delete(tpl)
    if seed_key:
        # 删的是出厂框架（已本地化那份）：同步登记退役，否则下次启动按 seed_key
        # 查不到这一行会静默重灌一套内置，等于删了个寂寞
        from database.init_data import retire_framework_seed
        retire_framework_seed(seed_key)
    db.session.commit()
    if seed_key:
        from utils.sys_config import invalidate
        invalidate()                 # 退役名单变了，不让启动补种拿旧缓存重灌
    # 已生成的个人路径是独立副本，不随模板删除
    msg = '模板已删除，已生成的个人路径不受影响'
    if seed_key:
        msg += ('；这套出厂框架已登记退役，重启不会再自动补回'
                '（清空运营参数 plan.retired_seed_keys 可恢复）')
    return jsonify({'message': msg})

@api_learning_bp.route('/learning/plan-templates/<int:tid>/restore-builtin', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_restore_builtin(tid):
    """教师把已本地化的内置框架恢复成出厂内容：删本地行、按 seed_key 重灌。

    删除必须逐条 ORM（离线镜像靠会话事件捕获，bulk delete 会让镜像残留旧行撞唯一约束）；
    重灌后 seed_key 不变，启动补种判重时认得这套已存在，不会二次插入。
    """
    user, err = _require_login()
    if err:
        return err
    if not user.is_teacher():
        return jsonify({'message': '仅教师可恢复内置框架'}), 403
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if not tpl.seed_key:
        return jsonify({'message': '该模板不是出厂内置框架，没有可恢复的出厂内容'}), 400
    if tpl.is_builtin:
        return jsonify({'message': '当前已是出厂内容',
                        'template': _tpl_to_dict(tpl, user, with_items=True)})

    from database.init_data import find_framework_seed, create_framework
    seed = find_framework_seed(tpl.seed_key)
    if seed is None:
        return jsonify({'message': '出厂内容已随版本调整，这套框架不再提供'}), 404
    for it in PlanTemplateItem.query.filter_by(template_id=tpl.id).all():
        db.session.delete(it)
    key = tpl.seed_key
    db.session.delete(tpl)
    db.session.flush()
    fresh = create_framework(seed)
    # 恢复出厂顺手撤掉退役登记，否则这一行以后被删也不会再补种
    from database.init_data import unretire_framework_seed
    unretire_framework_seed(key)
    db.session.commit()
    from utils.sys_config import invalidate
    invalidate()
    return jsonify({'message': '已恢复为出厂内容',
                    'template': _tpl_to_dict(fresh, user, with_items=True)})

@api_learning_bp.route('/learning/plan-templates/<int:tid>/items', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_item_add(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    if tpl.is_framework and (data.get('item_type') or 'course') != 'module':
        return jsonify({'message': '学习架构模板只能添加阶段/模块条目'}), 400
    max_order = db.session.query(func.max(PlanTemplateItem.order_num)) \
        .filter_by(template_id=tid).scalar() or 0
    try:
        item = _normalize_tpl_item(data, max_order + 1)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    item.template_id = tpl.id
    db.session.add(item)
    db.session.commit()
    return jsonify({'id': item.id, 'item': _tpl_item_to_dict(item), 'message': '条目已添加'}), 201

@api_learning_bp.route('/learning/plan-templates/<int:tid>/items/<int:item_id>', methods=['PUT'])
def api_plan_template_item_update(tid, item_id):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err
    item = db.session.get(PlanTemplateItem, item_id)
    if not item or item.template_id != tpl.id:
        return jsonify({'message': '条目不存在'}), 404

    data = request.get_json(silent=True) or {}
    try:
        fresh = _normalize_tpl_item({**{
            'item_type': item.item_type, 'title': item.title,
            'course_id': item.course_id, 'chapter_id': item.chapter_id,
            'knowledge_point_id': item.knowledge_point_id, 'url': item.url,
            'content': item.content, 'file_name': item.file_name,
            'file_size': item.file_size, 'required': item.required,
            'estimated_minutes': item.estimated_minutes,
        }, **data}, item.order_num)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    if tpl.is_framework and fresh.item_type != 'module':
        return jsonify({'message': '学习架构模板只能包含阶段/模块条目'}), 400
    for k in ('item_type', 'title', 'course_id', 'chapter_id', 'knowledge_point_id',
              'url', 'content', 'file_name', 'file_size', 'required',
              'estimated_minutes', 'order_num'):
        setattr(item, k, getattr(fresh, k))
    db.session.commit()
    return jsonify({'message': '已更新', 'item': _tpl_item_to_dict(item)})

@api_learning_bp.route('/learning/plan-templates/<int:tid>/items/<int:item_id>', methods=['DELETE'])
def api_plan_template_item_delete(tid, item_id):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err
    item = db.session.get(PlanTemplateItem, item_id)
    if not item or item.template_id != tpl.id:
        return jsonify({'message': '条目不存在'}), 404

    db.session.delete(item)
    db.session.flush()
    # 删除后重排，保持顺序号连续（唯一约束下不能留空洞）
    remain = PlanTemplateItem.query.filter_by(template_id=tid) \
        .order_by(PlanTemplateItem.order_num).all()
    for i, it in enumerate(remain, start=1):
        if it.order_num != i:
            it.order_num = -i
    db.session.flush()
    for i, it in enumerate(remain, start=1):
        it.order_num = i
    db.session.commit()
    return jsonify({'message': '条目已删除'})

def _framework_schedule(items, start, weekly_hours):
    """按「每周投入小时数」把阶段骨架排成周区间。

    只做确定性的比例排期，不猜用户每天学多久：总周数 = ceil(总分钟 / 每周分钟)，
    每阶段的结束周按累计分钟向上取整，阶段至少占 1 周。前端生成向导用同一算法
    做实时预览，所以这里的边界（含开始/结束日期）必须保持一致。
    """
    total_minutes = sum((i.estimated_minutes or 0) for i in items)
    per_week = max(1, int(weekly_hours)) * 60
    stages = []
    cum = 0
    prev_end_week = 0
    for it in items:
        cum += it.estimated_minutes or 0
        end_week = max(prev_end_week + 1, int(math.ceil(cum / per_week)) if cum else prev_end_week + 1)
        stages.append({
            'title': _tpl_item_title(it),
            'hours': round((it.estimated_minutes or 0) / 60, 1),
            'start_week': prev_end_week + 1,
            'end_week': end_week,
            'start_date': (start + timedelta(weeks=prev_end_week)).isoformat(),
            'end_date': (start + timedelta(weeks=end_week) - timedelta(days=1)).isoformat(),
        })
        prev_end_week = end_week
    weeks = prev_end_week or 1
    return {
        'start_date': start.isoformat(),
        'end_date': (start + timedelta(weeks=weeks) - timedelta(days=1)).isoformat(),
        'weeks': weeks,
        'weekly_hours': int(weekly_hours),
        'total_hours': round(total_minutes / 60, 1),
        'stages': stages,
    }

@api_learning_bp.route('/learning/plan-templates/ai-draft', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_draft():
    """AI 生成学习架构草稿：只回阶段骨架，前端放进编辑器预览后再保存。

    刻意不直接落库：AI 给的是起手式，用户必须能改名/调时长/删阶段再决定是否保存，
    否则一次不满意的调用会凭空多出一套模板，还要手工删。
    """
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:60]
    if not subject:
        return jsonify({'message': '请填写学科或学习主题'}), 400
    category = _normalize_category(data.get('category'))
    level = str(data.get('level') or '').strip()[:40]
    goal = str(data.get('goal') or '').strip()[:500]
    extra = str(data.get('extra') or '').strip()[:300]
    try:
        weeks = 8 if data.get('weeks') in (None, '') else int(data.get('weeks'))
        weekly_hours = 10 if data.get('weekly_hours') in (None, '') else int(data.get('weekly_hours'))
    except (TypeError, ValueError):
        return jsonify({'message': '周期与每周投入必须是整数'}), 400
    if not (1 <= weeks <= 104) or not (1 <= weekly_hours <= 60):
        return jsonify({'message': '周期需在 1-104 周、每周投入需在 1-60 小时之间'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service import ai_draft_framework
        draft, source = ai_draft_framework(
            db.session, subject=subject,
            category_label=PlanCategoryEnum.label(category),
            level=level, weeks=weeks, weekly_hours=weekly_hours,
            goal=goal, extra=extra,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成学习架构失败')
        log_ai_usage(user.id, 'plan_draft', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_draft', 'success', (time.perf_counter() - t0) * 1000)
    else:
        # 降级不扣额度：用户拿到的是内置骨架，不应为没发生的 AI 调用买单
        log_ai_usage(user.id, 'plan_draft', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'draft': draft, 'source': source,
        'message': 'AI 已生成阶段骨架，已放入编辑器，请按需调整后保存'
        if source == 'ai' else 'AI 暂不可用，已用内置骨架生成，可自行调整后保存',
    })

@api_learning_bp.route('/learning/plan-templates/ai-items', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_items():
    """新建/编辑模板时 AI 生成条目：架构给阶段骨架，素材模板给学习条目。

    只返回条目，不落库也不改当前模板；前端决定追加还是覆盖，用户保存才生效。
    """
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()[:100]
    subject = str(data.get('subject') or title).strip()[:80]
    if not subject:
        return jsonify({'message': '请先填写模板标题或学习主题'}), 400
    description = str(data.get('description') or '').strip()[:500]
    is_framework = bool(data.get('is_framework'))
    try:
        count = 6 if data.get('count') in (None, '') else int(data.get('count'))
        weekly_hours = 10 if data.get('weekly_hours') in (None, '') else int(data.get('weekly_hours'))
    except (TypeError, ValueError):
        return jsonify({'message': '条目数量与每周投入必须是整数'}), 400
    if not (3 <= count <= 10):
        return jsonify({'message': '生成条目数量需在 3-10 之间'}), 400
    if not (1 <= weekly_hours <= 60):
        return jsonify({'message': '每周投入需在 1-60 小时之间'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service import ai_draft_template_items
        payload, source = ai_draft_template_items(
            db.session, subject=subject, title=title, description=description,
            is_framework=is_framework, count=count, weekly_hours=weekly_hours,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成模板条目失败')
        log_ai_usage(user.id, 'plan_items', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_items', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_items', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'items': payload.get('items') or [], 'source': source,
        'message': 'AI 已生成条目，确认后保存模板'
        if source == 'ai' else 'AI 暂不可用，已用内置条目骨架，可自行调整',
    })

@api_learning_bp.route('/learning/plan-templates/ai-refine', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_refine():
    """AI 改写单个条目：只回结果，由前端预览后决定是否替换该条。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:80]
    item = data.get('item')
    instruction = str(data.get('instruction') or '').strip()[:300]
    if not isinstance(item, dict) or not (item.get('title') or item.get('content')):
        return jsonify({'message': '没有可调整的条目'}), 400
    if not instruction:
        return jsonify({'message': '请填写希望 AI 怎么调整'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service import ai_refine_item
        payload, source = ai_refine_item(
            db.session, subject=subject, item=item, instruction=instruction)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 改写模板条目失败')
        log_ai_usage(user.id, 'plan_refine', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_refine', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_refine', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'item': payload.get('item'), 'source': source})

@api_learning_bp.route('/learning/plan-templates/ai-revise', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_revise():
    """按一句话要求整体调整模板条目：返回新清单，前端预览后再覆盖编辑器。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:80]
    items = data.get('items')
    instruction = str(data.get('instruction') or '').strip()[:300]
    if not isinstance(items, list) or not items:
        return jsonify({'message': '没有可调整的条目'}), 400
    if not instruction:
        return jsonify({'message': '请填写希望 AI 怎么调整'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service import ai_revise_items
        payload, source = ai_revise_items(
            db.session, subject=subject, items=items, instruction=instruction)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 调整模板条目失败')
        log_ai_usage(user.id, 'plan_revise', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_revise', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_revise', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'items': payload.get('items') or [], 'source': source,
        'message': 'AI 已给出调整后的清单，确认后应用到编辑器'
        if source == 'ai' else 'AI 暂不可用，已按关键词做保守调整',
    })

@api_learning_bp.route('/learning/plan-templates/ai-review', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_review():
    """AI 体检学习架构：检查阶段递进、时间可行性与练习/复盘缺口。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:60]
    weekly_hours = data.get('weekly_hours')
    if weekly_hours not in (None, ''):
        try:
            weekly_hours = int(weekly_hours)
        except (TypeError, ValueError):
            return jsonify({'message': '每周投入必须是整数'}), 400
        if not (1 <= weekly_hours <= 80):
            return jsonify({'message': '每周投入需在 1-80 小时之间'}), 400
    else:
        weekly_hours = None

    stages = data.get('stages')
    tid = data.get('template_id')
    if tid:
        tpl = db.session.get(PlanTemplate, tid)
        if not tpl or (tpl.visibility != 'public' and tpl.owner_id != user.id):
            return jsonify({'message': '模板不存在'}), 404
        stages = [{
            'title': _tpl_item_title(i), 'content': i.content or '',
            'estimated_minutes': i.estimated_minutes or 60,
            'required': bool(i.required),
        } for i in tpl.items]
        if not subject:
            subject = (tpl.subject.name if tpl.subject else tpl.title)
    if not isinstance(stages, list) or not stages:
        return jsonify({'message': '没有可检查的阶段'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service import ai_review_framework
        review, source = ai_review_framework(
            db.session, subject=subject, stages=stages, weekly_hours=weekly_hours)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 学习架构体检失败')
        log_ai_usage(user.id, 'plan_review', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_review', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_review', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'review': review, 'source': source})

@api_learning_bp.route('/learning/plan-templates/<int:tid>/use', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_use(tid):
    """一键使用模板：复制条目为我的个人学习路径（独立副本，后续改动互不影响）"""
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404
    if not tpl.items:
        return jsonify({'message': '模板还没有条目，无法生成学习路径'}), 400

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id') or tpl.major_id
    if not major_id and tpl.is_framework:
        # 学习架构跨学段通用（中学/小学/社会/考证），不强绑真实专业：
        # 复用自我学习的「自由学习空间」作命名容器，考试侧按 origin 标记分组可见
        major = Major.query.filter_by(name=SELF_LEARN_MAJOR_NAME).first()
        if not major:
            major = Major(name=SELF_LEARN_MAJOR_NAME[:50],
                          description=SELF_LEARN_DESC_FRAMEWORK)
            db.session.add(major)
            db.session.flush()
        major_id = major.id
    if not major_id:
        return jsonify({'message': '该模板未指定专业，请先选择所属专业'}), 400
    if not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404

    # 学习架构的生成向导可带「开始日期 + 每周投入」：有这两项就落成带起止日期的
    # 可执行计划；没带则保持原来的纯骨架草稿，不擅自替用户排期。
    weekly_hours = data.get('weekly_hours')
    if weekly_hours not in (None, ''):
        try:
            weekly_hours = int(weekly_hours)
        except (TypeError, ValueError):
            return jsonify({'message': '每周投入小时数必须是整数'}), 400
        if not (1 <= weekly_hours <= 80):
            return jsonify({'message': '每周投入小时数需在 1-80 之间'}), 400
    else:
        weekly_hours = None
    start_date = None
    if data.get('start_date'):
        try:
            start_date = _parse_plan_date(data.get('start_date'))
        except (TypeError, ValueError):
            return jsonify({'message': '开始日期格式应为 YYYY-MM-DD'}), 400
    # v7.36 生成向导可只排必修：选修阶段仍属架构骨架，但不必强制进入个人计划；
    # 排期与节点必须用同一份 use_items，否则预览周数和实际节点会对不上。
    include_optional = data.get('include_optional')
    include_optional = True if include_optional is None else bool(include_optional)
    use_items = [it for it in tpl.items if include_optional or it.required]
    if not use_items:
        return jsonify({'message': '该架构只有选修阶段，请选择“包含选修”或先补充必修阶段'}), 400
    schedule = None
    if tpl.is_framework and weekly_hours:
        schedule = _framework_schedule(use_items, start_date or local_today(), weekly_hours)

    title = (data.get('title') or '').strip() or tpl.title
    # 同专业下标题+版本唯一：撞名时追加时间戳，不覆盖已有路径
    if LearningPath.query.filter_by(major_id=major_id, title=title[:100], version='v1').first():
        title = f'{title[:80]} {fmt_local(utcnow(), "%m-%d %H:%M")}'

    desc = tpl.description
    if tpl.is_framework:
        tag = ' · '.join(x for x in (
            PlanCategoryEnum.label(tpl.category),
            tpl.subject.name if tpl.subject else None) if x)
        desc = f'【学习架构 · {tag}】{desc or ""}'.strip()
        if schedule:
            desc = (f'{desc}\n计划：{schedule["start_date"]} 开始 · 每周 {weekly_hours} 小时'
                    f' · 约 {schedule["weeks"]} 周完成（{schedule["end_date"]}）').strip()

    path = LearningPath(
        major_id=major_id, title=title[:100],
        description=desc,
        start_date=date.fromisoformat(schedule['start_date']) if schedule else None,
        target_end_date=date.fromisoformat(schedule['end_date']) if schedule else None,
        target_hours=int(math.ceil(schedule['total_hours'])) if schedule else tpl.target_hours,
        difficulty=tpl.difficulty or 'medium',
        creator_id=user.id,
        status='draft',
    )
    db.session.add(path)
    db.session.flush()

    node_ids = []
    for idx, it in enumerate(use_items, start=1):
        node = LearningPathNode(
            path_id=path.id, node_type=it.item_type,
            knowledge_point_id=it.knowledge_point_id,
            chapter_id=it.chapter_id, course_id=it.course_id,
            title=it.title, url=it.url, content=it.content,
            file_name=it.file_name, file_size=it.file_size,
            order_num=idx,
            role='core' if it.required else 'elective',
            estimated_minutes=it.estimated_minutes or 60,
        )
        db.session.add(node)
        db.session.flush()
        node_ids.append(node.id)

    db.session.add(UserPathEnrollment(
        user_id=user.id, path_id=path.id,
        total_count=len(node_ids),
        current_node_id=node_ids[0] if node_ids else None,
    ))
    tpl.use_count = (tpl.use_count or 0) + 1
    db.session.commit()
    return jsonify({
        'message': '已生成学习路径并加入我的学习路径',
        'path_id': path.id,
        'nodes_count': len(node_ids),
        'schedule': schedule,
    }), 201