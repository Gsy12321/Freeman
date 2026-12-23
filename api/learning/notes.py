"""自我学习模块 拆分产物（v8.0 Phase A）：子域 notes。

整段搬移自 api/learning_routes.py L67-L7801（18 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


_NOTE_TITLE_MAX = 200       # StudyNote.title          String(200)

_NOTE_CATEGORY_MAX = 50     # StudyNote.category       String(50)

def _notify_share(user_id, title, content, related_type, related_id):
    """发布成功的站内通知：旁路逻辑，写挂只记日志，不能反过来把发布报成失败。"""
    try:
        create_notification(user_id, title, content, type='success',
                            related_type=related_type, related_id=related_id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 发布通知创建失败 related=%s:%s', related_type, related_id)

# ── 自由学习笔记 ──────────────────────────────────────

_NOTE_CONTENT_MAX = 20000

# ── v7.34 Obsidian 属性面板：正文开头 YAML frontmatter（不建表） ──────────
# 属性/别名只存在正文里，Obsidian 与其它 Markdown 工具都认得这个位置，导出即带走；
# 建表则要为「正文里已有一份、库里再存一份」做双向对账，改标题时还要同步两份真值。
# 这里刻意只解析 Obsidian 常用的「键: 值」「键: [a, b]」「键:\n  - a」三种写法：
# 引入 PyYAML 只为读几行属性不值得，而且用户手写嵌套结构只要缩进错一次，整篇就打不开。
_FM_MAX = 4000

_FM_RE = re.compile(r'\A---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)')

_FM_KEY_RE = re.compile(r'^([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*:\s*(.*)$')

def _parse_frontmatter(text):
    """解析正文开头的 frontmatter，返回 (meta, 去掉该块后的正文)。

    无法识别的行直接跳过但不删正文：meta 只用于展示与索引，正文始终原样保留。
    """
    src = str(text or '')
    m = _FM_RE.match(src)
    if not m:
        return {}, src
    lines = m.group(1)[:_FM_MAX].splitlines()
    meta, i = {}, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        km = _FM_KEY_RE.match(line.strip())
        if not km:
            continue
        key, raw = km.group(1), km.group(2).strip()
        if not raw:
            arr = []
            while i < len(lines) and re.match(r'^\s*-\s+', lines[i]):
                item = re.sub(r'^\s*-\s+', '', lines[i]).strip().strip('"\'')
                if item:
                    arr.append(item)
                i += 1
            meta[key] = arr
            continue
        if raw.startswith('[') and raw.endswith(']'):
            meta[key] = [x.strip().strip('"\'') for x in raw[1:-1].split(',') if x.strip()]
        else:
            meta[key] = raw.strip('"\'')
    return meta, src[m.end():]

def _note_frontmatter(n):
    """从笔记正文取 (别名列表, 自定义属性)；别名参与双链解析与全局索引。"""
    meta, _ = _parse_frontmatter(n.content or '')
    aliases = meta.pop('aliases', [])
    if isinstance(aliases, str):
        aliases = [a.strip() for a in re.split(r'[,，、]', aliases) if a.strip()]
    if not isinstance(aliases, list):
        aliases = []
    aliases = [str(a).strip()[:100] for a in aliases if str(a).strip()][:20]
    return aliases, meta

def _note_to_dict(n, brief=False):
    aliases, props = _note_frontmatter(n)
    d = {'id': n.id, 'title': n.title, 'category': n.category,
         'tags': n.tags or [], 'pinned': bool(n.pinned), 'source': n.source,
         'is_public': bool(n.is_public), 'aliases': aliases, 'properties': props,
         'share_post_id': n.share_post_id, 'share_moment_id': n.share_moment_id,
         'attachments': _attachments_out_items(
             _normalize_attachments(n.attachment_json or []),
             f'/api/learning/attachments/{n.id}'),
         'created_at': iso_local(n.created_at), 'updated_at': iso_local(n.updated_at)}
    if brief:
        d['excerpt'] = _md_excerpt(n.content, 100)
    else:
        d['content'] = n.content
    return d

def _clean_note_tags(raw):
    """标签列表清洗：去重、去空、每项≤20字、最多 8 个"""
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for t in raw:
        t = str(t or '').strip()[:20]
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:8]

@api_learning_bp.route('/learning/notes', methods=['GET'])
def api_note_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kw = (request.args.get('q') or '').strip()
    tag = (request.args.get('tag') or '').strip()
    tag_deep = (request.args.get('tag_deep') or '').strip()
    category = (request.args.get('category') or '').strip()
    query = StudyNote.query.filter_by(user_id=user.id)
    if kw:
        like = f'%{kw}%'
        query = query.filter(or_(StudyNote.title.like(like), StudyNote.content.like(like)))
    if tag:
        # tags 为 JSON 字符串数组，用序列化后的带引号片段精确匹配元素
        query = query.filter(StudyNote.tags.like(f'%"{tag}"%'))
    if category:
        query = query.filter_by(category=category)
    if tag_deep:
        # 嵌套标签父级筛选：命中 `父` 本身与 `父/子` 任意层级。刻意在 Python 侧比而
        # 不拼 LIKE '父/%'——标签里允许出现 % 和 _，LIKE 通配会把别人的标签当模式用
        rows = query.order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc()).limit(1000).all()
        items = [n for n in rows
                 if any(t == tag_deep or str(t).startswith(tag_deep + _NESTED_TAG_SEP)
                        for t in (n.tags or []))][:200]
    else:
        items = query.order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc()).limit(200).all()
    all_tags = sorted({t for n in StudyNote.query.filter_by(user_id=user.id).all()
                       for t in (n.tags or [])})
    categories = sorted({n.category for n in StudyNote.query.filter_by(user_id=user.id).all()
                         if n.category})
    return jsonify({'total': len(items),
                    'items': [_note_to_dict(n, brief=True) for n in items],
                    'tags': all_tags, 'categories': categories})

@api_learning_bp.route('/learning/notes', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '').strip()
    if not title:
        return jsonify({'message': '笔记标题不能为空'}), 400
    if len(title) > _NOTE_TITLE_MAX:
        return jsonify({'message': f'笔记标题长度不能超过 {_NOTE_TITLE_MAX} 字符'}), 400
    if len(content) > _NOTE_CONTENT_MAX:
        return jsonify({'message': f'笔记内容不能超过 {_NOTE_CONTENT_MAX} 字'}), 400
    category = str(data.get('category') or '').strip() or None
    if category and len(category) > _NOTE_CATEGORY_MAX:
        return jsonify({'message': f'笔记分类长度不能超过 {_NOTE_CATEGORY_MAX} 字符'}), 400
    n = StudyNote(user_id=user.id, title=title, content=content,
                  category=category,
                  tags=_clean_note_tags(data.get('tags')))
    if 'attachments' in data:
        n.attachment_json = _normalize_attachments(data.get('attachments')) or None
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已创建', 'note': _note_to_dict(n)})

@api_learning_bp.route('/learning/notes/<int:nid>', methods=['GET'])
def api_note_detail(nid):
    """笔记详情：本人全量；他人只能读已公开的（未公开一律 404，不泄露存在性）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or (n.user_id != user.id and not n.is_public):
        return jsonify({'message': '笔记不存在'}), 404
    data = _note_to_dict(n)
    if n.user_id != user.id:
        owner = db.session.get(User, n.user_id)
        data['owner'] = {'id': n.user_id,
                         'username': owner.username if owner else None}
    return jsonify(data)

