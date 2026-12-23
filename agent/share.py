# -*- coding: utf-8 -*-
"""agent 域共享（v8.9）：模板分享到社区、他人套用、产物只读链接。

三种分享落在同一张 `agent_share` 上（见 models 里的取舍说明），本模块负责业务：

- **分享到社区**：调 `api.community.sync_to_community`（v6.1 起的跨模块发帖唯一
  入口）发一篇 `resource` 分类帖，正文是人设/画像的可读摘要，payload 存机器可读
  快照。agent 域不直接写 `community_post` 表——帖子形态、匿名序号、标签归一都留
  在社区域，将来社区改表不用回头改 agent。
- **套用模板**：按帖子 id 反查 payload，落成一个**新的** Agent（名称冲突加后缀），
  画像整类同步进去，`fork_count` 自增。模板不可「覆盖」自己已有 Agent：那等于
  让别人的画像覆盖你的，属于最坏的一种「套用」。
- **只读链接**：`secrets.token_urlsafe` 令牌 + 过期时间。需求原话是「分享给同校
  同学」，但 `User` 表没有学校字段（只有 role），所以本批退化为「登录即可看」，
  并在响应里如实回 `scope: login`——不做假的门禁。

v8.10 补上「发出去之后」的三件事：

- **可查可撤**：`list_my_shares` / `revoke_share`（撤帖走社区公开面
  `api.community.retract_community_post`，本域不直接写 `community_post`）；
- **重复分享复用**：同一目标 24 小时内再点「分享」返回上一篇（连点两次不该刷出
  两篇一样的帖子）；
- **过期清理**：过期满 7 天的链接行惰性删除，留缓冲期是为了区分「已过期」与
  「不存在」。

隐私口径：分享的是**用户自己的** Agent/产物，`anonymous=False`（这不是替他人
曝光内容，匿名反而会让社区帖看起来像路人帖、找不到可套用的出处）。
"""
import secrets
from datetime import timedelta

from database import db
from utils.timeutil import iso_local, utcnow

from agent.models import (SHARE_ARTIFACT, SHARE_EXPIRE_RETENTION_DAYS, SHARE_KINDS,
                          SHARE_LINK_MAX_HOURS, SHARE_LINK_TTL_HOURS,
                          SHARE_PAYLOAD_PERSONA_LIMIT, SHARE_PROFILE, SHARE_REUSE_HOURS,
                          AgentShare)

# 社区帖正文上限（community_post.content 的 API 校验是 5000）
POST_CONTENT_LIMIT = 4800
# 模板列表一次最多给 50 条
TEMPLATE_PAGE_LIMIT = 50
FORK_NAME_SUFFIX = '-社区版'
# 过期记录一次惰性清理的上限（分批删，别让一次请求扫到底）
CLEANUP_BATCH = 500


def _share_to_dict(share, owner_name=None):
    p = share.payload or {}
    return {'id': share.id, 'kind': share.kind, 'target_id': share.target_id,
            'post_id': share.post_id, 'token': share.token,
            'fork_count': share.fork_count, 'owner': owner_name,
            'expires_at': iso_local(share.expires_at) if share.expires_at else None,
            'created_at': iso_local(share.created_at),
            'name': p.get('name'), 'persona': p.get('persona'),
            'scope': p.get('scope'), 'memory': p.get('memory')}


def _alive_post_ids(post_ids):
    """这批帖子 id 里仍在的（未被社区软删）。"""
    from database.models import CommunityPost
    if not post_ids:
        return set()
    rows = (CommunityPost.query
            .filter(CommunityPost.id.in_(post_ids), CommunityPost.deleted.is_(False))
            .all())
    return {p.id for p in rows}


def _alive(share):
    """这条分享是否仍然有效：模板帖还在（或本来就是只读链接）。"""
    if not share.post_id:
        return True
    return share.post_id in _alive_post_ids([share.post_id])


