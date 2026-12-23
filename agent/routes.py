# -*- coding: utf-8 -*-
"""agent 域 API（v8.6 批①~③）

蓝图前缀：/api/agent（registry 统一挂 /api，本文件只写 /agent/... 相对路径）
功能：Agent 配备（profiles CRUD，「注册即配备」由 GET 惰性实现）、产出暂存区
（artifacts 列表/详情/编辑/丢弃）、存入资料空间（import，幂等）；
批② 增：合理建议（/agent/suggestions，服务端读画像）与带人设对话（/agent/chat，
与既有学习助手同表同语义，拍板⑦ 统一到一个 Agent）；
批③ 增：一键生成（/agent/generate，六形态 + advice/report 落成暂存产物）；
批④ 增：四格式导出（/agent/artifacts/<id>/export.md|.docx|.pdf|.ipynb，
端点 13→17，序列化全在 exporters.py，本文件只做归属校验与响应包装）；
补丁四 增：导图单独导出（export.mm，端点 +1）与对话附件解析（/agent/attach，
端点 +1，共 19）——附件无状态解析成文本即返，不落盘不建表，归宿是对话消息
本身（engine 拼进用户句落库，后续轮次模型仍看得见）。
升级批 增：会话历史五条（GET/POST /agent/conversations、
GET /agent/conversations/<id>/messages、PATCH/DELETE /agent/conversations/<id>）
与流式对话 POST /agent/chat/stream（端点 19→25）——会话不再只活在前端内存里，
刷新页面/切 Agent 都能回到原会话。
v8.9 增：关系/共享/同步三组（端点 25→37）——「设为默认」+1；导入导出四条
（profiles/<id>/export.json、profiles/import、artifacts/export.json、
artifacts/import）；共享六条（profiles/<id>/share、shared/templates、
profiles/fork、artifacts/<id>/share、artifacts/<id>/share-link、shared/<token>）；
产物同步一条（artifacts/<id>/sync，落考试/作业草稿）。
v8.10 治理批（端点 37→40）：恢复停用 Agent（profiles/<id>/restore）、我分享过的
（GET shares）、撤回分享（DELETE shares/<id>）；另把额度并进 /agent/status、
生成入口补会话归属校验、profiles 支持 include_disabled。
v8.11 收债批（端点仍 40，不增不删）：suggestions 加真日限额（计数落 `AiUsageLog`）；
artifacts/<id>/sync 多收一个 `class_name` 透传给考试/作业草稿。
v8.12 止血批（端点仍 40）：四条 AI 端点分档限流（对话 `AI_CHAT`、建议
`AI_SUGGEST`、生成仍 `AI_GENERATE`），限流键改为「登录按 user_id、匿名按 IP」
（`utils/security.rate_limit_key`）——此前按 IP，同一出口的多人互相挤占。
v8.14 建议闭环批（端点 40→42）：建议条目升级为对象（text/why/action/...），
配 `suggestions/feedback`（有用/不感兴趣/已采纳，按签名去重）与
`suggestions/adopt`（practice/review 落「今日任务」，按天按标题幂等）两条写端点。
v8.15 对话体验批（端点 42→43）：`conversations/<id>/truncate`（编辑重发前置：
删该条之后的消息）；聊天两端点支持 `retry`（重新生成不追加用户句），流式停止时
落半截回答、异常路径落一条 degraded 的系统提示。
v8.16 记忆治理批（端点 43→47）：`profiles/<id>/memories` 四条（逐条看/加/改/删，
带来源与来源会话）；`profiles` 增 `memory_enabled`（迁移 0070，关掉不再抽取，
已有条目照常注入）；聊天响应与流式 `done` 带 `memories_added`（抽取回执）。
v8.17 生成异步化批（端点 47→50）：`generate/jobs` 受理即返回（先落「生成中」占位
产物，202 + job_id）、`generate/jobs/<id>` 轮询进度（done 时连正文一起回）、
`generate/jobs/<id>/cancel` 取消排队中的作业；`/agent/generate` 保留为同步入口
（与队列共用同一套产出/落库实现，只差「谁来等这 180 秒」）。

全民可用（不分教师/学生，需求红线），仅校验登录；归属判定只认 user_id，
他人的行一律 404 不暴露存在性（与 materials.py 详情接口同形）。

配备/暂存区落库在 store.py，建议/对话/生成编排在 engine.py，异步生成队列在
queue.py，导出渲染在 exporters.py，导入导出在 portable.py，共享在 share.py，
产物同步在 sync.py，本文件只做参数校验与响应口径。
"""
from flask import Blueprint, Response, request, jsonify, stream_with_context
from urllib.parse import quote
import io
import json
import os

from database import db
from utils.security import limiter, verify_token, RateLimitConfig