def _relink_references(uid, old_title, new_title, exclude_id=None, limit=1000):
    """标题改名后，把本人其它笔记里的 [[旧名]] / [[旧名|别名]] / [[旧名#小节]] 改成新名。

    与 Obsidian 一致：改的是引用文字，不动目标笔记正文；未在正文里出现的旧名不凭空造链接。
    只处理本人笔记（他人笔记不在同一命名空间，替别人改正文是越权）。
    """
    pattern = re.compile(r'\[\[' + re.escape(old_title) + r'(?=[\]\|#])')
    rows = (StudyNote.query.filter(StudyNote.user_id == uid,
                                   StudyNote.id != (exclude_id if exclude_id else -1))
            .order_by(StudyNote.updated_at.desc()).limit(limit).all())
    changed = []
    for m in rows:
        text = m.content or ''
        new_text = pattern.sub('[[' + new_title, text)
        if new_text != text:
            m.content = new_text
            changed.append(m)
    if changed:
        db.session.commit()
        user = db.session.get(User, uid)
        if user:
            for m in changed:
                _sync_note_links(user, m)
    return len(changed)

@api_learning_bp.route('/learning/notes/<int:nid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_update(nid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    old_title = (n.title or '').strip()
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = str(data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '笔记标题不能为空'}), 400
        if len(title) > _NOTE_TITLE_MAX:
            return jsonify({'message': f'笔记标题长度不能超过 {_NOTE_TITLE_MAX} 字符'}), 400
        n.title = title
    if 'content' in data:
        content = str(data.get('content') or '')
        if len(content) > _NOTE_CONTENT_MAX:
            return jsonify({'message': f'笔记内容不能超过 {_NOTE_CONTENT_MAX} 字'}), 400
        n.content = content
    if 'category' in data:
        category = str(data.get('category') or '').strip() or None
        if category and len(category) > _NOTE_CATEGORY_MAX:
            return jsonify({'message': f'笔记分类长度不能超过 {_NOTE_CATEGORY_MAX} 字符'}), 400
        n.category = category
    if 'tags' in data:
        n.tags = _clean_note_tags(data.get('tags'))
    if 'attachments' in data:
        n.attachment_json = _normalize_attachments(data.get('attachments')) or None
    if 'pinned' in data:
        n.pinned = bool(data.get('pinned'))
    db.session.commit()
    # v7.34 标题改名自动改链：只改本人其它笔记正文里的 [[旧名]]，并同步边表
    relinked = 0
    new_title = (n.title or '').strip()
    if old_title and new_title and old_title != new_title:
        relinked = _relink_references(user.id, old_title, new_title, exclude_id=n.id)
    _sync_note_links(user, n)
    return jsonify({'message': '已保存', 'note': _note_to_dict(n), 'relinked': relinked})

