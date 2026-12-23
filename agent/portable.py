# -*- coding: utf-8 -*-
"""agent 域导入导出（v8.9）：Agent 配置包与产物包。

动机：Agent 的人设、画像、暂存产物此前只活在这台设备的数据库里——换环境只能
重配一遍，想把「自己调教好的一套 Agent」发给同事也无处落地。本模块补的是
**结构化配置包**（JSON），与批④ 的四格式导出分工明确：

- `exporters.py` 导出的是「一份产物给人看」（md/docx/pdf/ipynb）；
- 本模块导出的是「配置与资产给程序吃」，schema 字段钉死版本，导入侧据此拒收
  别的版本，避免格式演进后静默串味。

两条口径：
1. 导入是**加一份**不是覆盖一份：名称冲突自动加 `-导入` 后缀，超上限/重名照
   `store.create_profile` 的既有 error 口径如实回传，不替用户删旧 Agent；
2. 产物包只吃 title + content，`status`/`material_id` 一律不导——那是原环境的
   资产指针，搬过来只会指向别人的资料库。
"""
from database import db
from utils.timeutil import iso_local, utcnow

from agent.models import ARTIFACT_CONTENT_LIMIT, AgentArtifact, DRAFT
from agent.store import create_profile, save_artifact

PROFILE_SCHEMA = 'agent-profile/1'
ARTIFACT_SCHEMA = 'agent-artifacts/1'
# 单次导入上限：与暂存区上限同量级（100），再高就是「拿包灌库」而不是导入了
EXPORT_ARTIFACT_LIMIT = 200
IMPORT_ARTIFACT_LIMIT = 100
IMPORT_NAME_SUFFIX = '-导入'


def profile_payload(agent):
    """一份 Agent 的可移植快照（人设 + 画像，不含 id / 时间以外的运行状态）。"""
    from agent.memory import summary
    return {'schema': PROFILE_SCHEMA, 'exported_at': iso_local(utcnow()),
            'name': agent.name, 'persona': agent.persona or '',
            'scope': agent.scope, 'memory': summary(agent)}


def import_profile(user, data):
    """吃一份配置包，返回 (agent, error)。名称冲突自动加后缀。"""
    from agent.memory import sync_kind
    from agent.models import MEMORY_PAYLOAD_KEYS

    if not isinstance(data, dict):
        return None, '配置包格式不正确（应为 JSON 对象）'
    schema = str(data.get('schema') or '')
    if schema and schema != PROFILE_SCHEMA:
        return None, '不支持的配置包版本：%s' % schema
    name = str(data.get('name') or '').strip()
    if not name:
        return None, '配置包里缺少 Agent 名称'
    persona = data.get('persona')
    scope = data.get('scope')
    agent, err = create_profile(user, name[:30], persona, scope)
    if err and '占用' in err:
        # 名称唯一约束是 user_id+name 全表唯一（含已停用），加后缀再试一次
        base = name[:30 - len(IMPORT_NAME_SUFFIX)]
        agent, err = create_profile(user, base + IMPORT_NAME_SUFFIX, persona, scope)
    if err:
        return None, err
    mem = data.get('memory')
    if isinstance(mem, dict):
        for key, kind in MEMORY_PAYLOAD_KEYS.items():
            vals = mem.get(key)
            if isinstance(vals, list):
                sync_kind(agent, kind, [str(v) for v in vals if str(v).strip()])
    agent.updated_at = utcnow()
    db.session.commit()
    return agent, None


def export_artifacts(user, agent_id=None, status='all'):
    """产物包：默认导出全部状态（用户主动导出就是「带走整套资产」的意思）。"""
    q = AgentArtifact.query.filter_by(user_id=user.id)
    if agent_id:
        q = q.filter(AgentArtifact.agent_id == agent_id)
    if status and status != 'all':
        q = q.filter(AgentArtifact.status == status)
    rows = (q.order_by(AgentArtifact.created_at.asc())
            .limit(EXPORT_ARTIFACT_LIMIT).all())
    return {'schema': ARTIFACT_SCHEMA, 'exported_at': iso_local(utcnow()),
            'count': len(rows),
            'items': [{'title': a.title, 'kind': a.kind,
                       'origin': a.origin, 'status': a.status,
                       'created_at': iso_local(a.created_at),
                       'content': a.content or ''} for a in rows]}


def import_artifacts(user, data, agent=None):
    """吃一份产物包，返回 (导入条数, 跳过条数, error)。

    只认 title + content：`status`/`material_id`/`conversation_id` 都不搬
    （前两个是原环境的资产指针，第三个指向他人的会话 id）。

    v8.10 查重：与本人暂存区**现有 draft** 比 `(title, content)`，命中就跳过。
    同一份包连点两次、或导出后又导入一次，都不该让暂存区翻倍——暂存区上限只有
    100 条，翻倍一次就吃到上限开始挤掉旧稿。
    """
    if not isinstance(data, dict):
        return 0, 0, '产物包格式不正确（应为 JSON 对象）'
    schema = str(data.get('schema') or '')
    if schema and schema != ARTIFACT_SCHEMA:
        return 0, 0, '不支持的产物包版本：%s' % schema
    items = data.get('items')
    if not isinstance(items, list) or not items:
        return 0, 0, '产物包里没有可导入的条目'
    if len(items) > IMPORT_ARTIFACT_LIMIT:
        return 0, 0, '单次最多导入 %d 条产物' % IMPORT_ARTIFACT_LIMIT
    exist = {(a.title, a.content or '') for a in
             AgentArtifact.query.filter_by(user_id=user.id, status=DRAFT).all()}
    saved = skipped = 0
    for it in items[:IMPORT_ARTIFACT_LIMIT]:
        if not isinstance(it, dict):
            continue
        title = str(it.get('title') or '').strip()
        content = str(it.get('content') or '')
        if not title or not content.strip():
            continue
        key = (title[:200], content[:ARTIFACT_CONTENT_LIMIT])
        if key in exist:
            skipped += 1
            continue
        save_artifact(user, it.get('kind'), title, content,
                      agent=agent, origin='manual')
        exist.add(key)
        saved += 1
    if not saved and not skipped:
        return 0, 0, '产物包里没有有效条目（每条需含 title 与 content）'
    return saved, skipped, None


__all__ = ['ARTIFACT_SCHEMA', 'PROFILE_SCHEMA', 'export_artifacts',
           'import_artifacts', 'import_profile', 'profile_payload']