from agent.store import (adopt_suggestion, artifact_generating, artifact_kind_name,
                         artifact_to_dict, conversation_agent_id, create_conversation,
                         create_profile, delete_conversation, disable_profile,
                         discard_artifact, ensure_default_agent, gen_job_to_dict,
                         get_artifact, get_conversation, get_profile,
                         import_to_material, list_artifacts, list_conversations,
                         list_profiles, profile_to_dict, rename_conversation,
                         restore_profile, save_suggest_feedback, set_default_profile,
                         truncate_conversation, update_artifact, update_profile)
from agent.engine import (ATTACH_CHAR_LIMIT, agent_chat, agent_chat_stream,
                          agent_generate, agent_suggestions, suggest_signature)
from agent.queue import cancel as cancel_gen_job, enqueue as enqueue_gen_job
from agent.queue import job_progress
from agent.portable import (export_artifacts, import_artifacts, import_profile,
                            profile_payload)
from agent.share import (create_artifact_link, fork_profile, list_my_shares,
                         list_templates, read_shared, revoke_share,
                         share_artifact_to_community, share_profile_to_community)
from agent.sync import SYNC_TARGETS, sync_artifact
from agent.models import (ARTIFACT_STATUSES, AgentArtifact, AgentProfile,
                          DEFAULT_AGENT_NAME, DRAFT, MAX_AGENTS_PER_USER,
                          MAX_DRAFT_PER_USER, SUGGEST_VERDICTS)

api_agent_bp = Blueprint('api_agent', __name__)


def _cur_user():
    return verify_token()


def _login_required():
    return jsonify({'message': '请先登录'}), 401


def _suggest_rule_only():
    """`?ai=0`：只取规则建议（零外呼）。同时用于给 AI_SUGGEST 限流放行。

    v8.12 P0-1：工作台进页自动拉一次建议，若那次也真调模型，等于每开一次页就烧
    一次外呼。规则建议由 `build_snapshot` 现算，没有成本，也不该占 AI 频控预算。
    """
    return str(request.args.get('ai', '1')).strip().lower() in ('0', 'false', 'no')


def _pick_agent(user, agent_id):
    """对话/建议的 Agent 定位：带 id 取本人 active 的指定个，不带则惰性取默认。

    他人的/已停用的一律视同不存在（None），由调用方回 404——不区分「不存在」
    与「不是你的」，与 artifacts 详情同一套不暴露存在性口径。

    入参可能是 query 串或 JSON 里的字符串，故先在本函数内收口成 int：脏值直接
    视同不存在（不把类型归一交给驱动/后端去做，SQLite 与 PG 对此并不一致），
    空串/None 才走默认。两端点必须同口径，否则同一个脏 id 在 suggestions 静默换
    默认 Agent 而在 chat 回 404——客户端明确选了个 Agent 时静默换一个是最坏行为。
    """
    if agent_id is None or str(agent_id).strip() == '':
        return ensure_default_agent(user)
    try:
        pk = int(agent_id)
    except (TypeError, ValueError):
        return None
    a = db.session.get(AgentProfile, pk)
    if a and a.user_id == user.id and a.status == 'active':
        return a
    return None


# ── Agent 配备 ───────────────────────────────────────────────────
@api_agent_bp.route('/agent/profiles', methods=['GET'])
def api_agent_profiles():
    user = _cur_user()
    if not user:
        return _login_required()
    include_disabled = str(request.args.get('include_disabled') or '') in ('1', 'true', 'yes')
    return jsonify({'items': list_profiles(user, include_disabled=include_disabled),
                    'name': DEFAULT_AGENT_NAME})


@api_agent_bp.route('/agent/profiles', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_create():
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent, err = create_profile(user, data.get('name'),
                                data.get('persona'), data.get('scope'))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'item': profile_to_dict(agent)}), 201


@api_agent_bp.route('/agent/profiles/<int:aid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_update(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent, err = update_profile(user, aid, name=data.get('name'),
                                persona=data.get('persona'),
                                scope=data.get('scope'),
                                memory=data.get('memory'),
                                memory_enabled=data.get('memory_enabled'))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'item': profile_to_dict(agent)})


