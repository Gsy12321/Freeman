# -*- coding: utf-8 -*-
"""agent 域编排层（v8.6 批②③）：建议编排 + 对话编排 + 生成落暂存。

红线两条，都写在依赖方式上：

1. **AI 只调 `ai_service` 公开面，且必须函数体内延迟 import**。ai_service 是
   v8.5 定版的 PEP 562 活转发域——若在本模块顶层 `from ai_service import X`，
   import 那一刻就把值冻结进本模块 globals，tests 打 `services.X` 真源将静默
   打空（正是 v8.5「绕开替身真打火山方舟」事故的变体）。生产侧 ai_chat.py
   全部是函数级 import，本域同口径，不是风格偏好是语义要求。
2. **不新造第二套形态口径，产出也不直写资料库**。生成走 `ai_generate_material`
   （形态真源仍是 `MATERIAL_TEMPLATES`），结果只进 `agent_artifact`（draft），
   进资料库必须走 `store.import_to_material` 那一刀（拍板②，也是批⑥ 门 20
   要钉的东西）。教师向提示词在批③ 定版（还批② 留下的债：教师侧不套
   学生向的 `ai_suggest_daily_tasks`，而是本域自拼「本周教学/督学行动」指令）。

额度口径与本仓现状对齐（不自定新规）：**建议类不占 `ai_quota`**（`api/learning/
today.py` 的 ai-suggest 端点不 check/不 charge），**生成类占额度**（`api/learning/
materials.py` 同口径）。v8.11 起建议类另记一条 `AiUsageLog`（`action='agent_suggest'`）
并据此做**本域日上限**：建议是「锦上添花」，超限只回落规则建议，不动用户画像、
不写 `ai_quota`（那个额度是给学生对话/生成用的，建议去占它会让用户聊不了天）。

对话与既有「AI 学习助手」**同表同语义**（拍板⑦ 新旧共存统一到一个 Agent）：
会话续用 `ai_chat_conversation/ai_chat_message`，落库时序照抄 ai_chat.py 流式
端点（用户句先落、助手句聚合后落、降级看首缀），不加 agent 归属列——
`context` 列写入 `agent#<id>` 作来源标记（String(60) 绰绰有余）。
"""
import hashlib
import logging
import time

from database import db
from database.models import AiChatMessage
from utils.timeutil import utcnow

from agent.context import build_snapshot, chat_background
from agent.models import (SCOPE_TEACHING, SUGGEST_ACTIONS, SUGGEST_ASK,
                          SUGGEST_GENERATE, SUGGEST_PRACTICE, SUGGEST_REVIEW,
                          SUGGEST_TITLE_LIMIT)

logger = logging.getLogger(__name__)

# 对话历史窗口：与 ai_chat.py 流式端点同口径（最近 12 条含本轮）
CHAT_WINDOW = 12
# 助手回复落库截断，与 ai_chat.py 的 8000 一致
REPLY_LIMIT = 8000
# 对话附件（v8.6 补丁四）：单件正文截 6000、最多 3 件、用户句含附件合计截
# 20000——附件随用户句落库进历史窗口，不封顶会把后续轮次的上下文挤满
ATTACH_CHAR_LIMIT = 6000
ATTACH_MAX = 3
USER_MSG_LIMIT = 20000
# 异常轮次落库的提示（v8.15 P1-2）：前端当场另有错误文案，这条是刷新后仍可见的那条
FAILED_REPLY = '（本轮服务异常，可重试）'

# ── 建议日上限（v8.11）──────────────────────────────────────
# 此前 `/agent/suggestions` 只挂 3 次/分钟限流：连点刷新按钮的节奏刚好在限流
# 之下，一天下来能白刷几百次模型调用。计数落 `AiUsageLog`（多 worker 共享一张
# 表，进程内计数在 gunicorn 多进程下各算各的，等于没有）。
SUGGEST_ACTION = 'agent_suggest'
SUGGEST_DAILY_LIMIT = 20

