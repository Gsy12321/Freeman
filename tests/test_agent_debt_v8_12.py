# -*- coding: utf-8 -*-
"""v8.12 止血批回归：生成降级不扣额度、生成超时对齐、删会话解绑记忆、
学习助手排除 Agent 会话、AI 限流按用户分桶。

五组都是《Agent域功能升级评估-2026-12-21》里 P0 的止血项：

1. **降级不扣额度**：`agent_generate` 此前无条件 `charge_ai_quota`，降级成稿
   （框架大纲/规则建议兜底）也照扣一次；现在只在校验未降级时扣，用量日志仍记
   degraded（成本可查）。
2. **生成超时对齐**：前端 120s < 后端 180s（`config.AI_DOC_TIMEOUT`），长文档必然
   「前端报失败、服务端已落稿」。v8.12 先把前端放宽到 190s（止血），v8.17 P1-4 起
   改异步作业 + 轮询（治本，见 `test_frontend_generate_is_async_and_polled`）。
3. **删会话解绑记忆**：`delete_conversation` 此前只解绑产物，记忆条目的
   `source_conversation_id` 留着指向已删会话（PG 上还会外键冲突 500）。现在两条
   指针一起解绑，库级另有迁移 0068 的 ON DELETE SET NULL 兜底。
4. **学习助手排除 Agent 会话**：会话表两个入口共用（`context='agent#<id>'`），
   此前只有 agent 侧按前缀收口，学习助手侧会列出并续聊 Agent 会话。
5. **限流按用户分桶**：限流键从「一律按 IP」改成「有 Bearer 按 user_id，否则回落
   IP」，AI 端点分档（对话 20/min、建议 6/min、生成仍 3/min）。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。
"""
import pytest

ROOT_VUE = 'frontend/src/views/AgentWorkspace.vue'


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


@pytest.fixture(scope='module')
def ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    for lim in set(prod.app.extensions.get('limiter') or ()) | {sec.limiter}:
        if lim is not None:
            lim.enabled = False
    with prod.app.app_context():
        import database.models  # noqa: F401
        import agent.models     # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}


