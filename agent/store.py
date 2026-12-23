# -*- coding: utf-8 -*-
"""agent 域服务层：Agent 配备、暂存区读写、导入资料空间

本文件是 agent 域唯一直接写库的地方（routes.py 只做参数校验与响应口径）。三件事
在这里而不是路由里，是有原因的：批②（对话中顺手落 artifact）、批③（一键生成）与
批④（导出）都要复用同一套归属校验和幂等口径，散到路由里就会长出三份。
"""
from database import db
from database.models import (AiChatConversation, AiChatMessage, DailyTask,
                             StudyMaterial)
from sqlalchemy.exc import IntegrityError
from utils.timeutil import iso_local, local_today, utcnow

from agent.models import (ARTIFACT_CONTENT_LIMIT, ARTIFACT_EXTRA_KINDS, ARTIFACT_KIND_EXTRA_NAMES,
                          ARTIFACT_ORIGINS, ARTIFACT_STATUSES, GEN_ACTIVE, GEN_CANCELLED,
                          GEN_DONE, GEN_FAILED, GEN_MAX_ATTEMPTS, GEN_PENDING, GEN_RUNNING,
                          AgentArtifact, AgentGenJob, AgentMemoryItem,
                          AgentProfile, AgentSuggestFeedback, DRAFT, DEFAULT_AGENT_NAME,
                          DISCARDED, IMPORTED, MAX_AGENTS_PER_USER, MAX_DRAFT_PER_USER,
                          MEMORY_PAYLOAD_KEYS, SCOPE_LEARNING, SCOPE_TEACHING,
                          SUGGEST_ADOPTABLE, SUGGEST_EXCLUDE_LIMIT,
                          SUGGEST_FEEDBACK_ADOPTED, SUGGEST_FEEDBACK_USELESS,
                          SUGGEST_SIGNATURE_LIMIT, SUGGEST_TITLE_LIMIT)

# 会话来源标记：agent 会话在 `ai_chat_conversation.context` 里写 `agent#<id>`
# （不放归属列，拍板⑦ 同表同语义）。历史列表/详情一律按这个前缀收口，
# 免得把用户在「AI 学习助手」里的会话混进 Agent 的历史抽屉。
AGENT_CONTEXT_PREFIX = 'agent#'
CONVERSATION_TITLE_LIMIT = 100      # 与 AiChatConversation.title 的 String(100) 对齐
CONVERSATION_PAGE_LIMIT = 50


def _importable(kind):
    """该形态能否直接进资料库。

    真源只有一个：`ai_service.services.MATERIAL_TEMPLATES` 的键（+ 资料库自己的
    `manual`）。本函数故意不再列一份元组，免得像 v7.45 之前那样长出第三份形态名表。
    """
    from ai_service import MATERIAL_TEMPLATES
    return kind in MATERIAL_TEMPLATES or kind == 'manual'


def artifact_kind_name(kind):
    """形态码 → 中文名：先查资料库单源表，再查 Agent 独有的 advice/report 两档。

    资料库那六个名字的真源是 `ai_service.services.material_kind_name`（v7.45 起
    全仓单源，前端不再内置短名表），本函数只在它兜底成「学习文档」之前补上 Agent
    独有档，不改既有形态的任何叫法。
    """
    if kind in ARTIFACT_KIND_EXTRA_NAMES:
        return ARTIFACT_KIND_EXTRA_NAMES[kind]
    from ai_service import material_kind_name
    return material_kind_name(kind)


def profile_to_dict(p, counts=None):
    """Agent 概要。counts 传 {agent_id: draft 数} 以免列表页 N+1。

    `memory` 已改为按条表（agent_memory_item）的实时摘要：旧 memory_json 由
    `memory.import_legacy` 惰性导入后不再被写，这里返回的才是用户眼前那份画像。
    """
    from agent.memory import summary
    return {'id': p.id, 'name': p.name, 'persona': p.persona or '',
            'scope': p.scope, 'is_default': bool(p.is_default),
            'status': p.status,
            # v8.16 P1-3：前端面板要能显示/切换「随对话自动沉淀」开关
            'memory_enabled': bool(getattr(p, 'memory_enabled', True)),
            'draft_count': (counts or {}).get(p.id, 0),
            'memory': summary(p),
            'created_at': iso_local(p.created_at), 'updated_at': iso_local(p.updated_at)}


def artifact_to_dict(a, with_content=False, generating=False):
    d = {'id': a.id, 'agent_id': a.agent_id, 'kind': a.kind,
         'kind_name': artifact_kind_name(a.kind), 'title': a.title,
         'origin': a.origin, 'status': a.status,
         'conversation_id': a.conversation_id, 'material_id': a.material_id,
         'error': a.error, 'content_len': len(a.content or ''),
         # v8.17 P1-4：受理即落的占位产物，正文还没回填。前端据此显示「生成中」并
         # 挡住「存入资料空间」（空稿入库只会造出一份空资料）
         'generating': bool(generating),
         'created_at': iso_local(a.created_at), 'updated_at': iso_local(a.updated_at)}
    if with_content:
        d['content'] = a.content or ''
    return d