@api_learning_bp.route('/learning/notes/<int:nid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_delete(nid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    db.session.delete(n)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/notes/graph', methods=['GET'])
def api_note_graph():
    """本人笔记的双链图谱：节点=笔记，边=[[链接]] 解析结果。

    同时给出 missing（引用了但还没有对应笔记的标题），前端据此渲染「待创建」
    链接与孤点提示；反向链接不单独出接口，前端从 edges 反查即可。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (StudyNote.query.filter_by(user_id=user.id)
            .order_by(StudyNote.updated_at.desc()).limit(1000).all())

    # 同名笔记按 Obsidian 的就近原则取最近更新的一篇，并把这个歧义如实标出来
    title_index, alias_index, ambiguous = {}, {}, set()
    for n in rows:
        t = (n.title or '').strip()
        if not t:
            continue
        if t in title_index:
            ambiguous.add(t)
            continue          # 已按 updated_at 倒序，先入即最近更新者
        title_index[t] = n
        # v7.34 别名参与解析：[[旧名]] 命中目标笔记的 aliases 也算有效链接；
        # 标题优先于别名（同名/同别名时以最近更新的标题为准），歧义不单独报告。
        aliases, _ = _note_frontmatter(n)
        for a in aliases:
            if a and a not in title_index and a not in alias_index:
                alias_index[a] = n

    nodes = [{'id': n.id, 'title': n.title, 'category': n.category,
              'tags': n.tags or [], 'source': n.source, 'is_public': bool(n.is_public),
              'aliases': _note_frontmatter(n)[0],
              'updated_at': iso_local(n.updated_at)} for n in rows]

    edges, missing = [], {}
    seen_edge = set()
    for n in rows:
        for t in _extract_wiki_targets(n.content):
            dst = title_index.get(t) or alias_index.get(t)
            if dst is None:
                missing.setdefault(t, []).append(n.id)
                continue
            if dst.id == n.id:
                continue      # 自链不成边
            if (n.id, dst.id) in seen_edge:
                continue      # 同一目标被标题与别名各引一次，只算一条边
            seen_edge.add((n.id, dst.id))
            edges.append({'source': n.id, 'target': dst.id, 'title': t})

    degree = {}
    for e in edges:
        degree[e['source']] = degree.get(e['source'], 0) + 1
        degree[e['target']] = degree.get(e['target'], 0) + 1
    for node in nodes:
        node['degree'] = degree.get(node['id'], 0)

    return jsonify({
        'total': len(nodes),
        'nodes': nodes,
        'edges': edges,
        'orphans': [node['id'] for node in nodes if node['degree'] == 0],
        'missing': [{'title': t, 'from': ids} for t, ids in
                    sorted(missing.items(), key=lambda kv: -len(kv[1]))[:50]],
        'ambiguous_titles': sorted(ambiguous),
    })

# ── v7.29 Obsidian 第二批：嵌套标签树 / 每日笔记 / Markdown 导入导出 ──────────
# 仍然零迁移：嵌套标签只是 tags 里的斜杠写法（`_clean_note_tags` 本来就不拦斜杠），
# 每日笔记复用「标题 == 上海日历日」这一约定 get-or-create，模板放前端 localStorage
# （属个人写作偏好，不该为它建表，也不该跨设备静默覆盖用户自己改过的模板）。
# 刻意不给 StudyNote.source 加 'daily' 取值：那列有 CHECK 白名单，动它要迁移 +
# 镜像 CHECK 对账白名单同步，用一个 category 字符串就能表达的事不值得担这个风险。
_NESTED_TAG_SEP = '/'

_DAILY_CATEGORY = '每日笔记'

_DAILY_TEMPLATE = (
    '# {date}\n\n'
    '## 今天学了什么\n\n- \n\n'
    '## 卡住的地方\n\n- \n\n'
    '## 明天要做什么\n\n- \n\n'
    '> 想链到别的笔记就敲两个左方括号 `[[`，会弹出候选列表。\n'
)

# v7.34 周期笔记扩展到周记/月记：标题即周期（ISO 周 `2026-W48` / `2026-11`），
# 与日报同一套 get-or-create 语义，仍然零迁移（标题唯一约定即主键）。
_WEEKLY_CATEGORY = '每周笔记'

_MONTHLY_CATEGORY = '每月笔记'

_WEEKLY_TEMPLATE = (
    '# {date}\n\n'
    '## 本周学了什么\n\n- \n\n'
    '## 遇到的卡点\n\n- \n\n'
    '## 下周计划\n\n- \n\n'
    '> 敲 `[[` 链接到相关笔记，让周记成为索引页。\n'
)

_MONTHLY_TEMPLATE = (
    '# {date}\n\n'
    '## 本月完成\n\n- \n\n'
    '## 掌握得最好的\n\n- \n\n'
    '## 需要回炉的\n\n- \n\n'
    '## 下月目标\n\n- \n\n'
    '> 敲 `[[` 链接到相关笔记，让月记成为索引页。\n'
)

def _note_tag_pairs(uid, limit=1000):
    """本人标签计数 [(标签, 篇数)]，按标签字典序；上限与图谱接口同口径防大账号拖垮"""
    counts = {}
    rows = (StudyNote.query.filter_by(user_id=uid)
            .order_by(StudyNote.updated_at.desc()).limit(limit).all())
    for n in rows:
        for t in (n.tags or []):
            t = str(t).strip()
            if t:
                counts[t] = counts.get(t, 0) + 1
    return sorted(counts.items())

def _build_tag_tree(pairs):
    """把 `领域/子领域` 折成树。

    每个节点给两个计数：`own` 是恰好打上这个全名的篇数，`count` 是含所有子孙的累计
    篇数（父节点上单独点一下就知道整棵树里有多少篇，不必逐层展开）。节点同时带
    `path`（父/子全名）与 `children`，前端树筛选直接把 path 当 `tag_deep` 传回来。
    """
    root = {}
    for tag, cnt in pairs:
        name = str(tag or '').strip()
        if not name:
            continue
        parts = [p.strip() for p in name.split(_NESTED_TAG_SEP) if p.strip()]
        if not parts:
            continue
        siblings = root
        node = None
        path = []
        for p in parts:
            path.append(p)
            node = siblings.get(p)
            if node is None:
                node = {'name': p, 'path': _NESTED_TAG_SEP.join(path),
                        'own': 0, 'count': 0, 'children': {}}
                siblings[p] = node
            node['count'] += cnt        # 祖先累计
            siblings = node['children']
        node['own'] += cnt              # 只有末级节点“拥有”这个全名

    def to_list(mapping):
        return [dict(node, children=to_list(node['children']))
                for _, node in sorted(mapping.items(), key=lambda kv: kv[0])]
    return to_list(root)

@api_learning_bp.route('/learning/notes/tags', methods=['GET'])
def api_note_tag_tree():
    """本人标签的扁平计数 + 斜杠嵌套树（只读聚合，不新增表）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    pairs = _note_tag_pairs(user.id)
    return jsonify({
        'flat': [{'tag': t, 'count': c} for t, c in pairs],
        'tree': _build_tag_tree(pairs),
        'nested': any(_NESTED_TAG_SEP in t for t, _ in pairs),
    })