# ── 建议结构化（v8.14 P1-1）────────────────────────────────
# 建议条目从裸字符串升级为对象：text/why/action/estimate_min/kp_id/signature/cta。
# · `why` 只许引用快照里出现过的字段：规则建议由 `context._suggest` 直接带上，
#   模型建议给不出数字就留空——与报告「数字只能引用现状」同口径，不编造；
# · `signature` 供反馈/采纳回传，**不含快照指纹**（理由见 models 那张表的
#   docstring：含快照的话「不感兴趣」只管当天，用户要每天重复点）；
# · `cta` 把「采纳后去哪」交给后端给，前端不自己猜形态。
_ACTION_HINTS = (
    (SUGGEST_REVIEW, ('复习', '温习', '回顾')),
    (SUGGEST_GENERATE, ('生成', '讲义', '报告', '文档', '试卷', '讲评')),
    (SUGGEST_PRACTICE, ('题', '刷', '练习', '错题', '测验', '打卡')),
)
_CTA = {SUGGEST_PRACTICE: {'type': 'daily_task'},
        SUGGEST_REVIEW: {'type': 'daily_task'},
        SUGGEST_GENERATE: {'type': 'generate', 'kind': 'lecture'},
        SUGGEST_ASK: {'type': 'chat'}}


def suggest_signature(text):
    """建议签名：标题归一（去掉全部空白）后的 sha1 前缀。

    只哈希标题、不掺快照：负反馈要跨天有效（见 models.AgentSuggestFeedback）。
    空文案也有确定签名，调用方应先过滤空条目。
    """
    norm = ''.join(str(text or '').split())[:SUGGEST_TITLE_LIMIT]
    return hashlib.sha1(norm.encode('utf-8')).hexdigest()[:16]


def _guess_action(text):
    """从文案推断动作（模型侧返回裸字符串时用，规则侧自带 action 不走这里）。"""
    for action, words in _ACTION_HINTS:
        if any(w in (text or '') for w in words):
            return action
    return SUGGEST_ASK


def _shape_item(raw):
    """把字符串或半结构化条目统一成建议对象；空文案返回 None。

    兼容字符串是有意的：`ai_suggest_daily_tasks` 与 `_teacher_items` 都只回字符串
    数组（改它们要动 ai_service 公开面与今天的任务建议口径），结构化的差异在本域
    收口成一层包装，不动上游。
    """
    if isinstance(raw, dict):
        text = str(raw.get('text') or '').strip()
        why = str(raw.get('why') or '').strip()
        action = raw.get('action')
        est = raw.get('estimate_min')
        kp_id = raw.get('kp_id')
    else:
        text, why, action, est, kp_id = str(raw or '').strip(), '', None, None, None
    text = text[:SUGGEST_TITLE_LIMIT]
    if not text:
        return None
    if action not in SUGGEST_ACTIONS:
        action = _guess_action(text)
    try:
        est = max(5, min(120, int(est)))
    except (TypeError, ValueError):
        est = 20
    try:
        kp_id = int(kp_id) if kp_id not in (None, '') else None
    except (TypeError, ValueError):
        kp_id = None
    return {'text': text, 'why': why[:SUGGEST_TITLE_LIMIT], 'action': action,
            'estimate_min': est, 'kp_id': kp_id, 'cta': dict(_CTA[action]),
            'signature': suggest_signature(text)}


def _shape_items(items):
    return [s for s in (_shape_item(x) for x in (items or [])) if s]


def _excluded_signatures(agent_id):
    """用户点过「不感兴趣」的建议签名集合（最近 N 条，见 store.useless_signatures）。"""
    from agent.store import useless_signatures
    return useless_signatures(agent_id)