def _active_default(user):
    """本人 active Agent 里的首选：默认优先，其次 id 最小。"""
    return (AgentProfile.query.filter_by(user_id=user.id, status='active')
            .order_by(AgentProfile.is_default.desc(), AgentProfile.id.asc())
            .first())


def _default_name(user):
    """惰性建默认 Agent 时的名字：优先「学习助手」，被占（含停用行）就加序号。

    名称唯一覆盖全部行，所以「用户把默认那个停用了」之后原名仍被占着——此时若
    硬用原名插入会撞唯一约束，把「打开工作台」变成 500。改名是这里唯一不制造
    脏数据的解法（不去动停用行、也不删用户的 Agent）。
    """
    taken = {row[0] for row in
             db.session.query(AgentProfile.name).filter_by(user_id=user.id).all()}
    if DEFAULT_AGENT_NAME not in taken:
        return DEFAULT_AGENT_NAME
    for i in range(2, 10):
        cand = '%s%d' % (DEFAULT_AGENT_NAME, i)
        if cand not in taken:
            return cand
    return '%s-%d' % (DEFAULT_AGENT_NAME, user.id)


def ensure_default_agent(user):
    """取本人默认 Agent，没有就建一个（「注册即配备」的落点）。

    放在读取路径而不是注册线里，有两个好处：存量用户不用回填迁移就自动有 Agent；
    注册接口（`api/auth_routes.py`）不必认识 agent 域，少一条跨域边。

    两条并发兜底（v8.10）：默认位有部分唯一索引（迁移 0066），两个请求同时「建
    默认」或同时「把首个 Agent 转正」时，后到的那次会撞 IntegrityError——回查
    现有行返回即可。把唯一约束的错误直接抛给「只是打开页面」的用户是最坏的
    处理方式。
    """
    agent = _active_default(user)
    if agent is not None:
        if not agent.is_default:
            # 首个 Agent 顺手转正：没有任何行被标成默认时，前端「我的 Agent」会空
            agent.is_default = True
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                agent = _active_default(user) or agent
        return agent
    agent = AgentProfile(user_id=user.id, name=_default_name(user),
                         scope=(SCOPE_TEACHING if user.is_teacher() else SCOPE_LEARNING),
                         is_default=True, status='active')
    db.session.add(agent)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        agent = _active_default(user)
        if agent is None:
            raise
        return agent
    _sync_records(user, agent)
    return agent


def list_profiles(user, include_disabled=False):
    """本人 Agent 列表 + 各自 draft 计数。

    `include_disabled=True` 时才带停用行（v8.10）：默认口径是「工作台里能用的」，
    而「恢复停用」入口需要先看得见停用行，故由调用方显式要。
    """
    ensure_default_agent(user)
    q = AgentProfile.query.filter_by(user_id=user.id)
    if not include_disabled:
        q = q.filter_by(status='active')
    items = (q.order_by(AgentProfile.status.asc(), AgentProfile.is_default.desc(),
                        AgentProfile.id.asc()).all())
    counts = {}
    for a in items:
        counts[a.id] = AgentArtifact.query.filter_by(agent_id=a.id, status=DRAFT).count()
    return [profile_to_dict(a, counts) for a in items]


def create_profile(user, name, persona='', scope=None, sync_records=True):
    """新建 Agent。返回 (profile, error)——超限/重名/超长都走 error，不抛异常。

    `sync_records=False` 供「套用社区模板」用：模板自带画像快照，再叠一份用户
    既有学习数据会让两类来源混在同一份画像里，说不清哪条来自模板。
    """
    if name is not None and not isinstance(name, str):
        return None, 'Agent 名称格式不正确'
    name = (name or '').strip()
    if not name:
        return None, 'Agent 名称不能为空'
    # 与列宽 String(30) 对齐：静默截断会让用户以为存进去了完整名字，
    # 而 MySQL 非严格模式下超长是**真截断**，SQLite 不限——两端行为还不一致
    if len(name) > 30:
        return None, 'Agent 名称最多 30 个字符'
    exist = (AgentProfile.query.filter_by(user_id=user.id, status='active')
             .count())
    if exist >= MAX_AGENTS_PER_USER:
        return None, '最多配备 %d 个 Agent' % MAX_AGENTS_PER_USER
    dup = AgentProfile.query.filter_by(user_id=user.id, name=name).first()
    if dup is not None:
        return None, ('名称「%s」已被占用（含已停用的 Agent）' % name)
    if scope not in (SCOPE_LEARNING, SCOPE_TEACHING, 'custom'):
        scope = SCOPE_TEACHING if user.is_teacher() else SCOPE_LEARNING
    agent = AgentProfile(user_id=user.id, name=name, persona=(persona or '')[:2000],
                         scope=scope, status='active',
                         is_default=not AgentProfile.query.filter_by(
                             user_id=user.id, status='active', is_default=True
                         ).first())
    db.session.add(agent)
    try:
        db.session.commit()
    except IntegrityError:
        # 并发下同名两条同时通过上面的 pre-check：唯一约束挡住后到的那条。
        # 回查确认到底是重名还是默认位冲突，按业务 error 回传（不把 500 抛给用户，
        # 也不静默加个后缀改名）
        db.session.rollback()
        dup = AgentProfile.query.filter_by(user_id=user.id, name=name).first()
        if dup is not None:
            return None, '名称「%s」已被占用（含已停用的 Agent）' % name
        return None, 'Agent 创建失败，请重试'
    if sync_records:
        _sync_records(user, agent)
    return agent, None