def _register(c, name, role='student'):
    r = c.post('/api/register', json={'username': name, 'password': 'ag812-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _quota_used(user_id):
    from database.models import AiQuota
    from database import db
    return (db.session.get(AiQuota, user_id).used_today or 0)


def _stub_generate(monkeypatch, text='大纲成稿正文', degraded=False):
    """桩掉资料生成：`degraded=True` 模拟模型不可用后的框架大纲兜底。"""
    import ai_service.services as svc
    calls = []

    def fake(session, topic, kind, subject=None, difficulty=None):
        calls.append(topic)
        return text, degraded
    monkeypatch.setattr(svc, 'ai_generate_material', fake)
    return calls


# ── ① 生成降级不扣额度 ────────────────────────────────────────

def test_generate_degraded_does_not_charge_quota(ctx, monkeypatch):
    from agent.store import ensure_default_agent
    from database.models import AiUsageLog
    from database import db

    c = ctx['c']
    tok = _register(c, 'ag812_q1')
    _stub_generate(monkeypatch, degraded=True)
    uid = _user('ag812_q1').id
    with ctx['app'].app_context():
        ensure_default_agent(_user('ag812_q1'))

    r = c.post('/api/agent/generate', json={'kind': 'quiz', 'topic': '降级用例'},
               headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body['degraded'] is True
    # 用户拿到的是框架兜底稿 → 不该被告知「额度用掉一次」
    assert _quota_used(uid) == 0
    # 但用量日志必须如实记 degraded（成本可查）
    with ctx['app'].app_context():
        row = (AiUsageLog.query.filter_by(user_id=uid, action='agent_generate:quiz')
               .order_by(AiUsageLog.id.desc()).first())
        assert row is not None and row.status == 'degraded'
        db.session.remove()


def test_generate_success_charges_once(ctx, monkeypatch):
    from agent.store import ensure_default_agent

    c = ctx['c']
    tok = _register(c, 'ag812_q2')
    _stub_generate(monkeypatch, degraded=False)
    uid = _user('ag812_q2').id
    with ctx['app'].app_context():
        ensure_default_agent(_user('ag812_q2'))

    r = c.post('/api/agent/generate', json={'kind': 'quiz', 'topic': '正常用例'},
               headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['degraded'] is False
    assert _quota_used(uid) == 1


# ── ② 生成超时对齐（前端静态口径）──────────────────────────────

def test_frontend_generate_is_async_and_polled():
    """v8.17 P1-4：生成改「受理即返回 + 轮询进度」，前端不再靠放宽同步超时兜长文档。

    v8.12 的止血是「前端超时(190s) ≥ 后端(180s)」——仍然是一次同步等待，请求被
    掐断时照样「前端报失败、服务端已落稿」。现在钉的是新契约：受理走
    `POST /agent/generate/jobs`、进度走 jobs/<id> 轮询，等待文案如实说明「后台仍
    在生成」。
    """
    import io
    import os
    from config import Config

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, ROOT_VUE), encoding='utf-8') as f:
        src = f.read()
    assert '/api/agent/generate/jobs' in src, '前端未走异步受理'
    assert '/api/agent/generate/jobs/${jobId}' in src, '前端没有轮询作业进度'
    assert 'timeout: 190000' not in src, '异步受理不该再压 190 秒同步等待'
    # 后端读超时是 180s：等待文案必须如实说「后台仍在生成」，别让用户重生成第二份
    assert Config.AI_DOC_TIMEOUT >= 180
    assert '仍在后台生成' in src


# ── ③ 删会话解绑记忆来源 ─────────────────────────────────────

def test_delete_conversation_unbinds_memory_and_artifact(ctx):
    from agent.models import AgentArtifact, AgentMemoryItem
    from agent.store import create_conversation, ensure_default_agent, save_artifact

    c = ctx['c']
    tok = _register(c, 'ag812_d1')
    with ctx['app'].app_context():
        user = _user('ag812_d1')
        agent = ensure_default_agent(user)
        conv = create_conversation(user, agent, '解绑用例')
        mem = AgentMemoryItem(agent_id=agent.id, kind='goal', content='我想考研',
                              source='chat', source_conversation_id=conv.id)
        art = save_artifact(user, 'advice', '产物', '正文', agent=agent,
                            conversation_id=conv.id)
        from database import db
        db.session.add(mem)
        db.session.commit()
        mem_id, art_id, cid = mem.id, art.id, conv.id

    r = c.delete('/api/agent/conversations/%d' % cid, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()

    with ctx['app'].app_context():
        from database import db
        still = db.session.get(AgentMemoryItem, mem_id)
        assert still is not None, '记忆不该跟着会话删掉（那句话仍然有效）'
        assert still.source_conversation_id is None
        assert db.session.get(AgentArtifact, art_id).conversation_id is None
        db.session.remove()


def test_memory_fk_is_set_null():
    """库级兜底：模型声明的 FK 必须与迁移 0068 同形（DBA/原生 SQL 删会话也不炸）。"""
    from agent.models import AgentMemoryItem
    fks = list(AgentMemoryItem.__table__.c.source_conversation_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].ondelete == 'SET NULL'


# ── ④ 学习助手排除 Agent 会话 ────────────────────────────────

def test_learning_list_excludes_agent_conversations(ctx):
    from agent.store import create_conversation, ensure_default_agent

    c = ctx['c']
    tok = _register(c, 'ag812_l1')
    with ctx['app'].app_context():
        user = _user('ag812_l1')
        agent = ensure_default_agent(user)
        agent_conv = create_conversation(user, agent, 'Agent 会话')
        agent_cid = agent_conv.id

    r = c.post('/api/learning/ai-conversations', json={'title': '学习助手会话'},
               headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    learn_cid = r.get_json()['conversation']['id']

    r = c.get('/api/learning/ai-conversations', headers=_auth(tok))
    ids = [it['id'] for it in r.get_json()['items']]
    assert learn_cid in ids
    assert agent_cid not in ids, 'Agent 会话不该混进学习助手历史'


def test_learning_refuses_agent_conversation(ctx):
    from agent.store import create_conversation, ensure_default_agent
    from database.models import AiChatConversation

    c = ctx['c']
    tok = _register(c, 'ag812_l2')
    with ctx['app'].app_context():
        user = _user('ag812_l2')
        agent = ensure_default_agent(user)
        cid = create_conversation(user, agent, 'Agent 会话').id

    # 详情：不暴露存在性
    assert c.get('/api/learning/ai-conversations/%d/messages' % cid,
                 headers=_auth(tok)).status_code == 404
    # 续聊（流式 + 非流式）：一律拒绝，别把学习助手底座接到 Agent 人设的历史上
    r = c.post('/api/learning/ai-chat/stream',
               json={'message': '继续', 'conversation_id': cid}, headers=_auth(tok))
    assert r.status_code == 404
    assert 'Agent 工作台' in r.get_json()['message']
    r = c.post('/api/learning/ai-chat',
               json={'messages': [{'role': 'user', 'content': '继续'}],
                     'conversation_id': cid}, headers=_auth(tok))
    assert r.status_code == 404
    # 删除：本域不再允许删 Agent 会话（记忆/产物解绑由 Agent 侧统一负责）
    assert c.delete('/api/learning/ai-conversations/%d' % cid,
                    headers=_auth(tok)).status_code == 404
    with ctx['app'].app_context():
        from database import db
        assert db.session.get(AiChatConversation, cid) is not None
        db.session.remove()


# ── ⑤ 限流按用户分桶 ────────────────────────────────────────

def test_rate_limit_key_buckets_by_user(ctx):
    from utils.security import rate_limit_key

    c = ctx['c']
    tok_a = _register(c, 'ag812_r1')
    tok_b = _register(c, 'ag812_r2')
    ua = _user('ag812_r1').id
    ub = _user('ag812_r2').id

    app = ctx['app']
    with app.test_request_context(headers={'Authorization': 'Bearer %s' % tok_a}):
        assert rate_limit_key() == 'user:%d' % ua
    with app.test_request_context(headers={'Authorization': 'Bearer %s' % tok_b}):
        # 同一出口 IP（测试环境同为 127.0.0.1）下两个用户互不挤占
        assert rate_limit_key() == 'user:%d' % ub
    with app.test_request_context():
        assert rate_limit_key().startswith('ip:')
    with app.test_request_context(headers={'Authorization': 'Bearer not-a-jwt'}):
        # 令牌无效按匿名计数：限流只分桶，鉴权结论仍由 verify_token 给 401
        assert rate_limit_key().startswith('ip:')


def test_ai_rate_limit_tiers_pinned():
    """三档阈值钉死；生成一档沿用全站成本闸门（不在本批放宽）。"""
    import io
    import os
    from utils.security import RateLimitConfig

    assert RateLimitConfig.AI_CHAT == '20 per minute'
    assert RateLimitConfig.AI_SUGGEST == '6 per minute'
    assert RateLimitConfig.AI_GENERATE == '3 per minute'

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, 'agent/routes.py'), encoding='utf-8') as f:
        src = f.read()
    for route, tier in (('/agent/suggestions', 'AI_SUGGEST'),
                        ('/agent/chat', 'AI_CHAT'),
                        ('/agent/chat/stream', 'AI_CHAT'),
                        ('/agent/generate', 'AI_GENERATE')):
        head = src.index("@api_agent_bp.route('%s'" % route)
        seg = src[head:head + 300]
        # v8.13：suggestions 的装饰器多了 exempt_when（ai=0 不放行），故只钉到「用了哪一档」
        assert '@limiter.limit(RateLimitConfig.%s' % tier in seg, (route, tier)