# ── 教学向提示词（批③ 定版）────────────────────────────────
# 为什么不让教师侧复用 `ai_suggest_daily_tasks`：那个函数的 system 写死了
# 「给学生 3~5 条每日任务建议」，套到教师身上会得到一堆“今日多刷 10 题”类的
# 学生口吻（拍板4 要的是多一层班级维度的教师建议）。指令住在 agent 域而不
# 是往 `ai_service/services.py` 里再添一个 ai_*，是为了不往 v8.5 认定的「层
# 倒置震中」再挂业务认知（预案 §九）。
_TEACH_ASK = (
    '\n\n【本回合任务】你是面向高校教师的督学助手。基于上面的教学现状，给出 '
    '3~5 条本周可由教师本人落地、且只影响自己名单内学生的行动建议（如讲评共'
    '性错题、给落后学生补授权、调整下次考试难度）。只输出一个 JSON 字符串数组，'
    '不要任何额外说明。'
)
_REPORT_ASK_LEARNING = (
    '\n\n【本回合任务】基于上述学习现状，写一份 Markdown 格式的**个人学情报告**：'
    '先用一段话给结论，再分「当前进度/薄弱点/近7天行为/下一步安排」四节，'
    '数字只能引用上面现状里出现过的，不足则写“暂无数据”，不要编造。'
)
_REPORT_ASK_TEACHING = (
    '\n\n【本回合任务】基于上述名单与成绩现状，写一份 Markdown 格式的**教学学情'
    '报告**：先给结论，再分「参与覆盖/得分分布/共性问题/下周动作」四节，'
    '只引用上面出现过的数字，不足写“暂无数据”，不得点名具体学生。'
)


def _chat_md(base, ask, prompt):
    """走对话公开面生成一段 markdown/JSON 文本。返回 (text, degraded)。

    降级判定与 agent_chat 同口径（首缀「【AI 服务暂不可用」），位次红线也一样：
    平台底座经 `build_chat_system` 居首，画像与指令只作追加段。
    """
    from ai_service import build_chat_system, chat_stream_iter
    system = build_chat_system((base or '') + ask)
    full = ''.join(chat_stream_iter([{'role': 'user', 'content': prompt}], system))
    full = (full or '').strip()
    return full, full.startswith('【AI 服务暂不可用')


def _teacher_items(base):
    """教师侧 AI 建议：期望模型回 JSON 数组，解析失败则抛由调用方降级。"""
    import json
    from ai_service import clean_json_text
    text, degraded = _chat_md(base, _TEACH_ASK, '请给出本周教学行动建议。')
    if degraded or not text:
        raise RuntimeError('教师建议模型不可用')
    items = json.loads(clean_json_text(text))
    if not isinstance(items, list):
        raise ValueError('教师建议返回不是数组')
    out = [str(x).strip()[:120] for x in items if str(x).strip()][:5]
    if not out:
        raise ValueError('教师建议为空')
    return out


def suggest_used_today(user_id):
    """今日已真外呼的建议次数（本地日窗口，落库计数）。

    窗口下界用 `local_day_start()`（Asia/Shanghai 00:00 的 UTC 时刻）而不是
    `utcnow() - 24h`：后者是「滚动 24 小时」，用户的额度会在下午莫名恢复一半，
    与「今日额度」的文案对不上。
    """
    from sqlalchemy import func
    from database.models import AiUsageLog
    from utils.timeutil import local_day_start
    return (db.session.query(func.count(AiUsageLog.id))
            .filter(AiUsageLog.user_id == user_id,
                    AiUsageLog.action == SUGGEST_ACTION,
                    AiUsageLog.created_at >= local_day_start())
            .scalar() or 0)