def _sync_records(user, agent):
    """建 Agent 后补一次「用户既有学习数据 → 画像」同步（v8.9 画像互通）。"""
    from agent.memory import sync_from_records
    n = sync_from_records(user, agent)
    if n:
        agent.updated_at = utcnow()
        db.session.commit()
    return n


def set_default_profile(user, aid):
    """把某个 Agent 设为默认（换设备/重登录仍选中同一个）。

    `is_default` 只是「读取路径的优先项」，不参与权限；把旧默认摘掉再置新的是
    两步合一——同一用户同时有两个默认时，`ensure_default_agent` 的排序会静默
    按 id 取第一个，用户看到的「默认」和实际生效的就分家了。
    """
    agent = get_profile(user, aid)
    if agent is None:
        return None, 'Agent 不存在'
    (AgentProfile.query
     .filter(AgentProfile.user_id == user.id,
             AgentProfile.is_default.is_(True),
             AgentProfile.id != aid)
     .update({'is_default': False}, synchronize_session=False))
    agent.is_default = True
    agent.updated_at = utcnow()
    db.session.commit()
    return agent, None


def get_profile(user, aid):
    return AgentProfile.query.filter_by(id=aid, user_id=user.id,
                                        status='active').first()


def update_profile(user, aid, name=None, persona=None, scope=None, memory=None,
                   memory_enabled=None):
    """改 Agent：`memory` 按类增量同步（不是整块覆盖，见 memory.sync_kind）。

    入参校验口径与 create_profile 一致：非字符串一律 400、名称超 30 字 400。
    旧前端仍传 {goals: [...]}，这里把三类键各映射成对应 kind 逐类覆盖。

    v8.16 P1-3：`memory_enabled` 是画像自动抽取开关（None = 不改）。
    """
    from agent.memory import sync_kind
    agent = get_profile(user, aid)
    if agent is None:
        return None, 'Agent 不存在'
    if name is not None:
        if not isinstance(name, str):
            return None, 'Agent 名称格式不正确'
        name = name.strip()
        if not name:
            return None, 'Agent 名称不能为空'
        if len(name) > 30:
            return None, 'Agent 名称最多 30 个字符'
        if name != agent.name:
            dup = AgentProfile.query.filter(AgentProfile.user_id == user.id,
                                            AgentProfile.name == name,
                                            AgentProfile.id != aid).first()
            if dup is not None:
                return None, '名称「%s」已被占用' % name
            agent.name = name
    if persona is not None:
        if not isinstance(persona, str):
            return None, '人设格式不正确'
        agent.persona = persona[:2000]
    if scope in (SCOPE_LEARNING, SCOPE_TEACHING, 'custom'):
        agent.scope = scope
    if memory_enabled is not None:
        agent.memory_enabled = bool(memory_enabled)
    if isinstance(memory, dict):
        for key, kind in MEMORY_PAYLOAD_KEYS.items():
            if key in memory:
                vals = memory.get(key)
                if vals is None:
                    continue
                if not isinstance(vals, list):
                    return None, '画像条目应为字符串数组'
                sync_kind(agent, kind, [str(v) for v in vals if str(v).strip()])
    agent.updated_at = utcnow()
    db.session.commit()
    return agent, None


def disable_profile(user, aid):
    """软删：置 disabled，不动产物（历史产物的归因要留着）。

    若停掉的正是默认 Agent，把剩下的第一个顶上来——否则下次读取会走「无默认」
    分支，前端「我的 Agent」会短暂空掉。两步之间必须显式 flush：`uq_agent_default_active`
    是部分唯一索引，若 SQLAlchemy 把「新人转正」排在「旧人摘牌」之前，PG 会当场
    报唯一冲突（v8.10 实测）。
    """
    agent = get_profile(user, aid)
    if agent is None:
        return None, 'Agent 不存在'
    active = (AgentProfile.query
              .filter(AgentProfile.user_id == user.id, AgentProfile.status == 'active',
                      AgentProfile.id != aid).order_by(AgentProfile.id.asc()).all())
    agent.status = 'disabled'
    agent.is_default = False
    db.session.flush()
    if active:
        active[0].is_default = True
    db.session.commit()
    return agent, None


def restore_profile(user, aid):
    """恢复一个停用的 Agent（v8.10）。返回 (agent, error)。

    名称唯一约束是「全表含停用」的（见 models 里的取舍说明），所以停用行一直占着
    自己的名字。这里的语义是「原样接回来」：名称冲突意味着用户已经用这个名字建了
    别的 Agent，那就如实回 error 让用户自己决定，不替它改名；名额满也一样
    （`MAX_AGENTS_PER_USER` 数的是 active）。
    """
    agent = AgentProfile.query.filter_by(id=aid, user_id=user.id).first()
    if agent is None:
        return None, 'Agent 不存在'
    if agent.status == 'active':
        return agent, None
    exist = AgentProfile.query.filter_by(user_id=user.id, status='active').count()
    if exist >= MAX_AGENTS_PER_USER:
        return None, '最多配备 %d 个 Agent，请先停用一个再恢复' % MAX_AGENTS_PER_USER
    dup = AgentProfile.query.filter_by(user_id=user.id, name=agent.name,
                                       status='active').first()
    if dup is not None:
        return None, '名称「%s」已被占用，请先改掉现有 Agent 的名字' % agent.name
    agent.status = 'active'
    # 恢复不等于抢默认：只有当前一个默认都没有时才顶上
    agent.is_default = not AgentProfile.query.filter_by(
        user_id=user.id, status='active', is_default=True).first()
    agent.updated_at = utcnow()
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None, '名称「%s」已被占用' % agent.name
    return agent, None