def _recent_share(user, kind, target_id, hours=None):
    """同一目标在复用窗口内的上一笔分享（v8.10 去重）。"""
    try:
        h = int(hours if hours is not None else SHARE_REUSE_HOURS)
    except (TypeError, ValueError):
        h = SHARE_REUSE_HOURS
    cutoff = utcnow() - timedelta(hours=max(1, h))
    q = AgentShare.query.filter(AgentShare.owner_id == user.id,
                                AgentShare.kind == kind,
                                AgentShare.target_id == target_id,
                                AgentShare.created_at >= cutoff)
    if kind == SHARE_PROFILE:
        q = q.filter(AgentShare.post_id.isnot(None))
    return q.order_by(AgentShare.id.desc()).first()


def cleanup_expired(retention_days=None):
    """惰性清理过期只读链接（v8.10）：过期满 N 天的记录直接删。

    留一段缓冲期是为了区分「已过期」与「不存在」——链接刚过期就删行，用户手上
    的链接会从「已过期，可让发布者重发」变成「不存在」。调用点放在「我分享过的」
    与分享动作里，不挂定时任务（本仓没有为清理单独起调度器的先例）。
    """
    try:
        days = int(retention_days if retention_days is not None
                   else SHARE_EXPIRE_RETENTION_DAYS)
    except (TypeError, ValueError):
        days = SHARE_EXPIRE_RETENTION_DAYS
    cutoff = utcnow() - timedelta(days=max(0, days))
    rows = (AgentShare.query
            .filter(AgentShare.expires_at.isnot(None),
                    AgentShare.expires_at < cutoff)
            .limit(CLEANUP_BATCH).all())
    for r in rows:
        db.session.delete(r)
    if rows:
        db.session.commit()
    return len(rows)


def list_my_shares(user, limit=50):
    """我分享过的（模板帖 + 只读链接），带「帖子是否还在」「是否过期」两个状态。"""
    cleanup_expired()
    try:
        n = int(limit if limit is not None else 50)
    except (TypeError, ValueError):
        n = 50
    n = max(1, min(n, TEMPLATE_PAGE_LIMIT))
    rows = (AgentShare.query.filter_by(owner_id=user.id)
            .order_by(AgentShare.id.desc()).limit(n).all())
    alive = _alive_post_ids([r.post_id for r in rows if r.post_id])
    now = utcnow()
    out = []
    for r in rows:
        d = _share_to_dict(r)
        d['revoked'] = bool(r.post_id) and r.post_id not in alive
        d['expired'] = bool(r.expires_at and r.expires_at < now)
        out.append(d)
    return out


def revoke_share(user, sid):
    """撤回自己的一条分享，返回 (payload, error)。

    模板帖走社区公开面软删（`api.community.retract_community_post`，只删自己发的
    帖）；只读链接没有帖子，删掉记录即失效。分享记录本身一并删除——撤回的语义是
    「当我没发过」，留一行 revoked 既占库也让「我分享过的」继续长。

    返回 dict 而不是 ORM 实例：行已经删了，调用方再去读属性会在刷新时炸
    ObjectDeletedError。
    """
    cleanup_expired()
    share = AgentShare.query.filter_by(id=sid, owner_id=user.id).first()
    if share is None:
        return None, '分享不存在'
    kind, target_id, post_id = share.kind, share.target_id, share.post_id
    retracted = False
    if post_id:
        from api.community import retract_community_post
        retracted = retract_community_post(post_id, user.id)
    db.session.delete(share)
    db.session.commit()
    return {'id': sid, 'kind': kind, 'target_id': target_id,
            'post_retracted': retracted}, None


def profile_payload(agent):
    """分享用的 Agent 快照（与导入导出同形，套用时可直接复用）。"""
    from agent.memory import summary
    return {'name': agent.name, 'persona': (agent.persona or '')[:SHARE_PAYLOAD_PERSONA_LIMIT],
            'scope': agent.scope, 'memory': summary(agent)}


