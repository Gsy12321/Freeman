# -*- coding: utf-8 -*-
"""v8.13 回归：建议入口首屏零成本（P0-1）+ 学习助手给 Agent 会话一个去处（P0-5 第 4 条）。

1. **建议首屏零成本**：`GET /agent/suggestions?ai=0` 只回 `build_snapshot` 现算的规则
   建议——不解析模型、不写 `AiUsageLog`、不占日限额；工作台进页自动拉一次走这条，
   用户点「换个建议」才用默认 `ai=1` 真调模型。
2. **前端出口**：工作台中列顶部有「今日建议」卡（点一条填进输入框、可展开全部、
   可看依据与额度），页头同时显示建议额度；`AIChatDialog` 收到「该会话属于 Agent
   工作台」时给一个跳转按钮而不是让用户反复重试。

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
    r = c.post('/api/register', json={'username': name, 'password': 'ag813-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _stub_suggest(monkeypatch, items=('桩：复学矩阵乘法 5 题',)):
    import ai_service.services as svc
    calls = []

    def fake(session, context_text):
        calls.append(context_text)
        return list(items)
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', fake)
    return calls


def _seed_suggest_logs(user_id, n):
    from database import db
    from database.models import AiUsageLog
    for _ in range(n):
        db.session.add(AiUsageLog(user_id=user_id, action='agent_suggest'))
    db.session.commit()


def _suggest_log_count(user_id):
    from database.models import AiUsageLog
    return AiUsageLog.query.filter_by(user_id=user_id, action='agent_suggest').count()


# ── ① 建议首屏零成本 ──────────────────────────────────────────

def test_rule_only_does_not_call_model(ctx, monkeypatch):
    """ai=0：不进模型、不计数，只回规则建议与额度现状。"""
    c = ctx['c']
    tok = _register(c, 'ag813_s1')
    calls = _stub_suggest(monkeypatch)
    uid = _user('ag813_s1').id

    r = c.get('/api/agent/suggestions', query_string={'ai': 0}, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    data = r.get_json()
    assert data['source'] == 'rule'
    assert data['quota']['daily_limit'] > 0
    assert calls == [], 'ai=0 不该外呼模型'
    assert _suggest_log_count(uid) == 0

    # 再拉多少次都还是零成本、零计数
    for _ in range(3):
        assert c.get('/api/agent/suggestions', query_string={'ai': 0},
                     headers=_auth(tok)).status_code == 200
    assert calls == []
    assert _suggest_log_count(uid) == 0


def test_refresh_uses_model_and_counts(ctx, monkeypatch):
    """默认（ai=1）：真外呼一次、记一条用量，source=ai。"""
    c = ctx['c']
    tok = _register(c, 'ag813_s2')
    calls = _stub_suggest(monkeypatch)
    uid = _user('ag813_s2').id

    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    data = r.get_json()
    assert data['source'] == 'ai'
    # v8.14：items 升级为对象数组，文案取 text；texts 留一版兼容
    assert data['items'][0]['text'] == '桩：复学矩阵乘法 5 题'
    assert data['texts'][0] == '桩：复学矩阵乘法 5 题'
    assert len(calls) == 1
    assert _suggest_log_count(uid) == 1
    assert data['quota']['used_today'] == 1


def test_rule_only_ignores_daily_limit(ctx, monkeypatch):
    """日上限只约束真外呼：超限后 ai=0 仍是规则建议且不带 notice（不是错误态）。"""
    c = ctx['c']
    tok = _register(c, 'ag813_s3')
    calls = _stub_suggest(monkeypatch)
    uid = _user('ag813_s3').id
    _seed_suggest_logs(uid, 20)

    r = c.get('/api/agent/suggestions', query_string={'ai': 0}, headers=_auth(tok))
    data = r.get_json()
    assert data['source'] == 'rule'
    assert 'notice' not in data
    assert data['quota']['remaining'] == 0
    assert calls == []

    # 真外呼则按日限额回落并带 notice（不报错）
    r2 = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r2.status_code == 200
    assert r2.get_json()['source'] == 'rule'
    assert r2.get_json().get('notice')
    assert calls == []


# ── ② 前端出口（静态口径）────────────────────────────────────

def _read(rel):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


def test_workspace_has_suggestion_card():
    src = _read('frontend/src/views/AgentWorkspace.vue')
    assert '/api/agent/suggestions' in src, '工作台没有接建议端点（P0-1 的原始缺陷）'
    assert 'ai: withAi ? 1 : 0' in src, '进页必须走 ai=0 的零成本分支'
    assert '今日建议' in src
    # 建议额度并进页头（与对话额度并排）
    assert '建议 {{ suggest.quota.used_today }}' in src
    # 点建议填进输入框
    assert 'function useSuggestion' in src


def test_ai_chat_dialog_offers_agent_jump():
    src = _read('frontend/src/components/AIChatDialog.vue')
    assert '去 Agent 工作台' in src
    assert "router.push('/agent')" in src
    # 接住归属 404 时断掉旧会话 id，否则下一次还会打同一条已归属 Agent 的会话
    assert 'conversationId.value = null' in src