def list_artifacts(user, status=DRAFT, kind=None, agent_id=None, limit=50):
    """暂存区列表。默认只看 draft——「已导入」的正文已经在资料库里了，混在一起看
    会让用户以为资料库少了一半东西。status='all' 看全部。

    limit 一律夹到 1..200：`?limit=-1` 在 SQLite 是「不限」而 PG 会直接报错，
    把方言差异挡在入口，别让它变成「换个数据库就 500」。
    """
    q = AgentArtifact.query.filter_by(user_id=user.id)
    if status and status != 'all':
        if status not in ARTIFACT_STATUSES:
            status = DRAFT
        q = q.filter(AgentArtifact.status == status)
    if kind:
        q = q.filter(AgentArtifact.kind == kind)
    if agent_id:
        q = q.filter(AgentArtifact.agent_id == agent_id)
    try:
        n = int(limit if limit is not None else 50)
    except (TypeError, ValueError):
        n = 50
    n = max(1, min(n, 200))
    items = q.order_by(AgentArtifact.updated_at.desc()).limit(n).all()
    gen = active_gen_artifact_ids([a.id for a in items])
    return [artifact_to_dict(a, generating=a.id in gen) for a in items]


def get_artifact(user, aid):
    """本人产物（含 discarded，供回收站查看；他人的统一按不存在处理，不暴露存在性）"""
    return AgentArtifact.query.filter_by(id=aid, user_id=user.id).first()


def _trim_drafts(user):
    """draft 超上限时按最旧先转 discarded。

    不做硬删：正文删了就没法回溯「Agent 当时说了什么」，而这类内容出问题时要能查。
    """
    n = AgentArtifact.query.filter_by(user_id=user.id, status=DRAFT).count()
    if n <= MAX_DRAFT_PER_USER:
        return 0
    overflow = (AgentArtifact.query
                .filter_by(user_id=user.id, status=DRAFT)
                .order_by(AgentArtifact.updated_at.asc(), AgentArtifact.id.asc())
                .limit(n - MAX_DRAFT_PER_USER).all())
    for a in overflow:
        a.status = DISCARDED
    return len(overflow)


def save_artifact(user, kind, title, content, agent=None, origin='oneshot',
                  conversation_id=None, error=None):
    """写一份暂存产物（生成/手改都走这里）。返回 AgentArtifact。

    溢出转 discarded 的条数挂在返回值实例的 `trimmed` 属性上（不是列），
    供路由/编排层如实回传「这次有 N 份旧草稿被挤出」「文案不再静默」。
    """
    from ai_service import MATERIAL_TEMPLATES          # 域公开面，形态真源
    agent = agent or ensure_default_agent(user)
    if kind not in MATERIAL_TEMPLATES and kind not in ARTIFACT_EXTRA_KINDS:
        kind = 'advice'
    if origin not in ARTIFACT_ORIGINS:
        origin = 'oneshot'
    a = AgentArtifact(agent_id=agent.id, user_id=user.id, kind=kind,
                      title=(title or artifact_kind_name(kind))[:200],
                      content=(content or '')[:ARTIFACT_CONTENT_LIMIT],
                      origin=origin, conversation_id=conversation_id,
                      status=DRAFT, error=(error or '')[:200] or None)
    db.session.add(a)
    db.session.flush()
    a.trimmed = _trim_drafts(user)
    db.session.commit()
    return a


def update_artifact(user, aid, title=None, content=None, kind=None):
    a = get_artifact(user, aid)
    if a is None:
        return None, '产物不存在'
    if a.status == IMPORTED:
        return None, '已存入资料空间的内容请到资料库编辑'
    if artifact_generating(a.id):
        return None, '产物还在生成中，请稍后再改'
    from ai_service import MATERIAL_TEMPLATES
    if title is not None:
        title = title.strip()[:200]
        if not title:
            return None, '标题不能为空'
        a.title = title
    if content is not None:
        a.content = (content or '')[:ARTIFACT_CONTENT_LIMIT]
        a.origin = 'manual'            # 用户改过就不再算 AI 原文
    if kind is not None and (kind in MATERIAL_TEMPLATES
                             or kind in ARTIFACT_EXTRA_KINDS):
        a.kind = kind
    a.updated_at = utcnow()
    db.session.commit()
    return a, None


def discard_artifact(user, aid):
    """丢弃（软删）。已导入的不动资料库里那份——「删暂存」不该连带删掉已入库资产。

    v8.17 P1-4：产物还在生成中时，丢弃同时把作业置为 cancelled（否则队列跑完会
    往一份已丢弃的产物里回填正文，「消失的草稿又自己回来了」）。
    """
    a = get_artifact(user, aid)
    if a is None:
        return None, '产物不存在'
    a.status = DISCARDED
    a.updated_at = utcnow()
    _cancel_jobs_of_artifact(a.id, '已取消')
    db.session.commit()
    return a, None


