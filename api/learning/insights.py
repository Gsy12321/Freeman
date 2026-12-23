"""自我学习模块 拆分产物（v8.0 Phase A）：子域 insights。

整段搬移自 api/learning_routes.py L70-L6535（12 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


_INSIGHT_TITLE_MAX = 200    # StudyInsight.title       String(200)

# ══ v7.19 学习心得：固定三段（感悟与收获 / 心得与总结 / 反思创造）+ 周期归档 ══

_INSIGHT_SECTION_MAX = 4000      # 单段字数上限，与 ai_generate_insight_draft 的截断同档

_INSIGHT_TAG_MAX = 8

def _insight_range(period_type, start=None, end=None, note=None):
    """周期起止 -> (aware UTC 起点, aware UTC 终点, 阶段说明)

    day/week/month 不给起止就按本地日历倒推一个整周期：日界必须走本地，按 UTC 日切会在
    本地 00:00-07:59 少算一天（v5.35 打卡那次的坑）。终点取末日 23:59:59.999999，这样
    iso_local 截前 10 位显示的就是末日而不是次日，前端不必再减一天。
    """
    if period_type not in INSIGHT_PERIOD_LABELS:
        raise ValueError(f'未知周期类型：{period_type}，可选 {sorted(INSIGHT_PERIOD_LABELS)}')
    span = {'day': 1, 'week': 7, 'month': 30}.get(period_type)
    note = (note or '').strip()[:80] or None
    if span:
        today = local_today()
        s = parse_dt(start) if start else local_day_start(today - timedelta(days=span - 1))
        e = parse_dt(end) if end else (local_day_start(today) + timedelta(days=1)
                                       - timedelta(microseconds=1))
        if e < s:
            raise ValueError('周期终点不能早于起点')
        return s, e, note
    s = parse_dt(start) if start else None
    e = parse_dt(end) if end else None
    # 阶段/自定义是「本人自己划的一段」，服务端猜不出来：至少要说清起止或这段叫什么
    if not note and not (s and e):
        raise ValueError('阶段/自定义周期请填写起止日期，或写明阶段名称')
    if s and e and e < s:
        raise ValueError('周期终点不能早于起点')
    return s, e, note

def _insight_period_text(i):
    """周期的中文描述：起止日期或阶段名。卡片与分享正文都取它，免得各处各拼一套。"""
    text = ''
    if i.period_start and i.period_end:
        s, e = fmt_local(i.period_start, '%Y-%m-%d'), fmt_local(i.period_end, '%Y-%m-%d')
        text = s if s == e else f'{s} ~ {e}'
    elif i.period_start:
        text = f'{fmt_local(i.period_start, "%Y-%m-%d")} 起'
    if i.period_note:
        text = f'{i.period_note}（{text}）' if text else i.period_note
    return text or INSIGHT_PERIOD_LABELS.get(i.period_type, i.period_type)

def _kind_labels(kind):
    """成果形态 → 段名表。论文七段、心得三段，其余一律按心得兜底。"""
    return PAPER_SECTION_LABELS if kind == 'paper' else INSIGHT_SECTION_LABELS

def _insight_sections(i):
    """按 kind 取段内容：心得读三列，论文读 paper_json（缺失的键补空串）。"""
    if (i.kind or 'insight') == 'paper':
        raw = i.paper_json if isinstance(i.paper_json, dict) else {}
        return {k: str(raw.get(k) or '') for k in PAPER_SECTION_LABELS}
    return {k: getattr(i, k) or '' for k in INSIGHT_SECTION_LABELS}

def _clean_paper_sections(data):
    """论文七段清洗：逐段限长，全空拒存；关键词只收敛长度，不强制格式。"""
    sections = {}
    for key, label in PAPER_SECTION_LABELS.items():
        text = str(data.get(key) or '').strip()
        if len(text) > _INSIGHT_SECTION_MAX:
            raise ValueError(f'{label} 过长（单段上限 {len(text)} 字，'
                             f'限 {_INSIGHT_SECTION_MAX} 字）')
        sections[key] = text
    if not any(sections.values()):
        raise ValueError('论文各段里至少要填写一段')
    return sections

def _insight_to_dict(i, with_content=True):
    """成果序列化：列表给各段前 60 字预览 + 字数，详情给全文与关联的计划/知识点。

    v7.26 起同一张表承载心得与论文，段名与段内容都按 kind 分流，
    前端只照 section_labels 遍历，不必为两种形态写两套模板。
    """
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    sections = _insight_sections(i)
    d = {
        'id': i.id, 'title': i.title,
        'kind': kind, 'kind_label': INSIGHT_KIND_LABELS.get(kind, kind),
        'period_type': i.period_type,
        'period_label': INSIGHT_PERIOD_LABELS.get(i.period_type, i.period_type),
        'period_start': iso_local(i.period_start), 'period_end': iso_local(i.period_end),
        'period_note': i.period_note, 'period_text': _insight_period_text(i),
        'tags': list(i.tags or []), 'source': i.source,
        'attachments': _attachments_out_items(
            _normalize_attachments(i.attachment_json or []),
            f'/api/learning/insights/{i.id}/attachments'),
        'plan_id': i.plan_id, 'knowledge_point_id': i.knowledge_point_id,
        'is_public': bool(i.is_public), 'views': int(i.views or 0),
        'share_post_id': i.share_post_id,
        'share_moment_id': i.share_moment_id,
        'section_labels': labels,
        'created_at': iso_local(i.created_at), 'updated_at': iso_local(i.updated_at),
        'word_count': sum(len(v) for v in sections.values()),
    }
    for key, text in sections.items():
        if with_content:
            d[key] = text
        else:
            d.setdefault('previews', {})[key] = text[:60]
    if with_content:
        d['plan_title'] = i.plan.title if i.plan else None
        d['kp_name'] = i.knowledge_point.name if i.knowledge_point else None
    return d

def _clean_insight_sections(data):
    """三段清洗：逐段限长，三段全空直接拒——一条心得至少得说出点东西来。

    「至少两段」这种要求会把人挡在门口：现实里很多人只写反思那一栏，那也是一条心得。
    """
    sections = {}
    for key in INSIGHT_SECTION_LABELS:
        text = str(data.get(key) or '').strip()
        if len(text) > _INSIGHT_SECTION_MAX:
            raise ValueError(f'{INSIGHT_SECTION_LABELS[key]} 过长（单段上限 {len(text)} 字，'
                             f'限 {_INSIGHT_SECTION_MAX} 字）')
        sections[key] = text
    if not any(sections.values()):
        raise ValueError('三段里至少要填写一段')
    return sections

def _clean_insight_tags(value):
    """标签口径同笔记与社区：单项 ≤20 字、总数 ≤8、去重、拒含斜杠的（斜杠是路由分隔符）。"""
    if not value:
        return []
    if isinstance(value, str):
        value = value.replace('，', ',').replace('、', ',').split(',')
    if not isinstance(value, (list, tuple)):
        return []
    tags = []
    for item in value:
        t = str(item or '').strip().lstrip('#')[:20]
        if not t or '/' in t or t in tags:
            continue
        tags.append(t)
        if len(tags) >= _INSIGHT_TAG_MAX:
            break
    return tags

def _insight_facts(user_id, days=7):
    """把一段周期的学习数据压成给 AI 的事实清单（纯文本，供 ai_generate_insight_draft）

    只给聚合数字与知识点名字：题目正文、笔记与资料原文一概不外传——AI 需要知道的是
    「做了什么、做到什么程度」，怎么看待这些必须由用户自己写。数据薄也照常出清单，
    服务端把 0 也写进去，模型那边就会转成引导式提问而不是编一段假的努力出来。
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 120))     # 不能写 days or 7：0 会被悄悄换成 7
    ov = _report_overview_payload(user_id, days)
    cutoff = utcnow() - timedelta(days=days)
    lines = [f'统计区间：最近 {days} 天（截至 {fmt_local(utcnow(), "%Y-%m-%d")}）']
    if ov['total_questions']:
        lines.append(f"- 练习题量 {ov['total_questions']} 道，答对 {ov['correct_count']} 道，"
                     f"正确率 {ov['score_ratio'] * 100:.0f}%")
    else:
        lines.append('- 区间内没有练习题量')
    lines.append(f"- 有效学习时长 {ov['total_time_sec'] // 60} 分钟，学习会话 {ov['sessions_count']} 次")
    lines.append(f"- 错题本累计 {ov['wrong_total']} 条，已攻克 {ov['wrong_mastered']} 条，"
                 f"未攻克 {ov['wrong_unmastered']} 条")
    lines.append(f"- 进行中的学习计划 {ov['active_plans']} 个")

    checkins = StudyCheckin.query.filter_by(user_id=user_id).filter(
        StudyCheckin.day >= local_today() - timedelta(days=days - 1)).all()
    lines.append(f'- 打卡 {len(checkins)} 天，累计 {sum(c.minutes or 0 for c in checkins)} 分钟，'
                 f'完成任务 {sum(c.tasks_done or 0 for c in checkins)} 项')
    moods = [c.mood for c in checkins if c.mood]
    if moods:
        top = max(set(moods), key=moods.count)
        lines.append(f'- 打卡心情出现最多的是 {top}（{moods.count(top)}/{len(moods)} 次）')

    tasks = (db.session.query(StudyPlanTask)
             .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id)
             .filter(StudyPlan.user_id == user_id).all())
    done_cnt = sum(1 for t in tasks
                   if t.status == 'done' and t.done_at and t.done_at >= cutoff)
    open_cnt = sum(1 for t in tasks if t.status != 'done')
    lines.append(f'- 计划任务：区间内完成 {done_cnt} 项，仍待办 {open_cnt} 项')

    mat_q = StudyMaterial.query.filter(StudyMaterial.user_id == user_id,
                                       StudyMaterial.updated_at >= cutoff,
                                       StudyMaterial.status == 'active')
    lines.append(f'- 区间内新增或更新学习资料 {mat_q.count()} 份，'
                 f'学习笔记 {StudyNote.query.filter(StudyNote.user_id == user_id, StudyNote.updated_at >= cutoff).count()} 篇')
    from ai_service import MATERIAL_KIND_NAMES
    kind_rows = (db.session.query(StudyMaterial.kind, func.count(StudyMaterial.id))
                 .filter(StudyMaterial.user_id == user_id,
                         StudyMaterial.updated_at >= cutoff,
                         StudyMaterial.status == 'active')
                 .group_by(StudyMaterial.kind).all())
    if kind_rows:
        lines.append('- 资料构成：' + '、'.join(
            f'{MATERIAL_KIND_NAMES.get(k, k)} {n} 份' for k, n in kind_rows))

    masteries = (KnowledgeMastery.query.filter_by(user_id=user_id)
                 .order_by(KnowledgeMastery.level.asc()).limit(5).all())
    weak = [f'{m.knowledge_point.name}（原始掌握度 {m.level:.0f}）'
            for m in masteries if m.knowledge_point]
    if weak:
        lines.append('- 掌握度最低的知识点：' + '、'.join(weak))
    return '\n'.join(lines)