def _profile_post_body(payload):
    mem = payload.get('memory') or {}
    lines = ['**%s**（%s视角）' % (payload.get('name') or 'Agent',
                                   '教学' if payload.get('scope') == 'teaching' else '学习')]
    if payload.get('persona'):
        lines.append('\n**人设**\n' + payload['persona'])
    for key, label in (('goals', '目标'), ('preferences', '偏好'),
                       ('weaknesses', '薄弱点'), ('facts', '已知事实')):
        vals = mem.get(key) or []
        if vals:
            lines.append('\n**%s**\n- %s' % (label, '\n- '.join(str(v) for v in vals[:5])))
    lines.append('\n> 在「Agent 工作台 → 社区模板」里可一键套用这套配置。')
    return '\n'.join(lines)[:POST_CONTENT_LIMIT]


def share_profile_to_community(user, agent, title=None, tags=None):
    """把 Agent 配置分享成社区帖，返回 (share, error)。

    v8.10：24 小时内对同一个 Agent 重复分享复用上一笔（帖子还在才复用），不再
    发新帖——手抖连点两次不该在社区刷出两篇一模一样的内容；「分享一次」本该
    是幂等的。
    """
    from api.community import sync_to_community

    exist = _recent_share(user, SHARE_PROFILE, agent.id)
    if exist is not None and _alive(exist):
        return exist, None
    payload = profile_payload(agent)
    post_title = (str(title or '').strip() or 'Agent 模板：%s' % agent.name)[:100]
    tag_list = ['Agent模板']
    if isinstance(tags, (list, tuple)):
        tag_list.extend(tags)
    try:
        post = sync_to_community(
            actor_id=user.id, category='resource', title=post_title,
            content=_profile_post_body(payload), tags=tag_list,
            anonymous=False)
        share = AgentShare(owner_id=user.id, kind=SHARE_PROFILE,
                           target_id=agent.id, post_id=post.id, payload=payload)
        db.session.add(share)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return share, None


def share_artifact_to_community(user, artifact, title=None):
    """把产物分享成社区帖（正文截断到帖子上限），返回 (share, error)。

    与模板分享同口径：24 小时内同一份产物的重复分享复用上一笔。
    """
    from api.community import sync_to_community

    exist = _recent_share(user, SHARE_ARTIFACT, artifact.id)
    if exist is not None and _alive(exist):
        return exist, None
    content = (artifact.content or '').strip()
    if not content:
        return None, '这份产物没有正文，无法分享'
    payload = {'title': artifact.title, 'kind': artifact.kind,
               'content': content, 'name': artifact.title}
    body = '%s\n\n---\n由 Agent 工作台分享。' % content[:POST_CONTENT_LIMIT]
    post_title = (str(title or '').strip() or artifact.title)[:100]
    try:
        post = sync_to_community(
            actor_id=user.id, category='resource', title=post_title,
            content=body, tags=['Agent产出'], anonymous=False)
        share = AgentShare(owner_id=user.id, kind=SHARE_ARTIFACT,
                           target_id=artifact.id, post_id=post.id, payload=payload)
        db.session.add(share)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return share, None


def create_artifact_link(user, artifact, hours=None):
    """生成（或复用）产物的只读链接，返回 (share, error)。

    有效期内复用同一 token：用户连点两次「生成链接」不该得到两个不同的地址。
    """
    try:
        ttl = int(hours if hours is not None else SHARE_LINK_TTL_HOURS)
    except (TypeError, ValueError):
        ttl = SHARE_LINK_TTL_HOURS
    ttl = max(1, min(ttl, SHARE_LINK_MAX_HOURS))
    now = utcnow()
    exist = (AgentShare.query
             .filter(AgentShare.owner_id == user.id,
                     AgentShare.kind == SHARE_ARTIFACT,
                     AgentShare.target_id == artifact.id,
                     AgentShare.token.isnot(None),
                     AgentShare.expires_at > now)
             .order_by(AgentShare.id.desc()).first())
    if exist is not None:
        return exist, None
    content = (artifact.content or '').strip()
    if not content:
        return None, '这份产物没有正文，无法生成分享链接'
    share = AgentShare(owner_id=user.id, kind=SHARE_ARTIFACT,
                       target_id=artifact.id, token=secrets.token_urlsafe(18),
                       payload={'title': artifact.title, 'kind': artifact.kind,
                                'content': content},
                       expires_at=now + timedelta(hours=ttl))
    db.session.add(share)
    db.session.commit()
    return share, None