def import_to_material(user, aid, folder_id=None, subject=None, difficulty=None):
    """存入资料空间：写 study_material 并回填 material_id（幂等）。

    三条硬口径：
    1. **重复导入返旧行**——`material_id` 非空直接返回，不再造第二份（v7.18 那条
       「同任务同形态堆出两份、旧骨架挡视线」的教训）；
    2. **形态映射**——Agent 独有的 advice/report 不在资料表 CHECK 白名单内，落库转
       `manual`，暂存区仍保留原 kind（两处语义不同，不为统一去改 CHECK）；
    3. **归属只认 user_id**——folder 必须也是本人的，否则丢掉 folder_id（与
       api/learning/materials.py 手写入库同一做法）。
    """
    a = get_artifact(user, aid)
    if a is None:
        return None, '产物不存在'
    # v8.17 P1-4：占位产物正文为空（生成中/生成失败），空稿入库只会在资料库里
    # 造出一份打不开的「无正文资料」
    if not (a.content or '').strip():
        return None, '产物还没有正文（生成中或生成失败），暂时不能存入资料空间'
    if a.material_id:
        m = db.session.get(StudyMaterial, a.material_id)
        if m is not None and m.status == 'active':
            return m, None
    from database.models import StudyFolder
    if folder_id:
        folder = db.session.get(StudyFolder, folder_id)
        if not folder or folder.user_id != user.id:
            folder_id = None
    m = StudyMaterial(user_id=user.id, folder_id=folder_id,
                      kind=a.kind if _importable(a.kind) else 'manual',
                      title=a.title[:200], content=(a.content or '')[:30000],
                      subject=(subject or '')[:50] or None,
                      difficulty=(difficulty or '')[:20] or None,
                      source='ai')
    db.session.add(m)
    db.session.flush()
    a.material_id = m.id
    a.status = IMPORTED
    a.updated_at = utcnow()
    db.session.commit()
    return m, None


# ── 生成作业队列（v8.17 P1-4）─────────────────────────────────────
# 写库只在本文件：编排（agent/queue.py）负责线程与调用顺序，状态迁移全在这里。
# 抢占用「按状态条件 UPDATE」而不是读改写：多 worker / 重复投递时只有一个能把行
# 翻到 running（material_queue 的同款做法，SQLite 与 PG 行为一致，无需锁表）。
def active_gen_artifact_ids(aids):
    """批量判「生成中」：一次查询收口，列表页不必逐条查作业表。"""
    ids = [x for x in (aids or []) if x is not None]
    if not ids:
        return set()
    rows = db.session.query(AgentGenJob.artifact_id).filter(
        AgentGenJob.artifact_id.in_(ids),
        AgentGenJob.status.in_(GEN_ACTIVE)).all()
    return {r[0] for r in rows if r[0] is not None}


def artifact_generating(aid):
    """该产物是否还在生成中（存在 pending/running 的作业）。"""
    return bool(active_gen_artifact_ids([aid]))


def create_gen_job(user, agent, kind, topic, subject=None, difficulty=None,
                   conversation_id=None, title=None, origin='oneshot'):
    """受理一次生成：先落「生成中」占位产物，再落作业行。返回 (job, artifact)。

    占位先落是 P0-3 的要害：即便请求在前端超时被掐断，用户刷新暂存区也能看到
    「这一份在生成」，而不是过一会儿凭空冒出一份稿。
    """
    a = save_artifact(user, kind, title or topic or artifact_kind_name(kind), '',
                      agent=agent, origin=origin, conversation_id=conversation_id)
    job = AgentGenJob(user_id=user.id, agent_id=agent.id, artifact_id=a.id,
                      kind=kind, topic=(topic or '')[:500],
                      subject=(subject or '')[:50] or None,
                      difficulty=(difficulty or '')[:20] or None,
                      conversation_id=conversation_id, status=GEN_PENDING)
    db.session.add(job)
    db.session.commit()
    return job, a


def get_gen_job(user, jid):
    """本人的作业（他人的一律视同不存在，不暴露存在性）。"""
    return AgentGenJob.query.filter_by(id=jid, user_id=user.id).first()


def get_gen_job_by_id(jid):
    """队列内部用：只按 id 取（调用方已按 id 抢占，不再二跳归属）。"""
    return db.session.get(AgentGenJob, jid)


def claim_gen_job(jid):
    """原子抢占：仅当仍处于 pending 时翻成 running，返回是否抢到。"""
    n = db.session.query(AgentGenJob).filter(
        AgentGenJob.id == jid, AgentGenJob.status == GEN_PENDING).update(
        {AgentGenJob.status: GEN_RUNNING}, synchronize_session=False)
    db.session.commit()
    return bool(n)


def reset_running_gen_jobs():
    """轮次开头复位残留 running（上次崩溃/重启遗留），返回复位条数。"""
    n = db.session.query(AgentGenJob).filter(
        AgentGenJob.status == GEN_RUNNING).update(
        {AgentGenJob.status: GEN_PENDING}, synchronize_session=False)
    db.session.commit()
    return n