@api_learning_bp.route('/learning/insights', methods=['GET'])
def api_insight_list():
    """成果列表：按 kind（心得/论文）/周期/标签/关键词筛选，返回各段预览与计数。

    v7.26 起同一端点承载两种形态：kind 默认 insight，论文不按周期聚合，
    tabs 只留一个「全部」，免得前端为两类成果各写一套筛选条。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kind = (request.args.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        kind = 'insight'
    labels = _kind_labels(kind)
    period = (request.args.get('period') or '').strip()
    tag = (request.args.get('tag') or '').strip()
    q = (request.args.get('q') or '').strip()
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(50, max(1, int(request.args.get('size', 10))))
    except (TypeError, ValueError):
        page, size = 1, 10

    rows = (StudyInsight.query.filter_by(user_id=user.id, kind=kind)
            .order_by(StudyInsight.updated_at.desc()).all())
    if kind == 'paper':
        tabs = {'all': len(rows)}
    else:
        tabs = {k: 0 for k in INSIGHT_PERIOD_LABELS}
        for r in rows:
            tabs[r.period_type] = tabs.get(r.period_type, 0) + 1
        tabs['all'] = len(rows)

    items = []
    for r in rows:
        if kind != 'paper' and period and period != 'all' and r.period_type != period:
            continue
        if tag and tag not in (r.tags or []):
            continue
        if q:
            hay = ' '.join([r.title, _insight_period_text(r), ' '.join(r.tags or [])]
                           + list(_insight_sections(r).values()))
            if q.lower() not in hay.lower():
                continue
        items.append(_insight_to_dict(r, with_content=False))
    total = len(items)
    start = (page - 1) * size
    return jsonify({'items': items[start:start + size], 'total': total, 'page': page,
                    'size': size, 'kind': kind, 'tabs': tabs,
                    'period_labels': INSIGHT_PERIOD_LABELS,
                    'section_labels': labels})

@api_learning_bp.route('/learning/insights', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_create():
    """新建心得：标题留空时按周期自动起名（先让人写下来，标题不是门槛）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    kind = (data.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        return jsonify({'message': '成果类型只能是 insight（心得）或 paper（论文）'}), 400
    period_type = (data.get('period_type') or 'week').strip()
    try:
        sections = _clean_paper_sections(data) if kind == 'paper' \
            else _clean_insight_sections(data)
        s, e, note = _insight_range(period_type, data.get('period_start'),
                                    data.get('period_end'), data.get('period_note'))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    raw_title = str(data.get('title') or '').strip()
    if raw_title and len(raw_title) > _INSIGHT_TITLE_MAX:
        return jsonify({'message': f'心得标题长度不能超过 {_INSIGHT_TITLE_MAX} 字符'}), 400
    i = StudyInsight(
        user_id=user.id, kind=kind,
        title=raw_title or (f'{INSIGHT_PERIOD_LABELS[period_type]}学习心得'
                            if kind == 'insight' else '学术论文'),
        period_type=period_type, period_start=s, period_end=e, period_note=note,
        tags=_clean_insight_tags(data.get('tags')),
        attachment_json=_normalize_attachments(data.get('attachments')) or None,
        plan_id=data.get('plan_id') or None,
        knowledge_point_id=data.get('knowledge_point_id') or None,
        source='ai_draft' if data.get('source') == 'ai_draft' else 'manual',
        is_public=False, views=0,
        paper_json=sections if kind == 'paper' else None,
        **(sections if kind == 'insight' else {}),
    )
    db.session.add(i)
    db.session.commit()
    return jsonify({'message': '论文已保存' if kind == 'paper' else '心得已保存',
                    'insight': _insight_to_dict(i)}), 201

@api_learning_bp.route('/learning/insights/ai-draft', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_insight_ai_draft():
    """AI 心得初稿：按最近 N 天学习数据生成三段草稿，不落库，回前端编辑后再保存。

    额度三步走与讲解卡同构；AI 挂掉时 services 内部降级成「把真实数据列出来 + 留待填写」
    的框架而不是报错——初稿本来就是给人改的，给不出漂亮话也不能把入口堵死。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    try:
        days = max(1, min(int(data.get('days') or 7), 120))
    except (TypeError, ValueError):
        days = 7
    focus = str(data.get('focus') or '').strip()[:200] or None

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429
    t0 = time.perf_counter()
    try:
        facts = _insight_facts(user.id, days)
    except Exception:
        logger.exception('[learning] 心得数据摘要拼装失败')
        return jsonify({'message': '学习数据读取失败，请稍后重试'}), 500
    from ai_service import ai_generate_insight_draft
    try:
        draft, degraded = ai_generate_insight_draft(db.session, facts, focus)
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    charge_ai_quota(user)
    log_ai_usage(user.id, 'insight', 'degraded' if degraded else 'success',
                 (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'draft': draft, 'degraded': degraded, 'facts': facts, 'days': days,
                    'section_labels': INSIGHT_SECTION_LABELS,
                    'message': '已生成初稿，请修改后再保存' if not degraded
                               else 'AI 暂不可用，已按你的学习数据列出待填写框架'})

@api_learning_bp.route('/learning/insights/user/<int:uid>', methods=['GET'])
def api_insight_user_public(uid):
    """他人主页：某人公开的心得列表（只给预览，正文仍走详情接口）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (StudyInsight.query.filter_by(user_id=uid, is_public=True)
            .order_by(StudyInsight.updated_at.desc()).limit(50).all())
    owner = db.session.get(User, uid)
    return jsonify({'items': [_insight_to_dict(r, with_content=False) for r in rows],
                    'username': owner.username if owner else None})

@api_learning_bp.route('/learning/insights/<int:iid>', methods=['GET'])
def api_insight_detail(iid):
    """心得详情：本人全量；他人只能读已公开的，并计一次浏览。

    未公开对外与「不存在」同口径，不回「无权限」——否则公开开关就成了探测别人
    写过哪些心得的探针。教师也没有默认读权：心得是私人复盘，不是作业。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i:
        return jsonify({'message': '心得不存在'}), 404
    if i.user_id != user.id:
        if not i.is_public:
            return jsonify({'message': '心得不存在'}), 404
        i.views = int(i.views or 0) + 1
        db.session.commit()
        owner = db.session.get(User, i.user_id)
        data = _insight_to_dict(i)
        # 公开心得不外显关联的计划标题以外的私人线索：知识点与预览都是本人写的内容，保留
        data['owner'] = {'id': i.user_id, 'username': owner.username if owner else None}
        return jsonify(data)
    return jsonify(_insight_to_dict(i))

@api_learning_bp.route('/learning/insights/<int:iid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_update(iid):
    """修改心得（仅本人）：三段、周期、标签、关联项都可改，公开状态另走 public 接口。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    kind = i.kind or 'insight'
    period_type = (data.get('period_type') or i.period_type).strip()
    try:
        if kind == 'paper':
            sections = _clean_paper_sections(data) if any(
                k in data for k in PAPER_SECTION_LABELS) else None
        else:
            sections = _clean_insight_sections(data) if any(
                k in data for k in INSIGHT_SECTION_LABELS) else None
        s, e, note = _insight_range(period_type, data.get('period_start') or (i.period_start and iso_local(i.period_start)),
                                    data.get('period_end') or (i.period_end and iso_local(i.period_end)),
                                    data.get('period_note', i.period_note))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    if 'title' in data:
        t = str(data.get('title') or '').strip()[:200]
        if not t:
            return jsonify({'message': '标题不能为空'}), 400
        i.title = t
    i.period_type, i.period_start, i.period_end, i.period_note = period_type, s, e, note
    if 'tags' in data:
        i.tags = _clean_insight_tags(data.get('tags'))
    if 'attachments' in data:
        i.attachment_json = _normalize_attachments(data.get('attachments')) or None
    if 'plan_id' in data:
        i.plan_id = data.get('plan_id') or None
    if 'knowledge_point_id' in data:
        i.knowledge_point_id = data.get('knowledge_point_id') or None
    if sections:
        if kind == 'paper':
            i.paper_json = sections
        else:
            for key, text in sections.items():
                setattr(i, key, text)
    db.session.commit()
    return jsonify({'message': '已保存', 'insight': _insight_to_dict(i)})

@api_learning_bp.route('/learning/insights/<int:iid>', methods=['DELETE'])
def api_insight_delete(iid):
    """删除心得（仅本人）。已分享出去的社区帖不跟着删：帖子在社区有独立的删除流程。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    db.session.delete(i)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/insights/<int:iid>/attachments/<int:idx>/download', methods=['GET'])
def api_insight_attachment_download(iid, idx):
    """心得附件下载/内联预览：本人或已公开的心得可读。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or (i.user_id != user.id and not i.is_public):
        return jsonify({'message': '心得不存在'}), 404
    atts = i.attachment_json or []
    if idx < 0 or idx >= len(atts) or not isinstance(atts[idx], dict):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx]
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, os.path.basename(att.get('stored_name') or ''),
                               as_attachment=not inline,
                               download_name=att.get('name') or att.get('filename'))

