# -*- coding: utf-8 -*-
"""v8.16 回归：记忆治理（P1-3：注入取最新 / 逐条接口 / 可关抽取 / 抽取回执）。

1. **注入顺序**：`memory.list_items` 改为每类内 `updated_at desc, id desc`，
   `build_snapshot` 每类取前 3 条即**最新** 3 条——此前按最旧在前取前 3，
   用户最近说的目标永远进不了提示词（本项是评估文档点名的「最影响效果的 bug」）。
2. **逐条接口**：`GET/POST /agent/profiles/<id>/memories`、
   `PATCH/DELETE .../memories/<mid>`，带 source / conversation_id / 时间。
3. **可关抽取**：`agent_profile.memory_enabled`（迁移 0070）关掉后不再从对话抽取，
   已有条目照常注入、照常可手改；响应 `memories_added` 为空。
4. **抽取回执**：对话响应带 `memories_added`（流式在 `done` 事件里），前端可当场撤销。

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
    r = c.post('/api/register', json={'username': name, 'password': 'ag815m-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _aid(tok, c):
    return c.get('/api/agent/profiles', headers=_auth(tok)).get_json()['items'][0]['id']


def _stub_run(monkeypatch, reply='稳'):
    def fake(user, agent, window, system):
        return {'reply': reply, 'steps': 1, 'tools': [], 'exhausted': False}
    monkeypatch.setattr('agent.session.run', fake)


def _read(rel):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


# ── ① 注入顺序：最新在前、取最新 3 条 ───────────────────────

def test_list_items_and_summary_are_newest_first(ctx):
    from agent.memory import add_item, list_items
    from agent.store import ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag815m_o1')
        u = _user('ag815m_o1')
        agent = ensure_default_agent(u)
        for i in range(1, 5):
            add_item(agent, 'goal', '目标%d' % i)
        items = [m['content'] for m in list_items(agent, 'goal')]
        assert items == ['目标4', '目标3', '目标2', '目标1'], \
            '每类内必须最新在前（此前是最旧在前）'

        from agent.context import build_snapshot
        text, _ = build_snapshot(u, agent)
        assert '目标4' in text and '目标3' in text and '目标2' in text
        assert '目标1' not in text, '只注入最新 3 条，最旧那条不该进提示词'


# ── ② 逐条接口 ───────────────────────────────────────────────

def test_memories_crud_endpoints(ctx):
    c = ctx['c']
    tok = _register(c, 'ag815m_c1')
    other = _register(c, 'ag815m_c2')
    aid = _aid(tok, c)

    r = c.get(f'/api/agent/profiles/{aid}/memories', headers=_auth(tok))
    assert r.status_code == 200
    assert r.get_json()['memory_enabled'] is True

    r = c.post(f'/api/agent/profiles/{aid}/memories', headers=_auth(tok),
               json={'kind': 'goal', 'content': '我的目标是过六级'})
    assert r.status_code == 201, r.get_json()
    item = r.get_json()['item']
    assert item['kind'] == 'goal' and item['source'] == 'manual'
    assert item['content'] == '我的目标是过六级'

    # 重复添加：幂等返回旧行，不刷第二条
    r2 = c.post(f'/api/agent/profiles/{aid}/memories', headers=_auth(tok),
                json={'kind': 'goal', 'content': '我的目标是过六级'})
    assert r2.get_json()['item']['id'] == item['id']

    r = c.patch(f'/api/agent/profiles/{aid}/memories/{item["id"]}', headers=_auth(tok),
                json={'content': '我的目标是过六级 500 分'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['item']['content'] == '我的目标是过六级 500 分'

    # 非法类型 / 过短内容
    assert c.post(f'/api/agent/profiles/{aid}/memories', headers=_auth(tok),
                  json={'kind': 'bogus', 'content': '随便'}).status_code == 400
    assert c.post(f'/api/agent/profiles/{aid}/memories', headers=_auth(tok),
                  json={'kind': 'goal', 'content': 'x'}).status_code == 400

    # 他人 Agent：不暴露存在性
    assert c.get(f'/api/agent/profiles/{aid}/memories',
                 headers=_auth(other)).status_code == 404

    r = c.delete(f'/api/agent/profiles/{aid}/memories/{item["id"]}',
                 headers=_auth(tok))
    assert r.status_code == 200
    r = c.delete(f'/api/agent/profiles/{aid}/memories/{item["id"]}',
                 headers=_auth(tok))
    assert r.status_code == 404


# ── ③ 可关抽取 + ④ 抽取回执 ──────────────────────────────────

def test_memory_switch_and_added_receipt(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag815m_s1')
    aid = _aid(tok, c)
    uid = _user('ag815m_s1').id
    msg = '我的目标是考研上岸'

    # 打开（默认）：对话后回执里有新条目
    _stub_run(monkeypatch)
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'agent_id': aid, 'message': msg})
    assert r.status_code == 200, r.get_json()
    added = r.get_json()['memories_added']
    assert len(added) == 1 and added[0]['kind'] == 'goal', '抽取回执要带出新增条目'

    # 关掉自动沉淀：新 Agent 再聊同样的话不再新增
    r = c.put(f'/api/agent/profiles/{aid}', headers=_auth(tok),
              json={'memory_enabled': False})
    assert r.status_code == 200 and r.get_json()['item']['memory_enabled'] is False
    with ctx['app'].app_context():
        from agent.models import AgentMemoryItem
        n0 = AgentMemoryItem.query.filter_by(agent_id=aid).count()
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'agent_id': aid, 'message': '我的目标是出国留学'})
    assert r.get_json()['memories_added'] == [], '关掉后不再抽取'
    with ctx['app'].app_context():
        from agent.models import AgentMemoryItem
        assert AgentMemoryItem.query.filter_by(agent_id=aid).count() == n0

    # 已有条目照常可读（关掉不等于清空）
    items = c.get(f'/api/agent/profiles/{aid}/memories',
                  headers=_auth(tok)).get_json()['items']
    assert [m['content'] for m in items] == ['我的目标是考研上岸']
    assert items[0]['source'] == 'chat' and items[0]['conversation_id']


# ── ⑤ 前端出口（静态口径）────────────────────────────────────

def test_frontend_memory_panel():
    src = _read('frontend/src/views/AgentWorkspace.vue')
    assert '/memories' in src, '记忆面板没有接逐条接口'
    assert 'function loadMemories' in src
    assert 'function memSourceLabel' in src and '来自对话' in src
    assert 'memory_enabled' in src and '随对话自动沉淀' in src
    assert 'function undoMemory' in src and '本轮新记住' in src
    assert 'memoryState' not in src, '本地整类数组已废弃，不该再留两套写入口'