@api_learning_bp.route('/learning/notes/daily', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_daily():
    """周期笔记（日报/周报/月报）：按上海日历期 get-or-create，连点不建第二篇。

    日期口径必须走 `local_today()`：库内 UTC 时刻 + 固定 +8 意味着按 UTC 日切会在
    本地 00:00–07:59 拿到「昨天」，那正是每日笔记最容易踩错的时间段。
    v7.34 起同一端点接受 `period=day|week|month`，默认 day 保持旧调用方行为不变。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    period = str(data.get('period') or 'day').strip().lower()
    if period not in ('day', 'week', 'month'):
        period = 'day'
    today = local_today()
    # v7.35 日历点任意日期：显式 date 作为周期锚点，缺省仍是今天
    req_date = str(data.get('date') or '').strip()
    if req_date:
        try:
            picked = date.fromisoformat(req_date)
        except ValueError:
            return jsonify({'message': 'date 格式应为 YYYY-MM-DD'}), 400
        if not (1970 <= picked.year <= 2100):
            return jsonify({'message': '日期超出可记录范围'}), 400
        today = picked
    if period == 'week':
        iso = today.isocalendar()
        day = f'{iso[0]}-W{iso[1]:02d}'
        category, template = _WEEKLY_CATEGORY, _WEEKLY_TEMPLATE
    elif period == 'month':
        day = today.strftime('%Y-%m')
        category, template = _MONTHLY_CATEGORY, _MONTHLY_TEMPLATE
    else:
        day = today.strftime('%Y-%m-%d')
        category, template = _DAILY_CATEGORY, _DAILY_TEMPLATE
    n = (StudyNote.query.filter_by(user_id=user.id, title=day)
         .order_by(StudyNote.updated_at.desc()).first())
    created = n is None
    if created:
        n = StudyNote(user_id=user.id, title=day,
                      content=template.format(date=day),
                      category=category, tags=[category])
        db.session.add(n)
        db.session.commit()
        _sync_note_links(user, n)
    label = {'day': '今日笔记', 'week': '本周周记', 'month': '本月月记'}[period]
    return jsonify({'message': f'已创建{label}' if created else f'{label}已存在，直接打开',
                    'date': day, 'period': period, 'created': created,
                    'note': _note_to_dict(n)})

@api_learning_bp.route('/learning/notes/<int:nid>/export.md', methods=['GET'])
def api_note_export_md(nid):
    """笔记导出 Markdown：本人或已公开笔记可下载，元信息走引用行可与正文一起带走。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or (n.user_id != user.id and not n.is_public):
        return jsonify({'message': '笔记不存在'}), 404
    meta = [f'> 分类：{n.category}' if n.category else '',
            ('> 标签：' + '、'.join(n.tags)) if n.tags else '',
            f'> 更新时间：{fmt_local(n.updated_at, "%Y-%m-%d %H:%M")}',
            f'> 可见性：{"公开" if n.is_public else "私有"}']
    lines = [f'# {n.title}', ''] + [m for m in meta if m] + ['', n.content or '']
    atts = _normalize_attachments(n.attachment_json or [])
    if atts:
        lines += ['', '## 附件（导出为文本清单，重新上传才会变回附件）', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', n.title or 'note').strip()[:60] or 'note'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})

@api_learning_bp.route('/learning/notes/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_import_md():
    """导入 .md：前端读文件后把全文放 content，这里拆回标题/分类/标签并新建笔记。

    只走创建一条路径，绝不按标题改已有笔记——「导入」静默覆盖别人写过的正文是数据
    事故；撞名就加时间戳并存。附件不在本轮承诺范围内（md 是纯文本，带不走二进制）。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    raw = str(data.get('content') or '')
    if not raw.strip():
        return jsonify({'message': '请先选择要导入的 Markdown 文件'}), 400
    if len(raw) > _NOTE_CONTENT_MAX:
        return jsonify({'message': f'笔记正文上限 {_NOTE_CONTENT_MAX} 字，'
                                   f'当前 {len(raw)} 字，请拆分后再导入'}), 400
    lines = raw.splitlines()
    title, category, tags = None, None, []
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].startswith('# '):
        title = lines.pop(0)[2:].strip()
    # 标题与元信息行之间导出时空一行，不先跳过就拆不到元信息（会把它当正文留下）
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and lines[0].lstrip().startswith('>'):
        head = lines[0].lstrip()[1:].strip()
        hit = re.findall(r'^(分类|标签|可见性|更新时间)：(.*)$', head)
        if not hit:
            break          # 不是本格式导出的引用行，归回正文，不自作主张删用户内容
        lines.pop(0)
        for key, value in hit:
            if key == '分类' and value.strip():
                category = value.strip()[:_NOTE_CATEGORY_MAX]
            elif key == '标签':
                tags = [t.strip() for t in re.split(r'[、,，]', value) if t.strip()]
    while lines and not lines[0].strip():
        lines.pop(0)
    title = str(data.get('title') or '').strip()[:_NOTE_TITLE_MAX] or (title or '')[:_NOTE_TITLE_MAX]
    title = title or '导入的笔记'
    if (StudyNote.query.filter_by(user_id=user.id, title=title).first() is not None):
        title = f'{title}-{local_today().strftime("%m%d-%H%M")}'[:_NOTE_TITLE_MAX]
    n = StudyNote(user_id=user.id, title=title, content='\n'.join(lines).strip(),
                  category=category, tags=_clean_note_tags(tags))
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已导入', 'note': _note_to_dict(n)}), 201

# ── v7.29 Obsidian 第三批：双链边表（物化索引）与未链接提及 ───────────────
# 边表不是第二份真值：图谱与阅读视图仍以正文现算为准（api_note_graph 口径不变），
# 边表只把两件事变成可 SQL 查询：待创建链接、以及「谁引用了我」的反查。
# 这样分级故意而为之：索引落后只让运营查询不准，不会让用户看到的链接变错。
# 所以写钩子的失败语义定成「只记日志、不动笔记」，补数据走 rebuild_note_links。
def _sync_note_links(user, note):
    """按正文当前内容增删这篇笔记的出边；任何异常都不外溢到笔记写路径。"""
    try:
        targets = set(_extract_wiki_targets(note.content))
        rows = StudyNoteLink.query.filter_by(source_note_id=note.id).all()
        existing = {r.target_title for r in rows}
        if targets == existing:
            return
        for t in targets - existing:
            db.session.add(StudyNoteLink(user_id=user.id, source_note_id=note.id,
                                         target_title=t[:200]))
        for r in rows:
            if r.target_title not in targets:
                db.session.delete(r)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('[note_link] 边表同步失败 note_id=%s', getattr(note, 'id', None))

_MENTION_MIN_LEN = 2      # 单字标题满篇都是，提及列表只会是噪声

@api_learning_bp.route('/learning/notes/<int:nid>/mentions', methods=['GET'])
def api_note_unlinked_mentions(nid):
    """未链接提及（Obsidian Unlinked mentions）：别的笔记正文里写了本篇标题，
    但没用 [[..]] 包起来。返回命中篇数与片段供前端一键补链。

    只本人、只读：候选正文里可能含别人的私有笔记内容，所以下他人一律 404；
    本接口绝不改写任何笔记——补链动作回到编辑器由用户自己保存。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    title = (n.title or '').strip()
    if len(title) < _MENTION_MIN_LEN:
        return jsonify({'title': title, 'total': 0, 'items': [],
                        'reason': '标题太短，未链接提及会全是噪声'})
    rows = (StudyNote.query.filter(StudyNote.user_id == user.id, StudyNote.id != n.id)
            .order_by(StudyNote.updated_at.desc()).limit(1000).all())
    items = []
    for m in rows:
        text = m.content or ''
        if title not in text:
            continue
        linked = [mm.span() for mm in _WIKI_RE.finditer(text)]
        hits = []
        pos = text.find(title)
        while pos != -1:
            if not any(s <= pos < e for s, e in linked):
                hits.append(pos)
            pos = text.find(title, pos + len(title))
        if not hits:
            continue
        cut = max(0, hits[0] - 40)
        snippet = text[cut:hits[0] + len(title) + 60].replace('\n', ' ').strip()
        items.append({'id': m.id, 'title': m.title, 'count': len(hits),
                      'snippet': ('…' if cut else '') + snippet})
        if len(items) >= 30:
            break
    return jsonify({'title': title, 'total': len(items), 'items': items})

@api_learning_bp.route('/learning/notes/user/<int:uid>', methods=['GET'])
def api_note_user_public(uid):
    """某同学公开的笔记列表（只读）：公开开关的发现入口，只给摘要不给正文。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    owner = db.session.get(User, uid)
    if not owner:
        return jsonify({'message': '用户不存在'}), 404
    rows = (StudyNote.query.filter_by(user_id=uid, is_public=True)
            .order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc())
            .limit(100).all())
    return jsonify({'username': owner.username,
                    'items': [_note_to_dict(n, brief=True) for n in rows]})

@api_learning_bp.route('/learning/notes/<int:nid>/public', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_public(nid):
    """公开 / 撤回笔记（仅本人）：公开后他人可读详情。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    n.is_public = bool(data.get('is_public'))
    db.session.commit()
    return jsonify({'message': '已公开' if n.is_public else '已设为私有',
                    'is_public': n.is_public})

@api_learning_bp.route('/learning/notes/<int:nid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_share(nid):
    """把笔记发布到社区：帖子或动态二选一，发布即公开，按回链 id 幂等。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    if not (n.content or '').strip():
        return jsonify({'message': '空白笔记先写点内容再发布'}), 400
    data = request.get_json(silent=True) or {}
    target = (data.get('target') or 'post').strip()
    if target not in ('post', 'moment'):
        return jsonify({'message': '分享目标只能是 post（社区帖子）或 moment（微博动态）'}), 400
    anonymous = bool(data.get('anonymous'))
    body = [f'> 来自为学空间·学习笔记（{n.category or "未分类"}）', '', n.content.strip()]
    note = str(data.get('note') or '').strip()[:300]
    if note:
        body += ['', '---', '', note]
    body_text = '\n'.join(body)

    if target == 'moment':
        if n.share_moment_id:
            from database.models import CommunityMoment
            alive = db.session.get(CommunityMoment, n.share_moment_id)
            if alive is not None and not alive.deleted:
                if not n.is_public:
                    n.is_public = True
                    db.session.commit()
                return jsonify({'message': '这篇笔记已经发过动态了', 'moment_id': alive.id,
                                'existed': True, 'is_public': True}), 200
            n.share_moment_id = None
        moment = _publish_community_moment(user, '学习笔记', n.title, body_text, anonymous)
        n.is_public = True
        n.share_moment_id = moment.id
        db.session.commit()
        _notify_share(user.id, '笔记已发布到社区动态',
                      f'「{n.title}」已发布为社区动态。', 'community_moment', moment.id)
        return jsonify({'message': '已发布到社区动态', 'moment_id': moment.id,
                        'is_public': True, 'target': 'moment'}), 201

    if n.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, n.share_post_id)
        if alive is not None and not alive.deleted:
            if not n.is_public:
                n.is_public = True
                db.session.commit()
            return jsonify({'message': '这篇笔记已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': True}), 200
        n.share_post_id = None
    from api.community import sync_to_community   # v8.2：原 utils.community_bridge，已归位 community 域
    post = sync_to_community(
        actor_id=user.id,
        category='resource',
        title=f'[学习笔记] {n.title}'[:100],
        content=body_text,
        tags=(n.tags or []) + ([n.category] if n.category else []),
        anonymous=anonymous,
    )
    n.is_public = True
    n.share_post_id = post.id
    db.session.commit()
    _notify_share(user.id, '笔记已分享到社区',
                  f'「{n.title}」已发布为社区帖子。', 'community_post', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id,
                    'is_public': True, 'target': 'post'}), 201

# ── 知识点讲解卡 ──────────────────────────────────────

def _explain_to_dict(e):
    kp = e.knowledge_point
    return {'id': e.id, 'topic': e.topic, 'content': e.content,
            'knowledge_point_id': e.knowledge_point_id,
            'knowledge_point_name': kp.name if kp else None,
            'created_at': iso_local(e.created_at)}

@api_learning_bp.route('/learning/explain', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_explain_generate():
    """即问即讲：输入任意主题生成讲解卡并持久化；AI 不可用时降级为框架性提示"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    topic = str(data.get('topic') or '').strip()
    if not topic:
        return jsonify({'message': '请输入讲解主题'}), 400
    topic = topic[:200]

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    # 命中库内知识点时把描述作为术语对齐提示传给 AI
    kp = KnowledgePoint.query.filter(func.lower(KnowledgePoint.name) == topic.lower()).first() \
        or KnowledgePoint.query.filter(KnowledgePoint.name.like(f'%{topic}%')).first()
    source = 'ai'
    t0 = time.perf_counter()
    try:
        from ai_service import ai_explain_topic
        content = ai_explain_topic(db.session, topic, kp.description if kp else None)
    except Exception:
        logger.exception('AI 讲解卡生成失败，降级框架提示')
        content = (
            f"## 一句话说清楚\n「{topic}」的准确定义建议查阅课程资料或问 AI 学习助手获取。\n\n"
            "## 建议行动\n- 在错题本搜索相关题目，从解析中反向理解概念\n"
            "- 到学习路径中找到对应节点完成系统学习\n- AI 恢复后重新生成完整讲解卡\n\n"
            "（AI 服务暂不可用，本卡片为系统自动生成的框架提示）"
        )
        source = 'rule'
    charge_ai_quota(user)
    log_ai_usage(user.id, 'explain',
                 'degraded' if source == 'rule' else 'success',
                 (time.perf_counter() - t0) * 1000)
    card = ExplainCard(user_id=user.id, topic=topic, content=content[:8000],
                       knowledge_point_id=kp.id if kp else None)
    db.session.add(card)
    db.session.commit()
    return jsonify({'card': _explain_to_dict(card), 'source': source})

@api_learning_bp.route('/learning/explain/list', methods=['GET'])
def api_explain_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    items = ExplainCard.query.filter_by(user_id=user.id) \
        .order_by(ExplainCard.created_at.desc()).limit(50).all()
    return jsonify({'items': [_explain_to_dict(e) for e in items]})

@api_learning_bp.route('/learning/explain/<int:eid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_explain_delete(eid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    card = db.session.get(ExplainCard, eid)
    if not card or card.user_id != user.id:
        return jsonify({'message': '讲解卡不存在'}), 404
    db.session.delete(card)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/explain/<int:eid>/to-note', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_explain_to_note(eid):
    """讲解卡一键转存为学习笔记"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    card = db.session.get(ExplainCard, eid)
    if not card or card.user_id != user.id:
        return jsonify({'message': '讲解卡不存在'}), 404
    n = StudyNote(user_id=user.id, title=f"讲解卡·{card.topic}",
                  content=card.content, category='讲解卡',
                  tags=[card.knowledge_point.name] if card.knowledge_point else [],
                  source='explain')
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已转存为笔记', 'note': _note_to_dict(n, brief=True)})