def pending_gen_job_ids(limit):
    return [r[0] for r in db.session.query(AgentGenJob.id).filter(
        AgentGenJob.status == GEN_PENDING).order_by(
        AgentGenJob.id).limit(limit).all()]


def hold_gen_job(job, reason):
    """额度不足留队：不计 attempts，次日额度惰性重置后由轮询自动续跑。"""
    job.status = GEN_PENDING
    job.error = (reason or '')[:200]
    db.session.commit()


def finish_gen_job(job, title, content, note=None):
    """作业成功：正文回填占位产物，顺带抹掉「生成中」痕迹。"""
    a = db.session.get(AgentArtifact, job.artifact_id) if job.artifact_id else None
    if a is not None:
        a.title = ((title or a.title) or '未命名产物')[:200]
        a.content = (content or '')[:ARTIFACT_CONTENT_LIMIT]
        a.error = (note or '')[:200] or None
        a.updated_at = utcnow()
    job.status = GEN_DONE
    job.error = (note or '')[:200] or None
    job.updated_at = utcnow()
    db.session.commit()
    return a


def fail_gen_job(job, reason):
    """失败回炉：attempts+1，未超限回 pending 重试，超限置 failed 终态。

    产物一侧同步写一句可读的 error（`generating` 随作业状态消失）：用户能在暂存区
    看到「这份为什么是空的」，而不是一份永远空白的草稿。
    """
    job.attempts = (job.attempts or 0) + 1
    job.error = (reason or '')[:200]
    job.status = GEN_FAILED if job.attempts >= GEN_MAX_ATTEMPTS else GEN_PENDING
    a = db.session.get(AgentArtifact, job.artifact_id) if job.artifact_id else None
    if a is not None:
        a.error = ('生成失败，可重试' if job.status == GEN_FAILED
                   else '生成中断，正在重试')[:200]
        a.updated_at = utcnow()
    db.session.commit()
    return job.status


def _cancel_jobs_of_artifact(aid, reason):
    """把某产物的在飞作业置 cancelled（产物被丢弃时调用；不单独提交）。"""
    for job in AgentGenJob.query.filter(AgentGenJob.artifact_id == aid,
                                        AgentGenJob.status.in_(GEN_ACTIVE)).all():
        job.status = GEN_CANCELLED
        job.error = (reason or '')[:200]
        job.updated_at = utcnow()


def cancel_gen_job(user, jid):
    """取消作业：只允许取消**排队中**的（running 的模型调用无法中断）。

    真取消不了 running 是刻意的：杀线程只会留下半截调用与不完整的状态，模型回来
    后把结果丢掉既省不下外呼，也容易和额度扣费口径打架。完成后用户可在暂存区直接
    丢弃产物，语义更清楚。
    """
    job = get_gen_job(user, jid)
    if job is None:
        return None, '作业不存在'
    if job.status == GEN_RUNNING:
        return None, '正在生成中，暂时无法取消（完成后可丢弃产物）'
    if job.status != GEN_PENDING:
        return None, '作业已结束'
    job.status = GEN_CANCELLED
    job.error = '已取消'
    job.updated_at = utcnow()
    a = db.session.get(AgentArtifact, job.artifact_id) if job.artifact_id else None
    if a is not None:
        a.status = DISCARDED
        a.error = '已取消'
        a.updated_at = utcnow()
    db.session.commit()
    return job, None


def gen_job_to_dict(job, with_artifact=False):
    d = {'id': job.id, 'agent_id': job.agent_id, 'artifact_id': job.artifact_id,
         'kind': job.kind, 'kind_name': artifact_kind_name(job.kind),
         'topic': job.topic, 'status': job.status,
         'attempts': job.attempts or 0, 'error': job.error,
         'conversation_id': job.conversation_id,
         'created_at': iso_local(job.created_at),
         'updated_at': iso_local(job.updated_at)}
    if with_artifact:
        a = db.session.get(AgentArtifact, job.artifact_id) if job.artifact_id else None
        d['artifact'] = (artifact_to_dict(a, with_content=True,
                                         generating=job.status in GEN_ACTIVE)
                         if a is not None else None)
    return d


def search_materials(user, keyword=None, limit=5):
    """只读：本人资料空间里的资料（工具 `materials` 的查数口）。

    放在 store.py 而不是 tools.py，是为了保住门 20 的既有不变量——「StudyMaterial
    只许住在 store.py」。工具要查资料，就通过这里查，而不是在第二个文件里再摸一次
    资料表；将来谁想从工具里顺手写资料，也会先撞在这条边界上。
    """
    q = StudyMaterial.query.filter_by(user_id=user.id, status='active')
    kw = str(keyword or '').strip()[:40]
    if kw:
        q = q.filter(db.or_(StudyMaterial.title.contains(kw),
                            StudyMaterial.content.contains(kw)))
    try:
        n = int(limit if limit is not None else 5)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(n, 10))
    return [{'id': r.id, 'title': r.title, 'kind': r.kind,
             'content_len': len(r.content or '')}
            for r in q.order_by(StudyMaterial.updated_at.desc()).limit(n).all()]


