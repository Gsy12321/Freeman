# -*- coding: utf-8 -*-
"""agent 域多步会话循环（v8.6 升级批②）：工具调用 + 有界循环 + 单轮单次计费。

升级前的 Agent 是「一次外呼定生死」：模型看不到错题本、看不到资料空间，只能说
泛泛的建议。本模块把一轮对话变成至多 `MAX_STEPS` 步的循环：

    模型 → 要么直接作答（流式吐给前端）
         → 要么输出一个工具动作 JSON（`{"tool": "...", "args": {...}}`）
           → 本域执行只读工具 → 把结果作为一条 user 消息回灌 → 再来一步

四条边界，都是刻意的：

1. **不引 tool_calling 依赖、不改 ai_service 的 client**。动作协议是纯文本 JSON，
   任何模型都能照着写；ai_service 仍是「文本进、文本出」的单一职责。
2. **循环有界**：最多 3 步、每步 15 秒、整轮 60 秒。跑飞了就停下并如实汇总，
   不给用户一个永不结束的「思考中」。
3. **整轮只扣一次额度**（计费在调用方）：内层每步都计费会让一次提问扣掉三天的量。
4. **流式不牺牲**：首个分片一旦确定不是动作 JSON（不以 `{` 开头），立刻把缓冲
   和后续分片推给前端——只有「疑似动作」的那一步才整段缓冲。

降级口径不变：模型不可用时 `chat_stream_iter` 自己 yield 一段「【AI 服务暂不可用」
开头的规则文案，本模块原样回传（`degraded` 由调用方看首缀判定）。
"""
import json
import logging
import time

from agent.tools import parse_action, run_tool, tool_catalog

logger = logging.getLogger(__name__)

# 循环与时限（写进日志 agent_chat:steps=N，便于观察协议是否真被用起来）
MAX_STEPS = 3
STEP_TIMEOUT = 15.0
TOTAL_TIMEOUT = 60.0

TOOL_PROMPT = (
    '\n\n【可用工具】需要真实数据时，先查工具再回答，不要凭空推测。'
    '查数据的唯一方式是**只输出一个 JSON 对象**（不要代码块、不要解释），形如：'
    '{"tool": "wrong_answers", "args": {"limit": 5}}\n'
    '可用工具：\n%s\n'
    '不需要查数据时，直接用中文正常回答，不要输出 JSON。'
)

# 步数耗尽时的兜底抬头（如实说明，不假装是完整回答）
_EXHAUSTED = '（本轮查询了多次数据仍未收敛，先把已查到的内容如实列给你，可继续追问）\n\n'


def build_system(base):
    """平台底座 + 画像背景 + 工具协议（追加在最后，绝不覆盖底座与 persona 位次）。

    `build_chat_system` 必须经手：底座里含「拒绝考试作弊帮助」这类安全约束，
    绕过它自己拼字符串等于把安全边界丢了（升级批首跑就是被旧用例当场抓住的）。
    """
    from ai_service import build_chat_system
    return build_chat_system(base or '') + (TOOL_PROMPT % tool_catalog())


def _stream_step(messages, system, deadline):
    """跑一步模型，逐块 yield 正常回答的增量。

    返回值的最后一项是 (全文, 是否疑似动作 JSON)。动作候选整段缓冲（前端不会
    看到半截 JSON 再被替换），正常回答第一个分片即直传。
    """
    from ai_service import chat_stream_iter
    buf = []
    decided = None          # None=未定 / True=疑似动作 / False=正常回答
    gen = chat_stream_iter(messages, system)
    try:
        for delta in gen:
            if not delta:
                continue
            buf.append(delta)
            if decided is None:
                head = ''.join(buf).lstrip()
                if not head:
                    continue
                decided = head.startswith('{')
                if not decided:
                    yield ('delta', {'delta': ''.join(buf)})
                continue
            if decided is False:
                yield ('delta', {'delta': delta})
            if time.perf_counter() > deadline:
                logger.warning('agent 工具步超时，按已生成内容收口')
                break
    finally:
        close = getattr(gen, 'close', None)
        if callable(close):
            close()
    yield ('_end', (''.join(buf), bool(decided)))


def iter_run(user, agent, messages, system):
    """一轮对话的事件流：`('delta', ...)` / `('tool', ...)` / 末尾 `('done', 结果)`。

    抽成生成器而不是回调，是因为 SSE 端点的 yield 只能在生成器体内写；回调式
    实现要么整段缓冲（等于没流式），要么再引一个线程/队列（本批不值得）。
    """
    convo = list(messages)
    tools_used = []
    last_text = ''
    started = time.perf_counter()
    total_deadline = started + TOTAL_TIMEOUT
    steps = 0
    while steps < MAX_STEPS:
        steps += 1
        deadline = min(total_deadline, time.perf_counter() + STEP_TIMEOUT)
        text, looks_action = '', False
        for event, payload in _stream_step(convo, system, deadline):
            if event == '_end':
                text, looks_action = payload
            else:
                yield (event, payload)
        action = parse_action(text) if looks_action else None
        if action is None:
            reply = text
            if looks_action:
                # 看着像动作但解析失败（模型写坏了 JSON）：如实说明，不把半截
                # JSON 当回答吐给用户
                reply = ('（本轮的数据查询指令没能解析，先按现有信息作答；'
                         '可以把问题拆小一点再问一次）')
                yield ('delta', {'delta': reply})
                logger.warning('agent 动作解析失败：%s', text[:120])
            yield ('done', {'reply': reply, 'steps': steps, 'tools': tools_used,
                            'exhausted': False})
            return
        result = run_tool(user, agent, action['tool'], action['args'])
        tools_used.append({'name': action['tool'], 'ok': result['ok'],
                           'summary': result['summary']})
        last_text = result['text']
        # preview 用来看「这一轮到底查到了什么」：前端挂在工具卡 title 上，
        # 不占正文空间，但让「Agent 凭什么这么答」可追溯
        yield ('tool', {'name': action['tool'], 'ok': result['ok'],
                        'summary': result['summary'], 'args': action['args'],
                        'preview': (result.get('text') or '')[:160]})
        if steps >= MAX_STEPS:
            break
        # 把动作与结果回灌：模型下一轮才看得见「查到了什么」
        convo = convo + [
            {'role': 'assistant',
             'content': json.dumps(action['raw'], ensure_ascii=False)},
            {'role': 'user',
             'content': '【工具结果 · %s】\n%s' % (action['tool'], result['text'])},
        ]
    logger.info('agent 工具步耗尽 steps=%s tools=%s', steps,
                [t['name'] for t in tools_used])
    reply = _EXHAUSTED + (last_text or '没有查到可用的数据。')
    yield ('delta', {'delta': reply})
    yield ('done', {'reply': reply, 'steps': steps, 'tools': tools_used,
                    'exhausted': True})


def run(user, agent, messages, system):
    """非流式消费：把事件流折叠成结果（忽略 delta，只取 done）。"""
    result = {'reply': '', 'steps': 0, 'tools': [], 'exhausted': False}
    for event, payload in iter_run(user, agent, messages, system):
        if event == 'done':
            result = payload
    return result
