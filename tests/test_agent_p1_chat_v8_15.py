# -*- coding: utf-8 -*-
"""v8.15 回归：对话体验补齐（P1-2：停止 / 重新生成 / 复制 / 编辑重发 / 失败可见）。

1. **停止落库**：流式生成器被关闭（前端点「停止」/关页面）时，已收到的片段要写进
   会话并计一次用量（模型真实跑过），日志记 `cancelled`——此前 `_settle` 不执行，
   用户看到半截文字、刷新后消失。
2. **失败可见**：异常路径落一条 `degraded` 的系统提示，会话里不再留「没有回答的
   提问」（非流式 500 与流式中断两条路径都要）。
3. **重新生成**：`retry=true` 不追加用户句（同一问再来一次），窗口直接用会话历史。
4. **编辑重发**：`POST /agent/conversations/<id>/truncate` 删掉该条之后的消息，
   脏参数回 400（按 0 处理等于清空整段会话）。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。
"""
import io
import os

import pytest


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
    r = c.post('/api/register', json={'username': name, 'password': 'ag815-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _stub_iter(monkeypatch, pieces=('第一段', '第二段'), boom=False):
    def fake(user, agent, window, system):
        if boom:
            raise RuntimeError('模型抖动')
        for p in pieces:
            yield ('delta', {'delta': p})
        yield ('done', {'reply': ''.join(pieces), 'steps': 1, 'tools': [],
                        'exhausted': False})
    monkeypatch.setattr('agent.session.iter_run', fake)
    return fake


def _conv_messages(uid, cid=None):
    from database.models import AiChatConversation
    q = AiChatConversation.query.filter_by(user_id=uid)
    conv = (q.filter_by(id=cid).first() if cid
            else q.order_by(AiChatConversation.id.desc()).first())
    return [(m.role, m.content, bool(m.degraded))
            for m in sorted(conv.messages, key=lambda x: x.id)]


def _read(rel):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


# ── ① 停止：半截回答落库并计一次用量 ─────────────────────────

def test_stream_close_persists_partial_and_charges(ctx, monkeypatch):
    from agent import engine
    from database import db
    from database.models import AiQuota, AiUsageLog
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag815_s1')
        u = _user('ag815_s1')
        from agent.store import ensure_default_agent
        agent = ensure_default_agent(u)
        _stub_iter(monkeypatch)
        out = engine.agent_chat_stream(u, agent, '你好')
        gen = out['gen']
        assert next(gen)['type'] == 'meta'
        ev = next(gen)
        assert ev['type'] == 'delta' and ev['delta'] == '第一段'
        gen.close()            # 模拟前端点「停止」/关页面

        db.session.expire_all()
        assert _conv_messages(u.id) == [('user', '你好', False),
                                        ('assistant', '第一段', False)], \
            '停止时已收到的片段必须落库（否则刷新即丢）'
        assert db.session.get(AiQuota, u.id).used_today == 1, \
            '模型真实跑过，停止也该计一次用量'
        # status 只有 success/degraded/fail 三档（CHECK 约束），停止用 action 后缀区分
        log = (AiUsageLog.query.filter_by(user_id=u.id, action='agent_chat:cancelled')
               .order_by(AiUsageLog.id.desc()).first())
        assert log is not None and log.status == 'success'


# ── ② 失败可见：异常落一条系统提示 ───────────────────────────

def test_chat_error_records_system_message(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag815_e1')
    uid = _user('ag815_e1').id

    def boom(user, agent, window, system):
        raise RuntimeError('模型抖动')
    monkeypatch.setattr('agent.session.run', boom)
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '会失败的提问'})
    assert r.status_code == 500
    with ctx['app'].app_context():
        rows = _conv_messages(uid)
    assert [x[0] for x in rows] == ['user', 'assistant'], \
        '异常时用户句已落库，必须补一条助手提示'
    assert '本轮服务异常' in rows[1][1] and rows[1][2] is True


def test_stream_error_records_system_message(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag815_e2')
    uid = _user('ag815_e2').id
    _stub_iter(monkeypatch, boom=True)
    r = c.post('/api/agent/chat/stream', headers=_auth(tok),
               json={'message': '流式也会失败'})
    text = r.get_data(as_text=True)
    assert '"type": "error"' in text
    with ctx['app'].app_context():
        rows = _conv_messages(uid)
    assert rows[-1][1] and '本轮服务异常' in rows[-1][1], '流式中断同样要留可见痕迹'


# ── ③ 重新生成：不追加用户句 ─────────────────────────────────

def test_retry_does_not_append_user_message(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag815_r1')
    uid = _user('ag815_r1').id
    _stub_iter(monkeypatch)
    r = c.post('/api/agent/chat/stream', headers=_auth(tok), json={'message': '第一问'})
    body = r.get_data(as_text=True)
    assert '"type": "done"' in body
    with ctx['app'].app_context():
        from database.models import AiChatConversation
        cid = AiChatConversation.query.filter_by(user_id=uid).first().id
        before = _conv_messages(uid, cid)
    assert [x[0] for x in before] == ['user', 'assistant']

    _stub_iter(monkeypatch, pieces=('重答',))
    r2 = c.post('/api/agent/chat/stream', headers=_auth(tok),
                json={'conversation_id': cid, 'retry': True, 'message': ''})
    assert r2.status_code == 200, r2.get_data(as_text=True)
    assert '"type": "done"' in r2.get_data(as_text=True)
    with ctx['app'].app_context():
        after = _conv_messages(uid, cid)
    assert [x[0] for x in after] == ['user', 'assistant', 'assistant'], \
        '重新生成不追加提问，只多一条回答'
    assert after[-1][1] == '重答'


# ── ④ 编辑重发：truncate 端点 ────────────────────────────────

def test_truncate_messages_endpoint(ctx):
    c = ctx['c']
    tok = _register(c, 'ag815_t1')
    other = _register(c, 'ag815_t2')
    uid = _user('ag815_t1').id
    with ctx['app'].app_context():
        from database import db
        from database.models import AiChatConversation, AiChatMessage
        from agent.store import ensure_default_agent
        u = _user('ag815_t1')
        agent = ensure_default_agent(u)
        conv = AiChatConversation(user_id=uid, title='截断用',
                                  context='agent#%d' % agent.id)
        db.session.add(conv)
        db.session.commit()
        for role, text in (('user', '一'), ('assistant', '二'), ('user', '三')):
            db.session.add(AiChatMessage(conversation_id=conv.id, role=role,
                                         content=text))
        db.session.commit()
        cid = conv.id
        first_id = sorted(conv.messages, key=lambda x: x.id)[0].id

    # 他人会话：不暴露存在性
    r = c.post(f'/api/agent/conversations/{cid}/truncate', headers=_auth(other),
               json={'after_message_id': 0})
    assert r.status_code == 404
    # 脏参数：拒绝而不是按 0 全清
    r = c.post(f'/api/agent/conversations/{cid}/truncate', headers=_auth(tok),
               json={'after_message_id': 'abc'})
    assert r.status_code == 400
    with ctx['app'].app_context():
        assert len(_conv_messages(uid, cid)) == 3, '脏参数不得删消息'

    r = c.post(f'/api/agent/conversations/{cid}/truncate', headers=_auth(tok),
               json={'after_message_id': first_id})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['deleted'] == 2
    with ctx['app'].app_context():
        assert _conv_messages(uid, cid) == [('user', '一', False)]
    # 幂等：再截一次没有可删的
    r2 = c.post(f'/api/agent/conversations/{cid}/truncate', headers=_auth(tok),
                json={'after_message_id': first_id})
    assert r2.get_json()['deleted'] == 0


# ── ⑤ 前端出口（静态口径）────────────────────────────────────

def test_workspace_chat_controls():
    src = _read('frontend/src/views/AgentWorkspace.vue')
    assert 'AbortController' in src, '对话没有中止能力（P1-2 的原始缺陷）'
    assert 'function stopChat' in src and '停止' in src
    assert 'function copyMessage' in src
    assert 'function regenerate' in src and '重新生成' in src
    assert 'function editResend' in src and '编辑重发' in src
    assert '/truncate' in src, '编辑重发没有走截断端点'
    assert 'retry' in src, '重新生成没有把 retry 传给后端'