# ── 会话历史（v8.6 升级批①）───────────────────────────────────────# 此前 `conversationId` 只活在前端内存里：刷新页面就开新会话，换 Agent 也丢，
# 而且没有任何历史入口。会话本身一直存在 ai_chat_conversation 里（对话落库的
# 时序没变），缺的只是「按 Agent 收口 + 可回看」的读取面。
#
# 归属口径两道：user_id 是本人的 + context 以 `agent#` 开头（AI 学习助手的会话
# 不属于任何一个 Agent，不该混进 Agent 的历史抽屉）。
def _agent_context(agent_id):
    return '%s%d' % (AGENT_CONTEXT_PREFIX, agent_id)


def conversation_to_dict(conv, msg_count=None, preview=None):
    return {'id': conv.id, 'title': conv.title, 'context': conv.context,
            'agent_id': _context_agent_id(conv.context),
            'message_count': msg_count, 'preview': preview,
            'created_at': iso_local(conv.created_at),
            'updated_at': iso_local(conv.updated_at)}


def _context_agent_id(context):
    """`agent#12` → 12；不是 Agent 会话或脏值 → None。"""
    s = str(context or '')
    if not s.startswith(AGENT_CONTEXT_PREFIX):
        return None
    try:
        return int(s[len(AGENT_CONTEXT_PREFIX):])
    except (TypeError, ValueError):
        return None


def _agent_conversations(user):
    return AiChatConversation.query.filter(
        AiChatConversation.user_id == user.id,
        AiChatConversation.context.like(AGENT_CONTEXT_PREFIX + '%'))


def conversation_agent_id(conv):
    """会话归属哪个 Agent（context 标记的解析口）。

    v8.10 起路由与 engine 用它做第二道归属校验：「本人的会话」还不够，还得是
    **当前这个 Agent 的**会话——否则换个 Agent 继续说话等于把 A 的人设套在
    B 的历史上，而用户看到的仍是自己的会话、不会报错。
    """
    return _context_agent_id(getattr(conv, 'context', None))


def list_conversations(user, agent_id=None, limit=30):
    """历史会话列表（按最近更新倒序）。带 agent_id 只看该 Agent 的。

    v8.10：不带 agent_id 时只列**active Agent** 的会话——Agent 停用/删掉后，
    它的会话点开就是 404（续聊会被 `_pick_agent` 挡掉），列在历史里只是死链。
    """
    q = _agent_conversations(user)
    if agent_id:
        q = q.filter(AiChatConversation.context == _agent_context(agent_id))
    else:
        ids = [row[0] for row in
               db.session.query(AgentProfile.id)
               .filter_by(user_id=user.id, status='active').all()]
        if not ids:
            return []
        q = q.filter(AiChatConversation.context.in_([_agent_context(i) for i in ids]))
    try:
        n = int(limit if limit is not None else 30)
    except (TypeError, ValueError):
        n = 30
    n = max(1, min(n, CONVERSATION_PAGE_LIMIT))
    rows = q.order_by(AiChatConversation.updated_at.desc()).limit(n).all()
    if not rows:
        return []
    # 消息条数与最后一句预览各一次聚合查询，避免逐条 lazy load（N+1）
    ids = [c.id for c in rows]
    counts = dict(db.session.query(AiChatMessage.conversation_id,
                                   db.func.count(AiChatMessage.id))
                  .filter(AiChatMessage.conversation_id.in_(ids))
                  .group_by(AiChatMessage.conversation_id).all())
    previews = {}
    last = (AiChatMessage.query.filter(AiChatMessage.conversation_id.in_(ids))
            .order_by(AiChatMessage.id.desc()).limit(len(ids) * 4).all())
    for m in last:
        if m.conversation_id not in previews and m.role == 'assistant':
            previews[m.conversation_id] = (m.content or '').replace('\n', ' ')[:80]
    return [conversation_to_dict(c, counts.get(c.id, 0), previews.get(c.id))
            for c in rows]


def get_conversation(user, cid):
    """本人的 Agent 会话；他人/非 Agent 会话一律 None（不暴露存在性）。"""
    conv = db.session.get(AiChatConversation, cid)
    if conv is None or conv.user_id != user.id:
        return None
    if _context_agent_id(conv.context) is None:
        return None
    return conv


def create_conversation(user, agent, title=None):
    """新建空会话（前端「新对话」）。标题留空用「新的对话」，首句再回填。"""
    text = (title or '').strip()[:CONVERSATION_TITLE_LIMIT] or '新的对话'
    conv = AiChatConversation(user_id=user.id, title=text,
                              context=_agent_context(agent.id))
    db.session.add(conv)
    db.session.commit()
    return conv


def rename_conversation(user, cid, title):
    conv = get_conversation(user, cid)
    if conv is None:
        return None, '会话不存在'
    if not isinstance(title, str):
        return None, '标题格式不正确'
    text = title.strip()
    if not text:
        return None, '标题不能为空'
    if len(text) > CONVERSATION_TITLE_LIMIT:
        return None, '标题最多 %d 个字符' % CONVERSATION_TITLE_LIMIT
    conv.title = text
    conv.updated_at = utcnow()
    db.session.commit()
    return conv, None