def agent_suggestions(user, agent, count=True, use_ai=True):
    """Agent 合理建议：读画像快照出 3~5 条可执行建议。

    返回 {'items', 'basis', 'source', 'scope', 'quota'}；source='ai' 为真外呼，
    'rule' 为规则兜底（建议是锦上添花，不因模型抖动给用户 500）。
    批③ 起教师侧也接 AI（走 `_teacher_items`），不再固定 rule。

    v8.12 P0-1：新增 `use_ai=False`——只回 `build_snapshot` 现算的规则建议，
    **不解析模型、不计数、不占日限额**。工作台进页自动拉一次走这条（首屏零成本，
    与「AI 调用有成本」的既有口径一致），用户点「换个建议」才走真模型。

    v8.10 复核过「加 60 秒进程内缓存」的预案，**决定不加**：缓存会让刚改完画像/
    名单的用户在 60 秒内看不到建议变化，「数据变了建议没变」的投诉成本高于省下
    的几次外呼。

    v8.11 补上真日上限（见 `SUGGEST_DAILY_LIMIT`）：超限直接返回规则建议并带
    `notice`，**不报错**——建议本来就是兜底可用的东西，用户不该因为「今天问得
    多了」看到一个红色提示。只有真拿到模型输出才记一条用量（降级不算，与对话
    口径一致）。

    `count=False` 给 `agent_generate(kind='advice')` 用：那条路径本身就是一次
    「生成」（占 `ai_quota` 并另记 `agent_generate:advice`），若这里再按建议计一次，
    同一次模型调用会同时吃掉两份预算。

    v8.14 P1-1：`items` 升级为对象数组（每项含 text/why/action/estimate_min/
    kp_id/cta/signature），另给 `texts` 作一版兼容。用户点过「不感兴趣」的建议
    不再出现在**模型**结果里（`signature` 比对）；规则兜底不过滤——兜底列表必须
    非空，否则首屏又回到空白。
    """
    base, fallback = build_snapshot(user, agent)
    used = suggest_used_today(user.id)
    remaining = max(0, SUGGEST_DAILY_LIMIT - used)
    rule_items = _shape_items(fallback)
    out = {'items': rule_items, 'texts': [i['text'] for i in rule_items],
           'basis': base, 'source': 'rule', 'scope': agent.scope,
           'quota': {'daily_limit': SUGGEST_DAILY_LIMIT, 'used_today': used,
                     'remaining': remaining}}
    if not use_ai:
        return out
    if count and remaining <= 0:
        out['notice'] = '今日 AI 建议额度已用完，先给你一份规则建议（明天恢复）'
        return out
    try:
        if agent.scope == SCOPE_TEACHING:
            items = _teacher_items(base)
        else:
            from ai_service import ai_suggest_daily_tasks
            items = ai_suggest_daily_tasks(db.session, base)[:5]
        model_items = _shape_items(items)
        excluded = _excluded_signatures(agent.id)
        if excluded:
            model_items = [i for i in model_items if i['signature'] not in excluded]
        if model_items:
            out['items'] = model_items[:5]
            out['texts'] = [i['text'] for i in out['items']]
            out['source'] = 'ai'
            if count:
                from ai_service import log_ai_usage
                log_ai_usage(user.id, SUGGEST_ACTION)
                db.session.commit()
                out['quota']['used_today'] = used + 1
                out['quota']['remaining'] = remaining - 1
    except Exception:
        logger.exception('Agent 建议生成失败，降级规则建议')
    return out



def _pick_conversation(user, agent, conversation_id, message):
    """会话 get-or-校验归属，与 ai_chat.py 同语义：他人会话 404 不暴露存在性。

    升级批① 起复用 `store.get_conversation`：除了「是不是本人的」，还要求
    `context` 是 `agent#<id>`——AI 学习助手的会话不该被 Agent 续写。
    返回 (conv, err_dict)：err_dict 非 None 时调用方直接透传响应。
    """
    from agent.store import create_conversation, get_conversation, conversation_agent_id
    if conversation_id:
        conv = get_conversation(user, conversation_id)
        if conv is None:
            return None, {'ok': False, 'code': 404, 'message': '会话不存在'}
        # v8.10：会话还必须属于**当前这个 Agent**。只验 user_id 时，切 Agent 后
        # 续聊会静默把 A 的人设接到 B 的历史上——用户看到的是自己的会话，不会报错。
        if conversation_agent_id(conv) != agent.id:
            return None, {'ok': False, 'code': 404, 'message': '会话不存在'}
        return conv, None
    conv = create_conversation(user, agent, title=(message or '')[:30])
    return conv, None


def _attach_block(attachments):
    """附件 → 拼在用户句后面的文本块（逐件截断、限件数，见模块 docstring）。"""
    block = ''
    for att in (attachments or [])[:ATTACH_MAX]:
        if not isinstance(att, dict):
            continue
        name = str(att.get('name') or '文件').strip()[:100]
        text = str(att.get('text') or '').strip()[:ATTACH_CHAR_LIMIT]
        if text:
            block += '\n\n〔附件：%s〕\n%s' % (name, text)
    return block