def read_shared(token):
    """按令牌读产物快照，返回 (payload, error)。

    读的是 payload 快照而不是实时产物行：产物之后被改/被丢弃，已经发出去的
    链接仍应给出「当时分享的那一版」，否则同学打开看到 404 或另一份内容。
    """
    if not token or not isinstance(token, str):
        return None, '链接格式不正确'
    share = AgentShare.query.filter_by(token=token).first()
    if share is None or share.kind not in SHARE_KINDS:
        return None, '分享链接不存在或已失效'
    if share.expires_at is not None and share.expires_at < utcnow():
        return None, '分享链接已过期'
    p = share.payload or {}
    return {'title': p.get('title') or p.get('name') or '未命名产物',
            'kind': p.get('kind'), 'content': p.get('content') or '',
            'owner_id': share.owner_id,
            'expires_at': iso_local(share.expires_at) if share.expires_at else None,
            # 无学校字段，「同校」退化为登录可读，如实回传口径
            'scope': 'login'}, None


def list_templates(limit=20):
    """社区里可套用的 Agent 模板（帖子未删的才算），按分享时间倒序。"""
    from database.models import CommunityPost, User
    try:
        n = int(limit if limit is not None else 20)
    except (TypeError, ValueError):
        n = 20
    n = max(1, min(n, TEMPLATE_PAGE_LIMIT))
    rows = (db.session.query(AgentShare, CommunityPost, User)
            .join(CommunityPost, AgentShare.post_id == CommunityPost.id)
            .join(User, AgentShare.owner_id == User.id)
            .filter(AgentShare.kind == SHARE_PROFILE,
                    CommunityPost.deleted.is_(False))
            .order_by(AgentShare.id.desc()).limit(n).all())
    return [_share_to_dict(s, u.username) for s, _post, u in rows]


def fork_profile(user, post_id):
    """按社区帖套用模板，返回 (agent, error)。"""
    from agent.memory import sync_kind
    from agent.models import MEMORY_PAYLOAD_KEYS
    from agent.store import create_profile

    try:
        pid = int(post_id)
    except (TypeError, ValueError):
        return None, '帖子 id 无效'
    share = (AgentShare.query.filter_by(kind=SHARE_PROFILE, post_id=pid)
             .order_by(AgentShare.id.desc()).first())
    if share is None:
        return None, '该帖子不是 Agent 模板分享'
    payload = share.payload or {}
    name = (str(payload.get('name') or '').strip() or '社区模板')[:30]
    # 套用不继承原 Agent 的「既有学习数据同步」——模板画像才是用户想拿的东西
    agent, err = create_profile(user, name, payload.get('persona'),
                                payload.get('scope'), sync_records=False)
    if err and '占用' in err:
        base = name[:30 - len(FORK_NAME_SUFFIX)]
        agent, err = create_profile(user, base + FORK_NAME_SUFFIX, payload.get('persona'),
                                    payload.get('scope'), sync_records=False)
    if err:
        return None, err
    mem = payload.get('memory')
    if isinstance(mem, dict):
        for key, kind in MEMORY_PAYLOAD_KEYS.items():
            vals = mem.get(key)
            if isinstance(vals, list):
                sync_kind(agent, kind, [str(v) for v in vals if str(v).strip()], source='auto')
    share.fork_count = (share.fork_count or 0) + 1
    agent.updated_at = utcnow()
    db.session.commit()
    return agent, None


__all__ = ['FORK_NAME_SUFFIX', 'cleanup_expired', 'create_artifact_link', 'fork_profile',
           'list_my_shares', 'list_templates', 'profile_payload', 'read_shared',
           'revoke_share', 'share_artifact_to_community', 'share_profile_to_community']