@api_learning_bp.route('/learning/insights/<int:iid>/public', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_public(iid):
    """公开 / 撤下心得（仅本人）：公开后他人可在其主页与详情读到全文。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    i.is_public = bool(data.get('is_public'))
    db.session.commit()
    return jsonify({'message': '已公开' if i.is_public else '已设为私有',
                    'is_public': i.is_public, 'views': int(i.views or 0)})

def _publish_insight_moment(user, insight, kind_name, body_text, anonymous):
    """把成果整篇发成一条社区动态（长文形态），返回新建的 CommunityMoment。"""
    return _publish_community_moment(user, kind_name, insight.title, body_text, anonymous)

@api_learning_bp.route('/learning/insights/<int:iid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_share(iid):
    """把心得发成社区经验帖，并顺带公开。

    分享即公开：正文都整篇贴到社区里了，本体还标私有就是「帖能看、心得不能看」的割裂，
    浏览数也无处累计。原帖还在时直接回原帖 id，连点两次不会刷出两串一样的经验帖。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    target = (data.get('target') or 'post').strip()
    if target not in ('post', 'moment'):
        return jsonify({'message': '分享目标只能是 post（社区帖子）或 moment（微博动态）'}), 400
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    kind_name = INSIGHT_KIND_LABELS.get(kind, kind)
    text = _insight_to_dict(i)
    body = [f'> 来自为学空间·{kind_name}（{text["period_text"]}）', '']
    for key, label in labels.items():
        seg = (text.get(key) or '').strip()
        if seg:
            body += [f'## {label}', '', seg, '']
    if not any((text.get(k) or '').strip() for k in labels):
        return jsonify({'message': f'{kind_name}还是空的，先写点内容再分享'}), 400
    note = str(data.get('note') or '').strip()[:300]
    if note:
        body += ['---', '', note]
    body_text = '\n'.join(body)

    if target == 'moment':
        if i.share_moment_id:
            from database.models import CommunityMoment
            alive = db.session.get(CommunityMoment, i.share_moment_id)
            if alive is not None and not alive.deleted:
                # 之前发过但可能中途被设回私有：回原动态的同时补回公开，保持「帖在即公开」
                if not i.is_public:
                    i.is_public = True
                    db.session.commit()
                return jsonify({'message': '这篇内容已经发过动态了', 'moment_id': alive.id,
                                'existed': True, 'is_public': True}), 200
            i.share_moment_id = None
        moment = _publish_insight_moment(user, i, kind_name, body_text,
                                          bool(data.get('anonymous')))
        i.is_public = True
        i.share_moment_id = moment.id
        db.session.commit()
        try:
            create_notification(user.id, '已发布到社区动态',
                                f'「{i.title}」已发布为社区动态。',
                                type='success', related_type='community_moment',
                                related_id=moment.id)
        except Exception:
            db.session.rollback()
            logger.exception('[learning] 成果分享动态通知创建失败 moment_id=%s', moment.id)
        return jsonify({'message': '已发布到社区动态', 'moment_id': moment.id,
                        'is_public': True, 'target': 'moment'}), 201

    if i.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, i.share_post_id)
        if alive is not None and not alive.deleted:
            if not i.is_public:
                i.is_public = True
                db.session.commit()
            return jsonify({'message': '这篇内容已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': True}), 200
        i.share_post_id = None

    from api.community import sync_to_community   # v8.2：原 utils.community_bridge，已归位 community 域
    category = 'resource' if kind == 'paper' else 'experience'
    post = sync_to_community(
        actor_id=user.id,
        category=category,
        title=f'[{kind_name}] {i.title}'[:100],
        content=body_text,
        tags=list(i.tags or []) + ([kind_name] if kind == 'paper' else [text['period_label']]),
        anonymous=bool(data.get('anonymous')),
    )
    i.is_public = True
    i.share_post_id = post.id
    db.session.commit()

    # 通知是旁路：帖已发成、库已落，写挂不能反过来把分享报成失败
    try:
        create_notification(user.id, '内容已分享到社区',
                            f'「{i.title}」已发布为社区帖子。',
                            type='success', related_type='community_post', related_id=post.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 成果分享通知创建失败 post_id=%s', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id,
                    'is_public': True, 'target': 'post'}), 201

