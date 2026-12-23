# -*- coding: utf-8 -*-
"""agent 域长期画像（v8.6 升级批①）：按条沉淀、去重、可删、可回溯来源。

为什么要拆掉「一整块 memory_json」：那块 JSON 有三个结构性缺陷——
1. **无法去重**：同一句「我想考研」聊十轮就叠十次，注入 prompt 的画像越来越长；
2. **无法逐条删**：用户发现 Agent 记错了一条，只能把整块清空（连对的也丢掉）；
3. **无法回溯**：说不清这条是用户手填的，还是哪一轮对话里模型听出来的。
拆成 `agent_memory_item` 行之后，这三件事各是一条 SQL。

抽取口径刻意**只用规则、不出模型**：记忆写错比不写更坏（用户会当真），而模型
抽取需要额外外呼（成本 + 抖动 + 幻觉），本批先交付「可解释、可关掉、可手改」
的闭环。规则命中面收在第一人称显式陈述上（「我的目标是…」「我不擅长…」
「记住…」），宁可漏记也不误记。

归属：本模块所有函数都假设入参 `agent` 已经是**本人的 active Agent**（
`store.get_profile` / `ensure_default_agent` 收口），不再自行鉴权——多一处
user_id 比对就多一处可以和 Agent 主人不一致的判断。
"""
import re

from database import db

from agent.models import (LEGACY_MEMORY_KEYS, MAX_MEMORY_PER_KIND, MEMORY_CONTENT_LIMIT,
                          MEMORY_FACT, MEMORY_GOAL, MEMORY_KINDS, MEMORY_KIND_NAMES,
                          MEMORY_PREFERENCE, MEMORY_SOURCES, MEMORY_SOURCE_AUTO,
                          MEMORY_WEAKNESS, AgentMemoryItem)

# 每轮对话最多沉淀两条：一轮塞五条多半是模型把整段话拆碎了，噪声大于信息
EXTRACT_MAX_PER_TURN = 2

# 「记住」类显式指令前缀（剥掉后才是要记的正事）
_CUE_RE = re.compile(r'^(?:请|麻烦)?(?:你)?(?:帮我)?(?:记住|记一下|记下来)[：:，,。\s]*')
# 句子切分：中文句读 + 换行
_SENT_SPLIT_RE = re.compile(r'[。！？!?；;\n]+')

_GOAL_MARKERS = ('我的目标是', '我目标是', '我计划', '我打算', '我想考', '我要考',
                 '我希望考', '我的方向是')
_WEAK_MARKERS = ('薄弱', '不擅长', '总是错', '老出错', '不太会', '不懂', '没掌握',
                 '掌握不好', '经常错')
_PREF_MARKERS = ('我喜欢', '我习惯', '我偏好', '不希望', '不要用', '别用',
                 '以后用', '以后不要', '我更喜欢')
_FACT_MARKERS = ('我的专业是', '我学的是', '我在读', '我是大', '我读的是')


def clean(content):
    """条目文本归一：折空白、去首尾、截到列宽上限。"""
    return re.sub(r'\s+', ' ', str(content or '')).strip()[:MEMORY_CONTENT_LIMIT]


def item_to_dict(m):
    return {'id': m.id, 'kind': m.kind,
            'kind_name': MEMORY_KIND_NAMES.get(m.kind, m.kind),
            'content': m.content, 'source': m.source,
            'conversation_id': m.source_conversation_id,
            'created_at': m.created_at.isoformat() if m.created_at else None,
            'updated_at': m.updated_at.isoformat() if m.updated_at else None}