def _prepare_chat(user, agent, message, conversation_id, attachments, retry=False):
    """对话共用前置：校验、额度、会话定位、用户句落库、历史窗口与 system。

    返回 dict：`err` 非空表示直接透传；否则含 conv/window/system/full_user。
    流式与非流式共用这一份，避免两条链路的窗口/落库时序长出两套口径。

    `retry=True`（v8.15「重新生成」）：**不追加用户句、不改标题**，窗口直接用
    会话已有历史——重新生成是「同一问再来一次」，再落一条一样的提问只会让会话
    里出现两条平行提问，刷新后用户也分不清哪条才是被回答的那一问。
    """
    message = (message or '').strip()[:4000]
    att_block = _attach_block(attachments)
    if not retry and not message and not att_block:
        return {'err': {'ok': False, 'code': 400, 'message': '请输入问题或上传附件'}}
    if not message and not retry:
        message = '请结合我上传的附件内容进行回答。'
    full_user = (message + att_block)[:USER_MSG_LIMIT]
    if retry and not conversation_id:
        return {'err': {'ok': False, 'code': 400, 'message': '重新生成需要指定会话'}}

    from ai_service import check_ai_quota
    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return {'err': {'ok': False, 'code': 429,
                        'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}}

    conv, err = _pick_conversation(user, agent, conversation_id, message)
    if err:
        return {'err': err}

    history = [{'role': m.role, 'content': m.content}
               for m in sorted(conv.messages, key=lambda m: m.id)]
    if retry:
        window = history[-CHAT_WINDOW:]
    else:
        window = (history + [{'role': 'user', 'content': full_user}])[-CHAT_WINDOW:]
        # 用户句先落库（照抄流式端点时序）：中途挂掉本轮提问不丢
        db.session.add(AiChatMessage(conversation_id=conv.id, role='user',
                                     content=full_user))
        if conv.title in (None, '', '新的对话'):
            conv.title = message[:30]
        db.session.commit()

    from agent.session import build_system
    system = build_system(chat_background(user, agent))
    return {'conv': conv, 'window': window, 'system': system,
            'full_user': full_user, 'message': message}


def _record_failure(conv, note=None):
    """异常路径落一条系统提示，让会话自洽（v8.15 P1-2）。

    此前非流式 500 时用户句已落库、助手句没有，会话里留一条「没有回答的提问」，
    刷新后依然如此；流式中断同理（生成器被关闭时 `_settle` 不执行）。写一条
    degraded 的提示行而不是静默留空，用户重开会话时能看出「这轮失败了、可重试」。
    自身异常一律吞掉并 rollback：这是收尾路径，不能把已发生的失败变成第二个 500。
    """
    try:
        db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                     content=note or FAILED_REPLY, degraded=True))
        conv.updated_at = utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('[agent] 失败提示落库失败 conversation_id=%s', conv.id)