# ── 长期画像逐条管理（v8.16 P1-3）──────────────────────────────
# 此前 `memory.list_items/remove_item` 写好了却没有任何路由消费：前端只能整类覆盖
# 保存，想删一条错判得清空整类。四条端点把「逐条看/加/改/删」补齐，来源
# （manual/chat/auto）与来源会话一并下发，面板才能标「来自对话 · 查看来源」。
@api_agent_bp.route('/agent/profiles/<int:aid>/memories', methods=['GET'])
def api_agent_memories(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    from agent.memory import list_items
    return jsonify({'items': list_items(agent),
                    'memory_enabled': bool(getattr(agent, 'memory_enabled', True))})


@api_agent_bp.route('/agent/profiles/<int:aid>/memories', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_memory_create(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    data = request.get_json(silent=True) or {}
    from agent.memory import add_item, item_to_dict
    m, err = add_item(agent, data.get('kind'), data.get('content'), source='manual')
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'item': item_to_dict(m)}), 201


@api_agent_bp.route('/agent/profiles/<int:aid>/memories/<int:mid>', methods=['PATCH'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_memory_update(aid, mid):
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    data = request.get_json(silent=True) or {}
    from agent.memory import item_to_dict, update_item
    m, err = update_item(agent, mid, content=data.get('content'),
                         kind=data.get('kind'))
    if err:
        return jsonify({'message': err}), (404 if err == '画像条目不存在' else 400)
    return jsonify({'item': item_to_dict(m)})


@api_agent_bp.route('/agent/profiles/<int:aid>/memories/<int:mid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_memory_delete(aid, mid):
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    from agent.memory import remove_item
    m, err = remove_item(agent, mid)
    if err:
        return jsonify({'message': err}), 404
    return jsonify({'message': '已删除', 'id': mid})


@api_agent_bp.route('/agent/profiles/<int:aid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_disable(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    agent, err = disable_profile(user, aid)
    if err:
        return jsonify({'message': err}), 404
    # 产物不级联删：历史产物的归因要留着，用户仍可在暂存区看到
    n = AgentArtifact.query.filter_by(agent_id=agent.id, status=DRAFT).count()
    msg = '已停用' + ('，该 Agent 还有 %d 份暂存产物（保留可查看）' % n if n else '')
    return jsonify({'message': msg, 'draft_left': n})


# ── 暂存区 ───────────────────────────────────────────────────────
@api_agent_bp.route('/agent/artifacts', methods=['GET'])
def api_agent_artifacts():
    user = _cur_user()
    if not user:
        return _login_required()
    status = request.args.get('status', DRAFT)
    kind = request.args.get('kind')
    agent_id = request.args.get('agent_id', type=int)
    limit = request.args.get('limit', 50, type=int)
    return jsonify({'items': list_artifacts(user, status=status, kind=kind,
                                            agent_id=agent_id, limit=limit)})


@api_agent_bp.route('/agent/artifacts/<int:aid>', methods=['GET'])
def api_agent_artifact_detail(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    a = get_artifact(user, aid)
    if a is None:
        return jsonify({'message': '产物不存在'}), 404
    return jsonify({'item': artifact_to_dict(a, with_content=True,
                                             generating=artifact_generating(a.id))})


@api_agent_bp.route('/agent/artifacts/<int:aid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_update(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    a, err = update_artifact(user, aid, title=data.get('title'),
                             content=data.get('content'), kind=data.get('kind'))
    if err:
        code = 404 if err == '产物不存在' else 400
        return jsonify({'message': err}), code
    return jsonify({'item': artifact_to_dict(a, with_content=True)})


@api_agent_bp.route('/agent/artifacts/<int:aid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_discard(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    a, err = discard_artifact(user, aid)
    if err:
        return jsonify({'message': err}), 404
    return jsonify({'message': '已丢弃', 'item': artifact_to_dict(a)})


@api_agent_bp.route('/agent/artifacts/<int:aid>/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_import(aid):
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    m, err = import_to_material(user, aid, folder_id=data.get('folder_id'),
                                subject=data.get('subject'),
                                difficulty=data.get('difficulty'))
    if err:
        return jsonify({'message': err}), (404 if err == '产物不存在' else 400)
    return jsonify({'message': '已存入资料空间',
                    'material_id': m.id, 'kind': m.kind})


# ── 合理建议与对话（批②）──────────────────────────────────────
@api_agent_bp.route('/agent/suggestions', methods=['GET'])
@limiter.limit(RateLimitConfig.AI_SUGGEST,
                exempt_when=lambda: _suggest_rule_only())
def api_agent_suggestions():
    user = _cur_user()
    if not user:
        return _login_required()
    agent = _pick_agent(user, request.args.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    # v8.12 P0-1：ai=0 只回规则建议（build_snapshot 现算，零外呼），工作台进页
    # 自动拉一次走这条；点「换个建议」才用默认 ai=1 真调模型。规则分支不计入
    # AI_SUGGEST 频控——它不花钱，没理由占外呼预算。
    return jsonify(agent_suggestions(user, agent, use_ai=not _suggest_rule_only()))


@api_agent_bp.route('/agent/suggestions/feedback', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_suggest_feedback():
    """建议反馈：有用 / 不感兴趣 / 已采纳（v8.14 P1-1）。

    `signature` 由建议接口随条目下发；缺签名时用标题现算一份（`suggest_signature`
    与生成侧同一算法），这样老客户端只回标题也不会写进一堆空签名行。
    「不感兴趣」在下次生成时作排除项（`agent_suggestions` 里按签名过滤）。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    verdict = str(data.get('verdict') or '').strip()
    if verdict not in SUGGEST_VERDICTS:
        return jsonify({'message': '反馈类型无效'}), 400
    title = str(data.get('title') or '').strip()
    signature = str(data.get('signature') or '').strip() or (
        suggest_signature(title) if title else '')
    if not signature:
        return jsonify({'message': '缺少建议标识'}), 400
    save_suggest_feedback(user, agent, signature, verdict, title)
    return jsonify({'ok': True, 'verdict': verdict, 'signature': signature})


@api_agent_bp.route('/agent/suggestions/adopt', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_suggest_adopt():
    """一键采纳：practice/review 落成「今日任务」（v8.14 P1-1）。

    另两档是前端动作（generate 走 `/agent/generate`、ask 填进对话框），不进这里；
    传错档回 400 而不是静默成功。幂等：同一天同标题只建一条，重复采纳返回
    `added=false` 并提示「今日任务里已有这一条」。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    try:
        out = adopt_suggestion(user, agent, data)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    out['message'] = '已加入今日任务' if out['added'] else '今日任务里已有这一条'
    out['ok'] = True
    return jsonify(out)


@api_agent_bp.route('/agent/chat', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_CHAT)
def api_agent_chat():
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    out = agent_chat(user, agent, data.get('message'),
                     conversation_id=data.get('conversation_id'),
                     attachments=data.get('attachments'),
                     retry=bool(data.get('retry')))
    if not out.get('ok'):
        body = {k: v for k, v in out.items() if k != 'ok'}
        return jsonify(body), out['code']
    return jsonify(out)


# ── 一键生成落暂存（批③）──────────────────────────────────
def _generate_conversation_id(user, agent, raw):
    """生成请求的归因会话：只做归因。v8.10 起先校验归属：他人的会话或别的 Agent
    的会话一律不记（脏值丢弃），但不把这次「生成」变成 404——用户要的是产物，归因
    只是附注；真记下一条不属于本次对话的来源，才是脏数据。

    同步与异步两条生成入口共用本函数：同一个 conversation_id 在两个入口得到两种
    归因，是最难向用户解释的那类不一致。
    """
    try:
        cid = int(raw) if raw not in (None, '') else None
    except (TypeError, ValueError):
        cid = None
    if cid is None:
        return None
    conv = get_conversation(user, cid)
    if conv is None or conversation_agent_id(conv) != agent.id:
        return None
    return cid


@api_agent_bp.route('/agent/generate', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_agent_generate():
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    cid = _generate_conversation_id(user, agent, data.get('conversation_id'))
    out = agent_generate(user, agent, data.get('kind'), data.get('topic'),
                         subject=data.get('subject'),
                         difficulty=data.get('difficulty'),
                         conversation_id=cid)
    if not out.get('ok'):
        body = {k: v for k, v in out.items() if k != 'ok'}
        return jsonify(body), out['code']
    return jsonify(out), 201


# ── 异步生成作业（v8.17 P1-4）──────────────────────────────
# 受理即返回：先把「生成中」占位产物落进暂存区、作业行入队，前端轮询进度。这样
# 长文档（教案/讲义，后端 180 秒）不再撞前端超时；请求断了也不会有「凭空多出草稿」。
@api_agent_bp.route('/agent/generate/jobs', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_agent_generate_job_create():
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    cid = _generate_conversation_id(user, agent, data.get('conversation_id'))
    out = enqueue_gen_job(user, agent, data.get('kind'), data.get('topic'),
                          subject=data.get('subject'),
                          difficulty=data.get('difficulty'),
                          conversation_id=cid)
    if not out.get('ok'):
        return jsonify({k: v for k, v in out.items() if k != 'ok'}), out['code']
    return jsonify(out), 202


@api_agent_bp.route('/agent/generate/jobs/<int:jid>', methods=['GET'])
def api_agent_generate_job_detail(jid):
    """作业进度：status=pending/running 表示还在跑，done 时连同正文一起回。

    正文随 done 一并下发，前端不必再拉一次产物详情（列表页那张卡片与对话气泡
    用的是同一份数据）。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    info = job_progress(user, jid)
    if info is None:
        return jsonify({'message': '作业不存在'}), 404
    return jsonify(info)


@api_agent_bp.route('/agent/generate/jobs/<int:jid>/cancel', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_generate_job_cancel(jid):
    """取消排队中的作业；running 的拒绝取消（理由见 store.cancel_gen_job）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    job, err = cancel_gen_job(user, jid)
    if err:
        return jsonify({'message': err}), (404 if err == '作业不存在' else 409)
    return jsonify({'message': '已取消', 'job': gen_job_to_dict(job)})


# ── 会话历史（v8.6 升级批①）──────────────────────────────
# 此前 conversationId 只活在前端内存：刷新即开新会话、换 Agent 也丢、没有历史
# 入口。会话本身就落在 ai_chat_conversation（对话落库时序没变），本组端点补的
# 是「按 Agent 收口 + 可回看」的读取面。归属口径两道：本人的 + context=agent#<id>。
@api_agent_bp.route('/agent/conversations', methods=['GET'])
def api_agent_conversations():
    user = _cur_user()
    if not user:
        return _login_required()
    raw_id = request.args.get('agent_id')
    agent_id = None
    if raw_id not in (None, ''):
        agent = _pick_agent(user, raw_id)
        if agent is None:
            return jsonify({'message': 'Agent 不存在'}), 404
        agent_id = agent.id
    limit = request.args.get('limit', 30, type=int)
    return jsonify({'items': list_conversations(user, agent_id=agent_id, limit=limit)})


@api_agent_bp.route('/agent/conversations', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_conversation_create():
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    title = data.get('title')
    if title is not None and not isinstance(title, str):
        return jsonify({'message': '标题格式不正确'}), 400
    conv = create_conversation(user, agent, title)
    return jsonify({'item': {'id': conv.id, 'title': conv.title,
                             'agent_id': agent.id,
                             'created_at': None, 'message_count': 0}}), 201


@api_agent_bp.route('/agent/conversations/<int:cid>/messages', methods=['GET'])
def api_agent_conversation_messages(cid):
    user = _cur_user()
    if not user:
        return _login_required()
    conv = get_conversation(user, cid)
    if conv is None:
        return jsonify({'message': '会话不存在'}), 404
    from utils.timeutil import iso_local
    items = sorted(conv.messages, key=lambda m: m.id)
    return jsonify({
        'conversation': {'id': conv.id, 'title': conv.title,
                         'context': conv.context},
        'items': [{'id': m.id, 'role': m.role, 'content': m.content,
                   'degraded': bool(m.degraded),
                   'created_at': iso_local(m.created_at)} for m in items],
    })


@api_agent_bp.route('/agent/conversations/<int:cid>', methods=['PATCH'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_conversation_rename(cid):
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    conv, err = rename_conversation(user, cid, data.get('title'))
    if err:
        return jsonify({'message': err}), (404 if err == '会话不存在' else 400)
    return jsonify({'message': '已重命名', 'item': {'id': conv.id, 'title': conv.title}})


@api_agent_bp.route('/agent/conversations/<int:cid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_conversation_delete(cid):
    user = _cur_user()
    if not user:
        return _login_required()
    conv, unbound = delete_conversation(user, cid)
    if conv is None:
        return jsonify({'message': '会话不存在'}), 404
    # 产物不跟着删：会话只是一段对话记录，暂存区里的稿子是用户资产（解绑即可）
    msg = '已删除会话' + ('，%d 份产物的来源会话已解绑' % unbound if unbound else '')
    return jsonify({'message': msg, 'unbound': unbound})


@api_agent_bp.route('/agent/conversations/<int:cid>/truncate', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_conversation_truncate(cid):
    """编辑重发的前置：删掉 id 大于 after_message_id 的消息（v8.15 P1-2）。

    幂等：没有可删的消息时 `deleted=0`。`after_message_id` 必须是非负整数，
    脏值回 400 而不是按 0 处理——按 0 等于把整段会话清空，一个拼错的参数就把
    用户的对话删了。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    conv, deleted, err = truncate_conversation(user, cid, data.get('after_message_id'))
    if err:
        return jsonify({'message': err}), (404 if err == '会话不存在' else 400)
    return jsonify({'message': '已截断', 'deleted': deleted,
                    'conversation_id': conv.id})


# ── 流式对话（v8.6 升级批②）──────────────────────────────
@api_agent_bp.route('/agent/chat/stream', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_CHAT)
def api_agent_chat_stream():
    """SSE 流式对话：meta / tool / delta / done 四类事件。

    前置校验、会话定位、用户句落库都在 engine 里（与非流式共用一份），本端点
    只负责把事件包成 SSE 帧。事件用 `type` 字段区分，不用 `event:` 行——前端
    现有的 fetch 流式解析按 data 行读，保持一致比「更标准的 SSE」重要。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent = _pick_agent(user, data.get('agent_id'))
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    out = agent_chat_stream(user, agent, data.get('message'),
                            conversation_id=data.get('conversation_id'),
                            attachments=data.get('attachments'),
                            retry=bool(data.get('retry')))
    if out.get('err'):
        body = {k: v for k, v in out['err'].items() if k != 'ok'}
        return jsonify(body), out['err']['code']

    def event_gen():
        for ev in out['gen']:
            yield 'data: %s\n\n' % json.dumps(ev, ensure_ascii=False)

    return Response(stream_with_context(event_gen()), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


# ── 四格式导出（批④）─────────────────────────────────────
def _artifact_export(aid, fmt):
    """导出共用入口：只认本人产物（含 discarded，暂存区是私人空间），他人 404。

    教师侧不得看学生 Agent 产物——拍板②的「暂存区是私人空间」写进用例；
    导出是只读操作，不改 artifact 状态（「已导出」不该污染暂存区语义）。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    a = get_artifact(user, aid)
    if a is None:
        return jsonify({'message': '产物不存在'}), 404
    from agent.exporters import (ExportError, NothingToExport, export_artifact)
    try:
        body, mime, fname = export_artifact(a, fmt)
    except NothingToExport as e:
        # 产物里没有可提取的内容：是输入问题，400 明说，不混环境类的 500
        return jsonify({'message': str(e)}), 400
    except ExportError as e:
        # 缺库/缺字体是服务器环境问题，不是用户输入问题：如实 500 带原因，
        # 与 question_routes.py「服务器未安装python-docx」同一拒法
        return jsonify({'message': str(e)}), 500
    return Response(
        body, mimetype=mime,
        headers={'Content-Disposition':
                 "attachment; filename=export.%s; filename*=UTF-8''%s" % (fmt, quote(fname))})


@api_agent_bp.route('/agent/artifacts/<int:aid>/export.md', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_export_md(aid):
    return _artifact_export(aid, 'md')


@api_agent_bp.route('/agent/artifacts/<int:aid>/export.docx', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_export_docx(aid):
    return _artifact_export(aid, 'docx')


@api_agent_bp.route('/agent/artifacts/<int:aid>/export.pdf', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_export_pdf(aid):
    return _artifact_export(aid, 'pdf')


@api_agent_bp.route('/agent/artifacts/<int:aid>/export.ipynb', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_export_ipynb(aid):
    return _artifact_export(aid, 'ipynb')


@api_agent_bp.route('/agent/artifacts/<int:aid>/export.mm', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_export_mindmap(aid):
    """仅思维导图的独立 markdown（补丁四）：无导图块时 400 如实告知。"""
    return _artifact_export(aid, 'mm')


# ── 对话附件解析（补丁四）─────────────────────────────────
# 无状态：读成文本直接返给前端，随 /agent/chat 一起提交。不落盘不建表——
# 附件的真身最终拼进用户消息落库（engine 负责截断封顶），在 uploads/ 留
# 一份孤儿文件反而多出一件要清理的事。
_ATTACH_TEXT_EXTS = {'.txt', '.md', '.markdown', '.csv', '.json', '.log',
                     '.yml', '.yaml', '.ini', '.xml', '.html', '.css',
                     '.js', '.ts', '.py', '.java', '.c', '.cpp', '.h', '.sql'}
_ATTACH_MAX_BYTES = 2 * 1024 * 1024


def _decode_text(raw):
    for enc in ('utf-8', 'gbk'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


@api_agent_bp.route('/agent/attach', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_attach():
    user = _cur_user()
    if not user:
        return _login_required()
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'message': '请选择文件'}), 400
    ext = os.path.splitext(file.filename)[1].lower()
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size > _ATTACH_MAX_BYTES:
        return jsonify({'message': '附件解析上限 2MB，更大的文件请先提炼要点'}), 400
    if ext in _ATTACH_TEXT_EXTS:
        text = _decode_text(file.read())
    elif ext == '.docx':
        try:
            from docx import Document
        except ImportError:
            return jsonify({'message': '服务器未安装python-docx'}), 500
        try:
            doc = Document(io.BytesIO(file.read()))
            text = '\n'.join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception:
            return jsonify({'message': 'docx 解析失败，请确认文件未损坏'}), 400
    else:
        # PDF/图片/压缩包没有可用的提取依赖（fpdf2 只写不读），如实拒而不凑
        return jsonify({'message': '支持文本类文件（txt/md/csv/代码等）与 docx；'
                                   'PDF/图片暂不能解析，可直接粘贴文字内容'}), 400
    text = (text or '').strip()
    if not text:
        return jsonify({'message': '文件内容为空'}), 400
    return jsonify({'name': file.filename, 'ext': ext,
                    'chars': len(text), 'text': text[:ATTACH_CHAR_LIMIT]})


# ── 工作台状态（前端进 /agent 页时拉一次）─────────────────────────
@api_agent_bp.route('/agent/status', methods=['GET'])
def api_agent_status():
    """工作台状态：带 agent_id 时计数按该 Agent 收口（暂存区按 Agent 隔离）。

    不带 agent_id 保持原口径（全账号计数 + 默认 Agent），供旧前端与既有用例兼容；
    带脏值/他人/停用 Agent 一律 404，与 `_pick_agent` 同一套不暴露存在性口径。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    raw_id = request.args.get('agent_id')
    agent = _pick_agent(user, raw_id)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    q = AgentArtifact.query.filter_by(user_id=user.id)
    if raw_id not in (None, ''):
        q = q.filter_by(agent_id=agent.id)
    counts = {}
    for st in ARTIFACT_STATUSES:
        counts[st] = q.filter_by(status=st).count()
    from agent.fonts import status as font_status
    from ai_service import get_quota_info
    return jsonify({
        'agent': {'id': agent.id, 'name': agent.name, 'scope': agent.scope,
                  'is_default': bool(agent.is_default)},
        'counts': counts,
        # v8.10：额度可见（教师 unlimited）。工作台上一轮对话后额度掉到 0 却无提示，
        # 用户只会看到「今日 AI 额度已用完」——提前把余额摆在页面上。
        'quota': get_quota_info(user),
        # 字体链路（v8.6 升级批）：cjk/math 为当前实际选中的字体文件名，
        # 只给文件名不给路径——运维排查「导出报缺字体」时这一项能直接定位
        'fonts': font_status(),
        'limits': {'max_agents': MAX_AGENTS_PER_USER,
                   'max_draft': MAX_DRAFT_PER_USER},
        'kind_names': {k: artifact_kind_name(k) for k in
                       ('advice', 'report', 'lecture', 'mindmap', 'summary',
                        'quiz', 'lesson_plan', 'video_script')},
    })


# ── 关系更强（v8.9）：用户级默认 Agent ─────────────────────────
@api_agent_bp.route('/agent/profiles/<int:aid>/default', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_set_default(aid):
    """把某个 Agent 设为默认：换设备/重登录后「我的 Agent」仍定位到同一个。"""
    user = _cur_user()
    if not user:
        return _login_required()
    agent, err = set_default_profile(user, aid)
    if err:
        return jsonify({'message': err}), 404
    return jsonify({'message': '已设为默认 Agent', 'item': profile_to_dict(agent)})


@api_agent_bp.route('/agent/profiles/<int:aid>/restore', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_restore(aid):
    """恢复一个停用的 Agent（v8.10）。

    名称唯一约束是全表（含停用）的，所以「停用后想用回原名」的出口不是新建，
    而是恢复：这条路径不改名、不新建，连接回原来的画像与产物归属。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    agent, err = restore_profile(user, aid)
    if err:
        return jsonify({'message': err}), (404 if err == 'Agent 不存在' else 400)
    return jsonify({'message': '已恢复 Agent「%s」' % agent.name,
                    'item': profile_to_dict(agent)})


# ── 导入导出（v8.9）──────────────────────────────────────────
@api_agent_bp.route('/agent/profiles/<int:aid>/export.json', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_profile_export(aid):
    """导出 Agent 配置包（人设 + 画像）。只认本人 Agent，他人 404。"""
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    resp = jsonify(profile_payload(agent))
    resp.headers['Content-Disposition'] = \
        'attachment; filename=agent-profile-%d.json' % aid
    return resp


@api_agent_bp.route('/agent/profiles/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_import():
    """导入配置包：名称冲突自动加后缀，超出 Agent 名额如实 400。"""
    user = _cur_user()
    if not user:
        return _login_required()
    agent, err = import_profile(user, request.get_json(silent=True))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'message': '已导入 Agent「%s」' % agent.name,
                    'item': profile_to_dict(agent)}), 201


@api_agent_bp.route('/agent/artifacts/export.json', methods=['GET'])
@limiter.limit(RateLimitConfig.EXPORT)
def api_agent_artifacts_export():
    """导出产物包（默认导出全部状态，可带 agent_id/status 收口）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    payload = export_artifacts(user,
                               agent_id=request.args.get('agent_id', type=int),
                               status=request.args.get('status', 'all'))
    resp = jsonify(payload)
    resp.headers['Content-Disposition'] = 'attachment; filename=agent-artifacts.json'
    return resp


@api_agent_bp.route('/agent/artifacts/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifacts_import():
    """导入产物包：只搬 title + content，统一落成暂存 draft。"""
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True)
    agent = _pick_agent(user, (data or {}).get('agent_id')
                        if isinstance(data, dict) else None)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    n, skipped, err = import_artifacts(user, data, agent=agent)
    if err:
        return jsonify({'message': err}), 400
    msg = '已导入 %d 份产物到暂存区' % n
    if skipped:
        msg += '（%d 份与现有草稿重复，已跳过）' % skipped
    return jsonify({'message': msg, 'count': n, 'skipped': skipped}), 201


# ── 共享（v8.9）：分享到社区 / 套用模板 / 只读链接 ───────────────
@api_agent_bp.route('/agent/profiles/<int:aid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_share(aid):
    """把 Agent 配置分享成社区帖（resource 分类），他人可在工作台一键套用。"""
    user = _cur_user()
    if not user:
        return _login_required()
    agent = get_profile(user, aid)
    if agent is None:
        return jsonify({'message': 'Agent 不存在'}), 404
    data = request.get_json(silent=True) or {}
    share, err = share_profile_to_community(user, agent, title=data.get('title'),
                                            tags=data.get('tags'))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'message': '已分享到社区中心', 'post_id': share.post_id,
                    'id': share.id}), 201


@api_agent_bp.route('/agent/shared/templates', methods=['GET'])
def api_agent_shared_templates():
    """社区里可套用的 Agent 模板列表（帖子未删的才算）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    return jsonify({'items': list_templates(request.args.get('limit', 20, type=int))})


@api_agent_bp.route('/agent/profiles/fork', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_profile_fork():
    """按社区帖 id 套用模板：新建一个 Agent（不是覆盖自己已有的）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    data = request.get_json(silent=True) or {}
    agent, err = fork_profile(user, data.get('post_id'))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'message': '已套用模板，新建 Agent「%s」' % agent.name,
                    'item': profile_to_dict(agent)}), 201


@api_agent_bp.route('/agent/artifacts/<int:aid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_share(aid):
    """把产物分享成社区帖（正文按帖子上限截断，全文留在 payload 快照）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    a = get_artifact(user, aid)
    if a is None:
        return jsonify({'message': '产物不存在'}), 404
    data = request.get_json(silent=True) or {}
    share, err = share_artifact_to_community(user, a, title=data.get('title'))
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'message': '已分享到社区中心', 'post_id': share.post_id,
                    'id': share.id}), 201


@api_agent_bp.route('/agent/artifacts/<int:aid>/share-link', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_share_link(aid):
    """生成产物只读链接（有效期内复用同一个 token）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    a = get_artifact(user, aid)
    if a is None:
        return jsonify({'message': '产物不存在'}), 404
    data = request.get_json(silent=True) or {}
    share, err = create_artifact_link(user, a, hours=data.get('hours'))
    if err:
        return jsonify({'message': err}), 400
    from utils.timeutil import iso_local
    return jsonify({'message': '已生成只读链接（登录后可看）',
                    'token': share.token,
                    'path': '/agent/shared/%s' % share.token,
                    'expires_at': iso_local(share.expires_at)}), 201


@api_agent_bp.route('/agent/shared/<token>', methods=['GET'])
def api_agent_shared_read(token):
    """读取只读链接里的产物快照（需登录；无学校字段，「同校」退化为登录可看）。"""
    user = _cur_user()
    if not user:
        return _login_required()
    payload, err = read_shared(token)
    if err:
        return jsonify({'message': err}), 404
    return jsonify({'item': payload})


@api_agent_bp.route('/agent/shares', methods=['GET'])
def api_agent_shares():
    """我分享过的（模板帖 + 只读链接）：带「帖子已被删」「链接已过期」两个状态。

    v8.9 只能「发」不能「收」——分享出去就再也找不到，撤不回来。这里补的是
    用户侧的管理面；过期链接的惰性清理也在同一调用里做（见 share.cleanup_expired）。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    return jsonify({'items': list_my_shares(user,
                                            request.args.get('limit', 50, type=int))})


@api_agent_bp.route('/agent/shares/<int:sid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_share_revoke(sid):
    """撤回分享：模板帖在社区软删（只删自己发的），只读链接删记录即失效。"""
    user = _cur_user()
    if not user:
        return _login_required()
    out, err = revoke_share(user, sid)
    if err:
        return jsonify({'message': err}), 404
    msg = '已撤回分享' + ('，社区帖已同步下架' if out.get('post_retracted') else '')
    return jsonify({'message': msg, 'item': out})


# ── 同步到在线考试 / 作业练习（v8.9）──────────────────────────
def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@api_agent_bp.route('/agent/artifacts/<int:aid>/sync', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_agent_artifact_sync(aid):
    """把「习题/作业练习」产物同步成考试或作业**草稿**（不直接发布）。

    `target` 只能是 exam / homework；仅教师可用（题库与考务属教务，学生投题
    等于往公共题库灌内容），非教师 403 明说而不是静默 404。
    """
    user = _cur_user()
    if not user:
        return _login_required()
    a = get_artifact(user, aid)
    if a is None:
        return jsonify({'message': '产物不存在'}), 404
    data = request.get_json(silent=True) or {}
    if data.get('target') not in SYNC_TARGETS:
        return jsonify({'message': '同步目标只能是 exam 或 homework'}), 400
    payload, err = sync_artifact(
        user, a, data.get('target'), title=data.get('title'),
        major_id=data.get('major_id'), course_id=data.get('course_id'),
        duration=_as_int(data.get('duration'), 60),
        score=_as_float(data.get('score'), 1.0),
        class_name=data.get('class_name'))
    if err:
        return jsonify({'message': err}), (403 if '仅教师' in err else 400)
    return jsonify(payload), 201