def _parse_markdown_insight(content, labels):
    """按「## 段名」把 .md 正文拆成段；未命中段名的正文归入首段。

    标题取首个未命中段名的一级标题（# xxx）；命中段名的小标题一律视为分节。
    """
    label_to_key = {label: key for key, label in labels.items()}
    first_key = next(iter(labels))
    sections = {k: [] for k in labels}
    title, current, preamble = None, None, []
    for raw in (content or '').splitlines():
        m = re.match(r'^(#{1,3})\s+(.*)$', raw.strip())
        if m:
            level, heading = len(m.group(1)), m.group(2).strip()
            if level == 1 and title is None and heading not in label_to_key:
                title = heading
                continue
            key = label_to_key.get(heading)
            if key:
                current = key
                continue
        (sections[current] if current else preamble).append(raw)
    out = {k: '\n'.join(v).strip() for k, v in sections.items()}
    if preamble and not out[first_key]:
        out[first_key] = '\n'.join(preamble).strip()
    return title, out

@api_learning_bp.route('/learning/insights/<int:iid>/export.md', methods=['GET'])
def api_insight_export_md(iid):
    """导出为 Markdown：本人或已公开成果可下载，段名与编辑页一致。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or (i.user_id != user.id and not i.is_public):
        return jsonify({'message': '内容不存在'}), 404
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    sections = _insight_sections(i)
    meta = [f'> 类型：{INSIGHT_KIND_LABELS.get(kind, kind)}',
            f'> 周期：{_insight_period_text(i)}',
            f'> 更新时间：{fmt_local(i.updated_at, "%Y-%m-%d %H:%M")}']
    if i.tags:
        meta.append('> 标签：' + '、'.join(i.tags))
    lines = [f'# {i.title}', ''] + meta + ['']
    for key, label in labels.items():
        seg = (sections.get(key) or '').strip()
        if seg:
            lines += [f'## {label}', '', seg, '']
    atts = _normalize_attachments(i.attachment_json or [])
    if atts:
        lines += ['## 附件', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
        lines.append('')
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', i.title or 'export').strip()[:60] or 'export'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})

@api_learning_bp.route('/learning/insights/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_import_md():
    """导入 .md：前端读文件后把全文放到 content，这里按段名还原分段并落库。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'message': '请先选择要导入的 Markdown 文件'}), 400
    if len(content) > 60000:
        return jsonify({'message': 'Markdown 文件过大（上限 60000 字符）'}), 400
    kind = (data.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        return jsonify({'message': '成果类型只能是 insight（心得）或 paper（论文）'}), 400
    labels = _kind_labels(kind)
    md_title, sections = _parse_markdown_insight(content, labels)
    try:
        sections = _clean_paper_sections(sections) if kind == 'paper' \
            else _clean_insight_sections(sections)
        period_type = (data.get('period_type') or 'week').strip() or 'week'
        s, e, note = _insight_range(period_type, data.get('period_start'),
                                    data.get('period_end'), data.get('period_note'))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    title = str(data.get('title') or '').strip()[:200] or (md_title or '')[:200]
    i = StudyInsight(
        user_id=user.id, kind=kind,
        title=title or f'导入的{INSIGHT_KIND_LABELS[kind]}',
        period_type=period_type, period_start=s, period_end=e, period_note=note,
        tags=_clean_insight_tags(data.get('tags')),
        source='manual', is_public=False, views=0,
        paper_json=sections if kind == 'paper' else None,
        **(sections if kind == 'insight' else {}),
    )
    db.session.add(i)
    db.session.commit()
    return jsonify({'message': '已导入', 'insight': _insight_to_dict(i)}), 201