def delete_conversation(user, cid):
    """删会话：先把产物/记忆上的会话指针解绑，再删会话（消息随 ORM 级联删）。

    为什么不靠外键 ON DELETE SET NULL 单独兜：SQLite 默认不启用外键动作、改约束
    还要 batch 整表重建，PG 要先 drop 再 add；显式解绑行为等价且一处可读。这也是
    门 22 要钉的顺序——先解绑后删，顺序反了在 PG 上直接外键冲突 500。

    v8.12 补上记忆这一条：`agent_memory_item.source_conversation_id` 此前没解绑，
    删完会话记忆面板仍显示「来源会话 #id」、点开 404（PG 上还会撞约束）。库级另有
    迁移 0068 的 ON DELETE SET NULL 兜底，这一笔保证 SQLite 上行为也一致。
    """
    conv = get_conversation(user, cid)
    if conv is None:
        return None, '会话不存在'
    n = (AgentArtifact.query.filter_by(conversation_id=conv.id)
         .update({'conversation_id': None}, synchronize_session=False))
    (AgentMemoryItem.query.filter_by(source_conversation_id=conv.id)
     .update({'source_conversation_id': None}, synchronize_session=False))
    db.session.delete(conv)
    db.session.commit()
    return conv, n


def truncate_conversation(user, cid, after_id):
    """删掉会话里 id > after_id 的消息（编辑重发的前置，v8.15 P1-2）。

    返回 (conv, deleted, err)。`after_id` 必须是**非负整数**：脏值一律拒绝而不是
    按 0 处理——按 0 等于「清空整段会话」，一个拼错的参数就把用户的整段对话删了。
    产物与记忆上的指针指向的是**会话**不是消息，这里不动（那两条只在删会话时解绑）。
    """
    conv = get_conversation(user, cid)
    if conv is None:
        return None, 0, '会话不存在'
    try:
        after = int(after_id)
    except (TypeError, ValueError):
        return None, 0, 'after_message_id 无效'
    if after < 0:
        return None, 0, 'after_message_id 无效'
    n = (AiChatMessage.query
         .filter(AiChatMessage.conversation_id == conv.id,
                 AiChatMessage.id > after)
         .delete(synchronize_session=False))
    conv.updated_at = utcnow()
    db.session.commit()
    return conv, n, None


# ── 建议反馈与一键采纳（v8.14 P1-1）───────────────────────────────
def useless_signatures(agent_id, limit=SUGGEST_EXCLUDE_LIMIT):
    """该 Agent 最近被点「不感兴趣」的建议签名集合（生成时作排除项）。"""
    rows = (AgentSuggestFeedback.query
            .filter_by(agent_id=agent_id, verdict=SUGGEST_FEEDBACK_USELESS)
            .order_by(AgentSuggestFeedback.updated_at.desc())
            .limit(max(1, int(limit or SUGGEST_EXCLUDE_LIMIT))).all())
    return {r.signature for r in rows}


def save_suggest_feedback(user, agent, signature, verdict, title=''):
    """记一条建议反馈；同一 `(agent_id, signature)` 只覆盖 verdict，不刷行。

    并发连点时唯一约束会撞：捕获后退回「更新已存在那一行」，与
    `create_profile` 的重名兜底同一套写法（先查再插，撞了也不把 500 抛给用户）。
    """
    sig = str(signature or '').strip()[:SUGGEST_SIGNATURE_LIMIT]
    if not sig:
        return None
    title = str(title or '')[:SUGGEST_TITLE_LIMIT]
    row = AgentSuggestFeedback.query.filter_by(agent_id=agent.id,
                                               signature=sig).first()
    if row is None:
        row = AgentSuggestFeedback(agent_id=agent.id, user_id=user.id, signature=sig,
                                   title=title, verdict=verdict)
        db.session.add(row)
        try:
            db.session.commit()
            return row
        except IntegrityError:
            db.session.rollback()
            row = AgentSuggestFeedback.query.filter_by(agent_id=agent.id,
                                                       signature=sig).first()
            if row is None:
                raise
    row.verdict = verdict
    if title:
        row.title = title
    db.session.commit()
    return row


def adopt_suggestion(user, agent, item):
    """把一条建议落成「今日任务」（v8.14 P1-1）。

    只处理 practice/review 两档：generate 走生成接口、ask 填进对话框，都是前端
    动作，不该进写库路径（传错档直接抛 ValueError，由路由转 400）。
    幂等口径与 `api/learning/today.py::api_daily_task_batch` 一致：同一用户同一天
    按标题去重——重复采纳返回 `added=False`，不建第二条同名任务。
    """
    item = item or {}
    action = item.get('action')
    if action not in SUGGEST_ADOPTABLE:
        raise ValueError('该建议不支持一键采纳')
    text = str(item.get('text') or '').strip()[:SUGGEST_TITLE_LIMIT]
    if not text:
        raise ValueError('建议内容为空')
    day = local_today()
    exists = DailyTask.query.filter_by(user_id=user.id, day=day, title=text).first()
    if exists is None:
        db.session.add(DailyTask(user_id=user.id, day=day, title=text, source='ai'))
    save_suggest_feedback(user, agent, item.get('signature'),
                          SUGGEST_FEEDBACK_ADOPTED, text)
    db.session.commit()
    return {'target': 'daily_task', 'title': text, 'added': exists is None,
            'day': day.isoformat()}
