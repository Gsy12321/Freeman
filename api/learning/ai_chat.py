"""自我学习模块 拆分产物（v8.0 Phase A）：子域 ai_chat。

整段搬移自 api/learning_routes.py L64-L6671（7 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# 长尾字段（#35）：用户输入型 title/category/topic 显式 400，不静默截断
_AICHAT_TITLE_MAX = 100     # AiChatConversation.title  String(100)

_AICHAT_CONTEXT_MAX = 60    # AiChatConversation.context String(60)

# ── 会话归属（v8.12）──────────────────────────────────────────────
# 会话表由「AI 学习助手」与「Agent 工作台」共用（v8.6 拍板⑦ 同表同语义），归属
# 标记写在 `context` 列：`agent#<id>`。此前只有 agent 侧按前缀收口，本域列表/详情/
# 删除/续聊都不认这个前缀——Agent 会话会混进学习助手历史，点开后还会用学习助手
# 的底座续写到同一个会话里，一条历史里出现两种人设。这里与 `agent.store` 的
# `AGENT_CONTEXT_PREFIX` 保持同一个字面前缀（不 import agent：域间依赖只允许
# api/learning → ai_service/api/database/homework/oj/utils，见门 13）。
_AGENT_CONTEXT_PREFIX = 'agent#'


def _is_agent_conversation(conv):
    """该会话是否属于某个 Agent（Agent 工作台创建）。"""
    return conv is not None and str(conv.context or '').startswith(_AGENT_CONTEXT_PREFIX)


# ── AI 答疑 ────────────────────────────────────────────────────────

# 答疑留痕复用窗口：窗口内同指纹直接回上次的解析，不再打 AI
ASK_REUSE_DAYS = 7

def _ask_fingerprint(uid, question_id, doubt, student_answer):
    """四元组指纹：换题/换问法/改作答都会 miss，不会把旧解析硬套到新问题上。"""
    raw = '|'.join(str(v or '') for v in (uid, question_id, doubt, student_answer))
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()

@api_learning_bp.route('/learning/ask', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ask():
    """AI 答疑：题目 id（或题面）+ 学生疑问 → 解析，并留痕供短期内同问复用。

    v7.20 两处收口：① doubt 真正进 prompt（以前收下就丢，学生写不写疑问结果一样）；
    ② 解析落 `ai_ask_record`，同指纹 ASK_REUSE_DAYS 天内命中就回旧解——不扣额度也不重烧外呼。
    没 question_id 的「拍题提问」也不再回空字符串（旧代码那句 `if question_id else ''`）。
    `refresh=true` 跳过复用重生成：想换个思路再问一次的人，不该被自己的历史回答挡着。

    顺带不再下发 `question_answer`：错题本场景要看标准答案该走错题自己的字段，而这个端点没有
    错题归因那套 `_source_still_reanswerable` 答案门控，源仍可重答时它等于直接把答案送出去。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    question_id = data.get('question_id')
    question_content = str(data.get('question_content') or '').strip()[:4000]
    student_answer = str(data.get('student_answer') or '').strip()[:4000]
    doubt = str(data.get('doubt') or '').strip()[:2000]
    refresh = bool(data.get('refresh'))

    question = None
    if question_id:
        question = db.session.get(Question, question_id)
        if question:
            question_content = question.content

    if not question_content and not doubt:
        return jsonify({'message': '请提供题目内容或您的疑问'}), 400

    fp = _ask_fingerprint(user.id, question_id if question else None, doubt, student_answer)
    since = utcnow() - timedelta(days=ASK_REUSE_DAYS)
    hit = None if refresh else AiAskRecord.query.filter(
        AiAskRecord.user_id == user.id,
        AiAskRecord.fingerprint == fp,
        AiAskRecord.created_at >= since).order_by(AiAskRecord.id.desc()).first()
    if hit:
        # 命中不计一次 AI 调用，因此也不写 ai_usage_log：那张表是成本表，
        # 把复用记进去会把「治理页看到的调用数」虚抬成从未发生的外呼。
        hit.hit_count = (hit.hit_count or 1) + 1
        hit.last_hit_at = utcnow()
        db.session.commit()
        return jsonify({
            'analysis': hit.analysis,
            'question_content': hit.question_content or question_content,
            'source': 'cache', 'cached': True, 'ask_id': hit.id,
            'cached_at': iso_local(hit.created_at),
            'message': '七天内问过同样的问题，已回用上次的解析（未消耗今日额度）',
        })

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    from ai_service import ai_generate_analysis
    try:
        analysis = ai_generate_analysis(
            db.session, question.id if question else None, student_answer,
            doubt=doubt, question_content=question_content)
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    except Exception:
        logger.exception('AI 答疑失败')
        log_ai_usage(user.id, 'ask', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    charge_ai_quota(user)
    log_ai_usage(user.id, 'ask', 'success', (time.perf_counter() - t0) * 1000)
    rec = AiAskRecord(user_id=user.id, question_id=question.id if question else None,
                      question_content=question_content or None, doubt=doubt or None,
                      student_answer=student_answer or None, analysis=(analysis or '').strip()[:8000],
                      source='ai', fingerprint=fp)
    db.session.add(rec)
    db.session.commit()
    return jsonify({
        'analysis': rec.analysis,
        'question_content': question_content,
        'source': 'ai', 'cached': False, 'ask_id': rec.id,
    })

@api_learning_bp.route('/learning/ai-chat', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ai_chat():
    """AI 学习助手多轮对话（非流式）：前端只在流式失败时打到这里，v7.20 起这一轮也落库。

    为什么不再保持「无状态」：同一个聊天框里「正常那几轮能回看、兜底那一轮刷新就没」
    比整体无状态更难向用户解释；会话表既然已经有，补平这一条路径比加一层语义便宜。

    历史仍由前端持有（入参不变），服务端只补写**本轮**的用户句与助手句：不能把整段
    messages 重灌，否则一次回退就把已入库的旧消息重复存一遍。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    messages = data.get('messages')
    context = str(data.get('context') or '').strip()[:600]
    if not isinstance(messages, list):
        return jsonify({'message': '参数错误'}), 400

    # 只保留 user/assistant 两种角色的非空消息，内容截断防超长
    cleaned = [
        {'role': 'user' if m.get('role') == 'user' else 'assistant',
         'content': str(m.get('content') or '').strip()[:4000]}
        for m in messages
        if isinstance(m, dict) and m.get('role') in ('user', 'assistant')
        and str(m.get('content') or '').strip()
    ]
    if not cleaned or cleaned[-1]['role'] != 'user':
        return jsonify({'message': '请输入您的问题'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    # 会话归属：沿用前端带来的 conversation_id，没有则本轮首句建会话（与流式端点同一套语义）
    cid = data.get('conversation_id')
    conv = db.session.get(AiChatConversation, cid) if cid else None
    if conv and conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    if _is_agent_conversation(conv):
        # v8.12：Agent 会话不回本域续写——同一会话里两种人设/两套提示词会互相污染
        return jsonify({'message': '该会话属于 Agent 工作台，请到工作台继续对话'}), 404
    if not conv:
        conv = AiChatConversation(user_id=user.id, title=cleaned[-1]['content'][:30],
                                  context=context[:60] or None)
        db.session.add(conv)
        db.session.flush()

    t0 = time.perf_counter()
    try:
        from ai_service import ai_chat_reply
        reply = ai_chat_reply(db.session, cleaned, context)
    except Exception:
        logger.exception('AI 学习助手对话失败')
        log_ai_usage(user.id, 'chat', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    # 流式端点是「先把 user 句落库、再开始流」的，中途挂掉回到这里时本轮用户句已经在库里了，
    # 所以先看尾条：角色与内容都对得上就不重复补一条。不靠时间窗，靠内容，免得到点错位。
    last = sorted(conv.messages, key=lambda m: m.id)[-1] if conv.messages else None
    if not (last and last.role == 'user' and last.content == cleaned[-1]['content']):
        db.session.add(AiChatMessage(conversation_id=conv.id, role='user',
                                     content=cleaned[-1]['content']))
    charge_ai_quota(user)
    log_ai_usage(user.id, 'chat', 'success', (time.perf_counter() - t0) * 1000)
    db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                 content=(reply or '')[:8000],
                                 degraded=str(reply or '').startswith('【AI 服务暂不可用')))
    conv.updated_at = utcnow()
    db.session.commit()
    return jsonify({'reply': reply, 'conversation_id': conv.id})

# ══ v4.4 学习体验升级：AI 会话持久化/流式 · 错题归因 · 专注计时 · 打卡心情 · 自由笔记 · 讲解卡 · 图片上传 ══

# ── AI 学习助手会话 ──────────────────────────────────────────────

def _conversation_to_dict(c, with_unread=False):
    return {'id': c.id, 'title': c.title, 'context': c.context,
            'message_count': len(c.messages),
            'created_at': iso_local(c.created_at), 'updated_at': iso_local(c.updated_at)}

@api_learning_bp.route('/learning/ai-conversations', methods=['GET'])
def api_ai_conversation_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    # v8.12：只列本域会话（context 为空或不以 `agent#` 开头），与 agent 侧
    # 「只列 agent# 且属于本人 active Agent」形成互补，两边都看不到对方的历史。
    convs = AiChatConversation.query.filter(
        AiChatConversation.user_id == user.id,
        db.or_(AiChatConversation.context.is_(None),
               ~AiChatConversation.context.like(_AGENT_CONTEXT_PREFIX + '%'))) \
        .order_by(AiChatConversation.updated_at.desc()).limit(50).all()
    return jsonify({'items': [_conversation_to_dict(c) for c in convs]})

@api_learning_bp.route('/learning/ai-conversations', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_conversation_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip() or '新的对话'
    if len(title) > _AICHAT_TITLE_MAX:
        return jsonify({'message': f'对话标题长度不能超过 {_AICHAT_TITLE_MAX} 字符'}), 400
    context = str(data.get('context') or '').strip() or None
    if context and len(context) > _AICHAT_CONTEXT_MAX:
        return jsonify({'message': f'上下文长度不能超过 {_AICHAT_CONTEXT_MAX} 字符'}), 400
    conv = AiChatConversation(
        user_id=user.id,
        title=title,
        context=context,
    )
    db.session.add(conv)
    db.session.commit()
    return jsonify({'message': '已创建', 'conversation': _conversation_to_dict(conv)})

@api_learning_bp.route('/learning/ai-conversations/<int:cid>/messages', methods=['GET'])
def api_ai_conversation_messages(cid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    conv = db.session.get(AiChatConversation, cid)
    if not conv or conv.user_id != user.id or _is_agent_conversation(conv):
        return jsonify({'message': '会话不存在'}), 404
    items = sorted(conv.messages, key=lambda m: m.id)
    return jsonify({
        'conversation': _conversation_to_dict(conv),
        'items': [{'id': m.id, 'role': m.role, 'content': m.content,
                   'degraded': m.degraded, 'created_at': iso_local(m.created_at)} for m in items],
    })

@api_learning_bp.route('/learning/ai-conversations/<int:cid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_conversation_delete(cid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    conv = db.session.get(AiChatConversation, cid)
    if not conv or conv.user_id != user.id or _is_agent_conversation(conv):
        return jsonify({'message': '会话不存在'}), 404
    db.session.delete(conv)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/ai-chat/stream', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ai_chat_stream():
    """SSE 流式学习助手对话：逐 token 推送 delta，完成后双端消息落库；
    AI 不可用时推送规则化降级回复并标记 degraded"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    message = str(data.get('message') or '').strip()[:4000]
    context = str(data.get('context') or '').strip()[:600]
    if not message:
        return jsonify({'message': '请输入您的问题'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429
    t0 = time.perf_counter()

    cid = data.get('conversation_id')
    conv = db.session.get(AiChatConversation, cid) if cid else None
    if conv and conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    if _is_agent_conversation(conv):
        # v8.12：同非流式端点——Agent 会话不在这里续聊
        return jsonify({'message': '该会话属于 Agent 工作台，请到工作台继续对话'}), 404
    if not conv:
        conv = AiChatConversation(user_id=user.id, title=message[:30],
                                  context=context[:60] or None)
        db.session.add(conv)
        db.session.flush()

    history = [{'role': m.role, 'content': m.content}
               for m in sorted(conv.messages, key=lambda m: m.id)]
    window = (history + [{'role': 'user', 'content': message}])[-12:]
    db.session.add(AiChatMessage(conversation_id=conv.id, role='user', content=message))
    db.session.commit()   # 用户消息先落库，流式期间不持有事务

    from ai_service import build_chat_system, chat_stream_iter
    system = build_chat_system(context)

    def event_gen():
        pieces = []
        yield f"data: {json.dumps({'conversation_id': conv.id}, ensure_ascii=False)}\n\n"
        try:
            for delta in chat_stream_iter(window, system):
                pieces.append(delta)
                yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
        finally:
            full = ''.join(pieces)
            degraded = full.startswith('【AI 服务暂不可用')
            if full:
                db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                             content=full[:8000], degraded=degraded))
                charge_ai_quota(user)
            log_ai_usage(user.id, 'chat_stream',
                         'degraded' if degraded else ('success' if full else 'fail'),
                         (time.perf_counter() - t0) * 1000)
            conv.updated_at = utcnow()
            db.session.commit()
            yield f"data: {json.dumps({'done': True, 'degraded': degraded}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(event_gen()), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})