def list_items(agent, kind=None):
    """某 Agent 的画像条目（旧 memory_json 先惰性导入，见 import_legacy）。

    v8.16 P1-3 修排序：此前按 `kind asc, id asc`（**最旧在前**），而 `_evict`
    超限时删的也是最旧——于是「保留最新 20 条、只注入最旧 3 条」，用户最近说的
    目标永远进不了提示词。改为每类内 `updated_at desc, id desc`，注入取前 3 条
    即最新 3 条。
    """
    import_legacy(agent)
    q = AgentMemoryItem.query.filter_by(agent_id=agent.id)
    if kind in MEMORY_KINDS:
        q = q.filter_by(kind=kind)
    rows = q.order_by(AgentMemoryItem.kind.asc(),
                      AgentMemoryItem.updated_at.desc(),
                      AgentMemoryItem.id.desc()).all()
    return [item_to_dict(m) for m in rows]


def summary(agent):
    """画像摘要（context.build_snapshot 与 profile_to_dict 共用这一份口径）。

    键名沿用旧 memory_json 的 goals/preferences/weaknesses（前端与 context 都
    按它读），另补 facts。返回纯字符串数组，空类给空数组而不是缺键。
    """
    out = {'goals': [], 'preferences': [], 'weaknesses': [], 'facts': []}
    bucket = {MEMORY_GOAL: 'goals', MEMORY_PREFERENCE: 'preferences',
              MEMORY_WEAKNESS: 'weaknesses', MEMORY_FACT: 'facts'}
    for m in list_items(agent):
        out[bucket.get(m['kind'], 'facts')].append(m['content'])
    return out


def counts_by_kind(agent):
    rows = (db.session.query(AgentMemoryItem.kind, db.func.count(AgentMemoryItem.id))
            .filter(AgentMemoryItem.agent_id == agent.id)
            .group_by(AgentMemoryItem.kind).all())
    return {k: n for k, n in rows}


def _evict(agent, kind):
    """超上限时删最旧的（记忆条目没有留存价值，硬删即可，不同于暂存区软删）。"""
    rows = (AgentMemoryItem.query.filter_by(agent_id=agent.id, kind=kind)
            .order_by(AgentMemoryItem.id.desc()).all())
    for m in rows[MAX_MEMORY_PER_KIND:]:
        db.session.delete(m)
    return max(len(rows) - MAX_MEMORY_PER_KIND, 0)


def add_item(agent, kind, content, source='manual', conversation_id=None):
    """写一条画像。返回 (item, err)——重复不报错，返回已存在那条（幂等）。"""
    kind = str(kind or '').strip()
    if kind not in MEMORY_KINDS:
        return None, '未知的画像类型'
    text = clean(content)
    if len(text) < 2:
        return None, '画像内容太短'
    exist = AgentMemoryItem.query.filter_by(agent_id=agent.id, kind=kind,
                                            content=text).first()
    if exist is not None:
        return exist, None
    m = AgentMemoryItem(agent_id=agent.id, kind=kind, content=text,
                        source=(source if source in MEMORY_SOURCES else 'manual'),
                        source_conversation_id=conversation_id)
    db.session.add(m)
    db.session.flush()
    _evict(agent, kind)
    db.session.commit()
    return m, None


def remove_item(agent, item_id):
    m = AgentMemoryItem.query.filter_by(id=item_id, agent_id=agent.id).first()
    if m is None:
        return None, '画像条目不存在'
    db.session.delete(m)
    db.session.commit()
    return m, None


def update_item(agent, item_id, content=None, kind=None):
    """改一条画像（v8.16 P1-3 的逐条编辑）。

    与 `add_item` 的去重口径一致：改完若与同类另一条同文，直接报错而不是让唯一
    约束在 commit 时炸成 500。`kind` 也允许改（用户把「薄弱点」误放进「偏好」）。
    """
    from utils.timeutil import utcnow
    m = AgentMemoryItem.query.filter_by(id=item_id, agent_id=agent.id).first()
    if m is None:
        return None, '画像条目不存在'
    new_kind = m.kind
    if kind is not None:
        if kind not in MEMORY_KINDS:
            return None, '未知的画像类型'
        new_kind = kind
    new_text = m.content
    if content is not None:
        new_text = clean(content)
        if len(new_text) < 2:
            return None, '画像内容太短'
    dup = (AgentMemoryItem.query
           .filter(AgentMemoryItem.agent_id == agent.id,
                   AgentMemoryItem.kind == new_kind,
                   AgentMemoryItem.content == new_text,
                   AgentMemoryItem.id != m.id).first())
    if dup is not None:
        return None, '已存在同样的画像条目'
    m.kind = new_kind
    m.content = new_text
    m.updated_at = utcnow()
    db.session.commit()
    return m, None