def _settle(user, agent, conv, full, t0, steps, user_text='', cancelled=False):
    """一轮收尾：助手句落库、扣一次额度、记日志、画像沉淀（**整轮只扣一次**）。

    v8.10 额度口径收口：**只有真拿到模型输出（full 非空且未降级）才扣一次**。
    此前 full 非空就扣，降级回复（`【AI 服务暂不可用…】` 那段兜底文案）也照扣
    ——用户拿到的是系统提示语，却被告知额度用掉一次，属于「降级发伪成功」的
    变体。AI 日志仍如实记 degraded，成本可查。

    v8.15 `cancelled=True`（用户点「停止」/流被关闭）：模型调用**真实发生过**，
    已收到的片段也照样落库，故这一档**照扣一次**；但不沉淀记忆（半截回答不适合作
    画像来源）。用量日志的 `status` 只有 success/degraded/fail 三档（CHECK 约束，
    不为一个「停止」改库），改用 action 后缀区分：`agent_chat:cancelled`——
    治理页按 action 前缀筛，成本统计仍然对得上。
    """
    degraded = (full or '').startswith('【AI 服务暂不可用')
    from ai_service import charge_ai_quota, log_ai_usage
    if full:
        db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                     content=full[:REPLY_LIMIT], degraded=degraded))
        if not degraded:
            charge_ai_quota(user)
    if cancelled:
        log_ai_usage(user.id, 'agent_chat:cancelled',
                     'success' if full else 'fail',
                     (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'agent_chat',
                     'degraded' if degraded else ('success' if full else 'fail'),
                     (time.perf_counter() - t0) * 1000)
    conv.updated_at = utcnow()
    db.session.commit()
    added = []
    if (full and not degraded and not cancelled and user_text
            and getattr(agent, 'memory_enabled', True)):
        try:
            from agent.memory import extract_from_chat
            # 只从**用户这句话**里沉淀（模型复述不算用户事实），见 memory 文档
            added = extract_from_chat(agent, user_text, conv.id) or []
        except Exception:
            db.session.rollback()
            logger.exception('[agent] 画像沉淀失败 conversation_id=%s', conv.id)
    logger.info('agent_chat:steps=%s conversation_id=%s cancelled=%s memories_added=%s',
                steps, conv.id, cancelled, len(added))
    return degraded, added


def agent_chat(user, agent, message, conversation_id=None, attachments=None,
               retry=False):
    """带人设的 Agent 对话（非流式）：返回 dict，routes 按 ok/code 透传。

    system = 平台底座 + 画像背景 + persona 追加段 + 工具协议（位次红线见
    context.py）；对话本身走 `session.run`（至多 3 步工具往返，流式端点同源）。

    attachments（v8.6 补丁四）：[{name, text}]，文本由 /agent/attach 解析或
    前端从暂存产物直取。附件正文随用户句一起落库——后续轮次走历史窗口时
    模型仍看得见它，会话回放也不丢上下文；代价是大段附件占窗口，故逐件
    截断并限件数。

    v8.15：异常时先落一条系统提示再回 500（见 `_record_failure`）；`retry=True`
    是「重新生成」，不追加用户句（见 `_prepare_chat`）。
    """
    prep = _prepare_chat(user, agent, message, conversation_id, attachments,
                         retry=retry)
    if prep.get('err'):
        return prep['err']
    conv, window, system = prep['conv'], prep['window'], prep['system']

    t0 = time.perf_counter()
    try:
        from agent.session import run
        out = run(user, agent, window, system)
        full = out['reply']
        steps = out['steps']
    except Exception:
        logger.exception('Agent 对话失败')
        from ai_service import log_ai_usage
        log_ai_usage(user.id, 'agent_chat', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        # 用户句已落库，这里补一条助手提示：否则刷新后会话里是一条没有回答的提问
        _record_failure(conv)
        return {'ok': False, 'code': 500, 'message': 'AI 服务暂不可用，请稍后重试'}

    degraded, added = _settle(user, agent, conv, full, t0, steps,
                              prep.get('message') or '')
    return {'ok': True, 'reply': full, 'conversation_id': conv.id,
            'degraded': degraded, 'agent_id': agent.id,
            'steps': steps, 'tools': out.get('tools') or [],
            # v8.16 P1-3：本轮新记住的画像条目（前端显示「本轮新记住」可当场撤销）
            'memories_added': added}


def agent_chat_stream(user, agent, message, conversation_id=None, attachments=None,
                      retry=False):
    """SSE 流式对话：返回生成器（事件为 dict）或 {'err': ...} 供路由分流。

    事件：meta（会话 id）/ tool（工具过程）/ delta（增量）/ done（收尾与计费）。
    与 `agent_chat` 共用 `_prepare_chat` 与 `_settle`——落库时序、额度口径、
    画像沉淀都只有一份，不会出现「流式扣两次、非流式扣一次」这类分裂。

    v8.15 P1-2 的两条收尾路径（此前都是「什么都不落」）：
    - **用户停止/断开**（生成器被 close → GeneratorExit）：已收到的片段落库并
      计一次用量（模型确实跑过），日志记 cancelled；
    - **中途异常**：落一条 degraded 的系统提示，再吐 error 事件。
    """
    prep = _prepare_chat(user, agent, message, conversation_id, attachments,
                         retry=retry)
    if prep.get('err'):
        return {'err': prep['err']}
    conv, window, system = prep['conv'], prep['window'], prep['system']
    t0 = time.perf_counter()

    def gen():
        from agent.session import iter_run
        pieces = []
        steps = 0
        settled = False
        yield {'type': 'meta', 'conversation_id': conv.id, 'agent_id': agent.id}
        try:
            try:
                for event, payload in iter_run(user, agent, window, system):
                    if event == 'delta':
                        pieces.append(payload.get('delta') or '')
                        yield {'type': 'delta', 'delta': payload.get('delta') or ''}
                    elif event == 'tool':
                        yield {'type': 'tool', 'name': payload.get('name'),
                               'ok': payload.get('ok'), 'summary': payload.get('summary'),
                               'args': payload.get('args'),
                               'preview': payload.get('preview')}
                    elif event == 'done':
                        steps = payload.get('steps') or 0
                        if not pieces and payload.get('reply'):
                            pieces.append(payload['reply'])
            except Exception:
                logger.exception('Agent 流式对话失败')
                from ai_service import log_ai_usage
                log_ai_usage(user.id, 'agent_chat_stream', 'fail',
                             (time.perf_counter() - t0) * 1000)
                db.session.commit()
                _record_failure(conv)
                settled = True
                yield {'type': 'error', 'message': 'AI 服务暂不可用，请稍后重试'}
                return
            full = ''.join(pieces)
            degraded, added = _settle(user, agent, conv, full, t0, steps,
                                      prep.get('message') or '')
            settled = True
            yield {'type': 'done', 'degraded': degraded, 'steps': steps,
                   'conversation_id': conv.id, 'memories_added': added}
        except GeneratorExit:
            # 前端点「停止」或关页面：把半截回答写进会话，刷新后不再凭空消失
            if not settled:
                try:
                    _settle(user, agent, conv, ''.join(pieces), t0, steps,
                            '', cancelled=True)
                except Exception:
                    db.session.rollback()
                    logger.exception('[agent] 停止轮次落库失败 conversation_id=%s',
                                     conv.id)
            raise

    return {'gen': gen()}


# ── 批③：一键生成→落暂存区 ──────────────────────────────
def _item_text(x):
    """建议条目取文案：v8.14 起条目是对象，旧字符串也认（兼容一版）。"""
    return str(x.get('text') if isinstance(x, dict) else x or '')[:120]


def _advice_md(title, items, basis):
    """把建议结果渲染成一份 markdown 清单（建议本身不是文档，渲染后才进暂存区）。"""
    parts = ['# ' + title, '']
    parts += ['- ' + _item_text(x) for x in items]
    if basis:
        parts += ['', '> 依据：' + basis.replace('\n', '；')[:400]]
    return '\n'.join(parts)


def _snapshot_report(title, basis, fallback):
    """模型不可用时的学情报告：把画像快照按小节如实落 md，不拿降级话术冒充成稿。

    `chat_stream_iter` 降级时 yield 的是「【AI 服务暂不可用，以下为系统自动建议】\n
    关于「xxx」…」那段对话体文案（`ai_service/services.py:_degraded_chat_iter`），
    它是一段**回答**而不是一份**报告**，直接落进 artifact 会让用户导出到一篇全是
    提示语的文档。这里改为只用快照里真实的现状行 + 规则建议起稿，并在文首标明
    是系统自动汇总——与 v7.18「降级不发伪成功」同口径（artifact 仍带 error）。
    """
    parts = ['# ' + title, '',
             '> 本稿由系统按当前学习数据自动汇总（AI 未参与成稿），数字均取自本人现状。',
             '', '## 现状', '']
    lines = [ln.strip() for ln in (basis or '').split('\n') if ln.strip()]
    parts += ['- ' + ln[:120] for ln in lines] or ['- 暂无可引用的学习数据']
    parts += ['', '## 下一步', '']
    parts += ['- ' + _item_text(x) for x in (fallback or [])] or [
        '- 保持每日节奏：复习 + 推进一个路径节点']
    return '\n'.join(parts)


def generate_content(user, agent, kind, topic, subject=None, difficulty=None):
    """按形态产出 (title, content, degraded, note)，**不查额度、不落库、不发通知**。

    v8.17 P1-4 把这段从 `agent_generate` 里拆出来：异步队列的 worker 与同步端点
    必须共用同一条产线（否则「同步降级文案」和「异步降级文案」迟早分裂）。额度、
    占位回填、用量日志、通知各由调用方按自己的时序做——队列里是「出正文 → 回填
    占位 → 扣额度」，同步路径完全一致，只是同一个请求里跑完。

    三条路径的差别只在正文怎么来：

    - `kind` ∈ `MATERIAL_TEMPLATES`（六形态）→ `ai_generate_material`，进资料库时形态直接沿用；
    - `advice`（Agent 独有）→ 复用 `agent_suggestions` 结果渲染成清单，不二次外呼；
    - `report`（Agent 独有）→ 画像快照 + 对话公开面写一篇学情报告（教师/学生两套指令）。

    产出为空一律抛异常：调用方要能区分「拿到了降级稿」与「什么都没拿到」（后者同步
    回 500、队列回炉重试）。
    """
    from ai_service import MATERIAL_TEMPLATES
    base, fallback = build_snapshot(user, agent)
    note = None
    if kind in MATERIAL_TEMPLATES:
        from ai_service import ai_generate_material, material_kind_name
        content, degraded = ai_generate_material(db.session, topic or kind,
                                                 kind, subject, difficulty)
        title = (topic or '')[:200] or material_kind_name(kind)
        note = '模型不可用，已按框架大纲生成' if degraded else None
    elif kind == 'report':
        ask = (_REPORT_ASK_TEACHING if agent.scope == SCOPE_TEACHING
               else _REPORT_ASK_LEARNING)
        content, degraded = _chat_md(base, ask, topic or '请生成一份学情报告。')
        title = (topic or '')[:200] or _report_title(agent.scope)
        if degraded or not (content or '').strip():
            content = _snapshot_report(title, base, fallback)
            degraded = True
        note = '模型不可用，已按画像快照自动汇总' if degraded else None
    else:
        data = agent_suggestions(user, agent, count=False)
        degraded = data['source'] != 'ai'
        title = _advice_title(user, agent.scope)
        content = _advice_md(title, data['items'], data['basis'])
        note = '模型不可用，已用规则建议成稿' if degraded else None
    if not (content or '').strip():
        raise RuntimeError('生成内容为空')
    return {'title': title, 'content': content, 'degraded': bool(degraded),
            'note': note}


def agent_generate(user, agent, kind, topic, subject=None, difficulty=None,
                   conversation_id=None):
    """同步生成：入队后在同一请求里跑完，返回旧口径（生成→暂存 draft）。

    v8.17 P1-4 起真正的产出/落库实现搬到 `agent.queue`（异步端点与后台线程共用），
    本函数只保留「谁来等这 180 秒」的差别：短形态（advice/report）与既有集成方的
    同步调用走这条，长文档在前端一律走 `POST /agent/generate/jobs` + 轮询。

    产物仍只进 `agent_artifact`（draft），进资料库必须走 `store.import_to_material`。
    """
    from agent.queue import enqueue, run_now
    acc = enqueue(user, agent, kind, topic, subject=subject, difficulty=difficulty,
                  conversation_id=conversation_id)
    if not acc.get('ok'):
        return acc
    out = run_now(acc['job']['id'])
    if not out.get('ok'):
        return out
    from ai_service import MATERIAL_TEMPLATES, material_kind_name
    from agent.store import artifact_to_dict
    kind = acc['job']['kind']
    a = out['artifact']
    return {'ok': True, 'artifact': artifact_to_dict(a, with_content=True),
            'degraded': out['degraded'],
            'source': 'rule' if out['degraded'] else 'ai',
            'trimmed': acc.get('trimmed', 0),
            'kind_name': material_kind_name(kind) if kind in MATERIAL_TEMPLATES
            else None, 'agent_id': agent.id, 'job_id': acc['job']['id']}


def _advice_title(user, scope):
    return ('本周教学行动建议' if scope == SCOPE_TEACHING and user.is_teacher()
            else '本周学习行动建议')


def _report_title(scope):
    from utils.timeutil import iso_local
    return '%s学情报告 %s' % ('教学' if scope == SCOPE_TEACHING else '个人',
                              iso_local(utcnow())[:10])