def sync_kind(agent, kind, values, source='manual'):
    """把某一类的条目同步成 values（用户手填的整类覆盖）。

    语义只覆盖**这一类**：用户在面板里改目标不该把薄弱点一起清掉，所以从不整块
    替换，只逐类替换（这正是旧 memory_json 整块覆盖的问题）。
    """
    if kind not in MEMORY_KINDS:
        return 0
    wanted = []
    for v in (values or [])[:MAX_MEMORY_PER_KIND]:
        t = clean(v)
        if len(t) >= 2 and t not in wanted:
            wanted.append(t)
    if not wanted:
        # 传空数组 = 用户明确清空这一类
        for m in AgentMemoryItem.query.filter_by(agent_id=agent.id, kind=kind).all():
            db.session.delete(m)
        return 0
    existing = {m.content: m for m in
                AgentMemoryItem.query.filter_by(agent_id=agent.id, kind=kind).all()}
    for content in wanted:
        m = existing.pop(content, None)
        if m is None:
            db.session.add(AgentMemoryItem(agent_id=agent.id, kind=kind, content=content,
                                           source=source))
        # 已存在的条目不动 source：用户在面板里点保存，不该把「对话沉淀」
        # 改写成「手动填写」——来源是审计信息，不是可随意覆盖的属性
    for stale in existing.values():           # 用户删掉的那些真的删
        db.session.delete(stale)
    return len(wanted)


def import_legacy(agent):
    """旧 `memory_json` → 按条表的一次性导入（存量用户的平滑过渡）。

    只在「表里一条都没有 + 旧 JSON 非空」时执行，跑过一次就不再扫；不删旧列
    （SQLite 删列要整表重建，收益不抵风险），也不反向回写——真源从此只有表。
    """
    if not agent.memory_json:
        return 0
    n = AgentMemoryItem.query.filter_by(agent_id=agent.id).count()
    if n:
        return 0
    added = 0
    for key, kind in LEGACY_MEMORY_KEYS.items():
        vals = agent.memory_json.get(key) if isinstance(agent.memory_json, dict) else None
        for v in (vals or [])[:MAX_MEMORY_PER_KIND]:
            text = clean(v)
            if len(text) >= 2:
                db.session.add(AgentMemoryItem(agent_id=agent.id, kind=kind,
                                               content=text, source='manual'))
                added += 1
    if added:
        db.session.commit()
    return added


def extract_from_chat(agent, user_text, conversation_id=None):
    """从**用户这句话**里按规则沉淀画像（不看模型回复：模型复述不算用户事实）。

    返回写入的条目 dict 列表（已存在的跳过）。宁可漏记也不误记：只有带显式
    第一人称标记的句子才入档，一句一轮最多两条。
    """
    text = str(user_text or '')
    if not text.strip():
        return []
    out = []
    for raw in _SENT_SPLIT_RE.split(text):
        if len(out) >= EXTRACT_MAX_PER_TURN:
            break
        sent = raw.strip()
        if len(sent) < 4:
            continue
        cue = bool(_CUE_RE.match(sent))
        body = _CUE_RE.sub('', sent).strip() if cue else sent
        kind = _classify(body, cue)
        if kind is None or len(body) < 4:
            continue
        text = clean(body)
        # 先查重再写：add_item 对已存在的行会「幂等返回旧行」，那是写路径的口径；
        # 抽取路径要的是「本轮真的新增了什么」，所以这里自己先判一次
        if AgentMemoryItem.query.filter_by(agent_id=agent.id, kind=kind,
                                           content=text).first() is not None:
            continue
        m, err = add_item(agent, kind, body, source='chat',
                          conversation_id=conversation_id)
        if err is None and m is not None:
            out.append(item_to_dict(m))
    return out


def _classify(sent, cue):
    """句子 → 记忆类型；返回 None 表示不入档。cue=句首有「记住」类显式指令。"""
    if any(k in sent for k in _GOAL_MARKERS):
        return MEMORY_GOAL
    if any(k in sent for k in _WEAK_MARKERS):
        return MEMORY_WEAKNESS
    if any(k in sent for k in _PREF_MARKERS):
        return MEMORY_PREFERENCE
    if any(k in sent for k in _FACT_MARKERS):
        return MEMORY_FACT
    # 没有具体标记时，只有用户明说「记住…」才按偏好收下
    return MEMORY_PREFERENCE if cue else None


def last_updated(agent):
    """画像最近更新时间（前端面板显示「随对话沉淀于…」用）。"""
    from sqlalchemy import func
    v = (db.session.query(func.max(AgentMemoryItem.updated_at))
         .filter(AgentMemoryItem.agent_id == agent.id).scalar())
    return v


# 画像互通（v8.9）：用户已有的学习数据是 Agent 天然该知道的事，此前要用户在新
# Agent 面板里手打一遍。这里只读两张表、只在新 Agent 建成时跑一次，写进去的条目
# 标 source=auto，用户仍可在面板里逐条删——自动同步不等于替用户锁定画像。
SYNC_PLAN_LIMIT = 2          # 活跃计划最多带 2 条，多了会把「目标」类挤满
SYNC_WEAKNESS_LIMIT = 3      # 掌握度最低的三个知识点
SYNC_WEAKNESS_MAX_LEVEL = 60  # 掌握度 ≥60 不算薄弱，不进画像


def sync_from_records(user, agent):
    """把用户既有的学习计划与掌握度写进新 Agent 的画像，返回写入条目数。

    只增不删：这里不做「以库为准覆盖画像」——用户手填/对话沉淀的条目优先级更高，
    同步只补空缺（`add_item` 对同文幂等）。
    """
    from database.models import KnowledgeMastery, StudyPlan
    from utils.logger import logger
    added = 0
    try:
        plans = (StudyPlan.query.filter_by(user_id=user.id, status='active')
                 .order_by(StudyPlan.id.desc()).limit(SYNC_PLAN_LIMIT).all())
        for p in plans:
            if not (p.title or '').strip():
                continue
            m, err = add_item(agent, MEMORY_GOAL, '在学计划：%s' % p.title,
                              source=MEMORY_SOURCE_AUTO)
            if err is None and m is not None:
                added += 1
        rows = (KnowledgeMastery.query.filter_by(user_id=user.id)
                .order_by(KnowledgeMastery.level.asc())
                .limit(SYNC_WEAKNESS_LIMIT).all())
        for r in rows:
            if (r.level or 0) >= SYNC_WEAKNESS_MAX_LEVEL:
                continue
            name = ((getattr(r.knowledge_point, 'name', '') or '').strip()
                    if r.knowledge_point is not None else '')
            if not name:
                continue
            m, err = add_item(agent, MEMORY_WEAKNESS, '掌握度偏低：%s' % name,
                              source=MEMORY_SOURCE_AUTO)
            if err is None and m is not None:
                added += 1
    except Exception:                      # 画像同步失败不得挡住「建 Agent」本身
        db.session.rollback()
        logger.exception('Agent 画像同步既有学习数据失败 agent=%s', getattr(agent, 'id', None))
        return 0
    return added


__all__ = ['add_item', 'clean', 'counts_by_kind', 'extract_from_chat',
           'import_legacy', 'item_to_dict', 'last_updated', 'list_items',
           'remove_item', 'summary', 'sync_from_records', 'sync_kind', 'update_item']
