# -*- coding: utf-8 -*-
"""v8.14 回归：建议结构化 + 反馈闭环 + 一键采纳（P1-1）。

1. **结构化**：`GET /agent/suggestions` 的 `items` 是对象数组（text/why/action/
   estimate_min/kp_id/cta/signature），另给 `texts` 作一版兼容；规则建议的 `why`
   只引用快照里出现过的字段（如「今日未打卡，近 7 天有 N 天」）。
2. **反馈**：`POST /agent/suggestions/feedback` 按 `(agent_id, signature)` 去重，
   同一签名重复反馈只覆盖 verdict；「不感兴趣」的建议下次生成被排除；全被排除时
   回落规则建议（兜底列表必须非空）。
3. **采纳**：`POST /agent/suggestions/adopt` 只收 practice/review，落成「今日任务」
   且同一天同标题只建一条（与 `today.py::api_daily_task_batch` 同口径）；另两档
   回 400（那是前端动作，不进写库路径）。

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
    r = c.post('/api/register', json={'username': name, 'password': 'ag814-pw-123',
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


def _read(rel):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


def _daily_titles(user_id, day):
    from database.models import DailyTask
    return [t.title for t in DailyTask.query.filter_by(user_id=user_id, day=day).all()]


# ── ① 结构化 ─────────────────────────────────────────────────

def test_rule_items_are_structured(ctx):
    """ai=0：规则建议也是对象，why 来自快照字段，签名可回传。"""
    c = ctx['c']
    tok = _register(c, 'ag814_s1')
    data = c.get('/api/agent/suggestions', query_string={'ai': 0},
                 headers=_auth(tok)).get_json()
    assert data['items'], '新用户至少有规则兜底建议'
    item = data['items'][0]
    for key in ('text', 'why', 'action', 'estimate_min', 'kp_id', 'cta', 'signature'):
        assert key in item, '建议条目缺少字段 %s' % key
    assert item['action'] in ('practice', 'review', 'generate', 'ask')
    assert item['cta'].get('type') in ('daily_task', 'generate', 'chat')
    assert 5 <= item['estimate_min'] <= 120
    assert item['signature'] == data['items'][0]['signature']
    # 兼容一版：texts 与 items 同序同文
    assert data['texts'] == [i['text'] for i in data['items']]
    # 未打卡时规则建议的 why 必须引用快照里的数字（不许编造）
    if any('打卡' in i['text'] for i in data['items']):
        why = [i['why'] for i in data['items'] if '打卡' in i['text']][0]
        assert '近 7 天有' in why


def test_model_items_are_wrapped(ctx, monkeypatch):
    """模型回字符串数组 → 我域包装成对象，action 按文案推断。"""
    c = ctx['c']
    tok = _register(c, 'ag814_s2')
    _stub_suggest(monkeypatch, ('清理到期复习 8 道', '给全班布置一份讲义生成'))
    data = c.get('/api/agent/suggestions', headers=_auth(tok)).get_json()
    assert data['source'] == 'ai'
    assert [i['text'] for i in data['items']] == ['清理到期复习 8 道',
                                                 '给全班布置一份讲义生成']
    assert data['items'][0]['action'] == 'review'
    assert data['items'][1]['action'] == 'generate'
    assert data['items'][0]['why'] == '', '模型给不出快照数字时 why 留空，不编造'


# ── ② 反馈闭环 ───────────────────────────────────────────────

def test_feedback_upsert_and_verdict_check(ctx):
    c = ctx['c']
    tok = _register(c, 'ag814_f1')
    r = c.post('/api/agent/suggestions/feedback', headers=_auth(tok),
               json={'verdict': '不感兴趣'})
    assert r.status_code == 400, '非法 verdict 必须拒绝'
    r = c.post('/api/agent/suggestions/feedback', headers=_auth(tok),
               json={'verdict': 'useless'})
    assert r.status_code == 400, '缺签名又缺标题 → 400'

    title = '桩：清理到期复习 8 道'
    r1 = c.post('/api/agent/suggestions/feedback', headers=_auth(tok),
                json={'verdict': 'useless', 'title': title})
    assert r1.status_code == 200, r1.get_json()
    sig = r1.get_json()['signature']
    assert sig
    # 同签名换 verdict：只覆盖，不新增行
    r2 = c.post('/api/agent/suggestions/feedback', headers=_auth(tok),
                json={'verdict': 'useful', 'signature': sig, 'title': title})
    assert r2.get_json()['signature'] == sig
    with ctx['app'].app_context():
        from agent.models import AgentSuggestFeedback
        rows = AgentSuggestFeedback.query.filter_by(signature=sig).all()
        assert len(rows) == 1 and rows[0].verdict == 'useful'


def test_useless_items_excluded_from_next_generation(ctx, monkeypatch):
    """点过「不感兴趣」的模型建议，下次生成不再出现；全被排除时回落规则。"""
    c = ctx['c']
    tok = _register(c, 'ag814_f2')
    text = '桩：给薄弱知识点安排一次专题训练'
    _stub_suggest(monkeypatch, (text, '桩：清理到期复习 8 道'))
    r = c.post('/api/agent/suggestions/feedback', headers=_auth(tok),
               json={'verdict': 'useless', 'title': text})
    assert r.status_code == 200

    data = c.get('/api/agent/suggestions', headers=_auth(tok)).get_json()
    assert data['source'] == 'ai'
    assert [i['text'] for i in data['items']] == ['桩：清理到期复习 8 道'], \
        '负反馈建议不得再出现在模型结果里'

    # 模型只回被排除那一条 → 自家规则兜底（非空），且仍算一次真外呼
    _stub_suggest(monkeypatch, (text,))
    data2 = c.get('/api/agent/suggestions', headers=_auth(tok)).get_json()
    assert data2['source'] == 'rule'
    assert data2['items'], '兜底不能是空列表'


# ── ③ 一键采纳 ───────────────────────────────────────────────

def test_adopt_practice_lands_daily_task_idempotent(ctx):
    c = ctx['c']
    tok = _register(c, 'ag814_a1')
    uid = _user('ag814_a1').id
    from utils.timeutil import local_today
    day = local_today()
    info = c.get('/api/agent/suggestions', query_string={'ai': 0},
                 headers=_auth(tok)).get_json()
    item = [i for i in info['items'] if i['action'] in ('practice', 'review')][0]
    body = {'action': item['action'], 'text': item['text'],
            'signature': item['signature'], 'estimate_min': item['estimate_min']}
    r = c.post('/api/agent/suggestions/adopt', headers=_auth(tok), json=body)
    assert r.status_code == 200, r.get_json()
    out = r.get_json()
    assert out['target'] == 'daily_task' and out['added'] is True
    assert out['title'] == item['text']
    with ctx['app'].app_context():
        assert _daily_titles(uid, day) == [item['text']]
    # 再点一次：不建第二条同名任务
    r2 = c.post('/api/agent/suggestions/adopt', headers=_auth(tok), json=body)
    assert r2.status_code == 200 and r2.get_json()['added'] is False
    with ctx['app'].app_context():
        assert _daily_titles(uid, day) == [item['text']]


def test_adopt_rejects_frontend_actions(ctx):
    """ask/generate 是前端动作，不进写库路径；脏 action 回 400 不静默成功。"""
    c = ctx['c']
    tok = _register(c, 'ag814_a2')
    for action in ('ask', 'generate', 'bogus'):
        r = c.post('/api/agent/suggestions/adopt', headers=_auth(tok),
                   json={'action': action, 'text': '随便一条'})
        assert r.status_code == 400, action
    r = c.post('/api/agent/suggestions/adopt', headers=_auth(tok),
               json={'action': 'practice', 'text': '   '})
    assert r.status_code == 400


def test_other_agent_feedback_404(ctx):
    c = ctx['c']
    tok = _register(c, 'ag814_o1')
    other = _register(c, 'ag814_o2')
    data = c.get('/api/agent/suggestions', query_string={'ai': 0},
                 headers=_auth(tok)).get_json()
    aid = data['items'] and c.get('/api/agent/profiles',
                                  headers=_auth(tok)).get_json()['items'][0]['id']
    for path, body in (('/api/agent/suggestions/feedback',
                        {'agent_id': aid, 'verdict': 'useful', 'title': 'x'}),
                       ('/api/agent/suggestions/adopt',
                        {'agent_id': aid, 'action': 'practice', 'text': 'x'})):
        r = c.post(path, headers=_auth(other), json=body)
        assert r.status_code == 404, path


# ── ④ 前端出口（静态口径）────────────────────────────────────

def test_workspace_suggestion_actions():
    src = _read('frontend/src/views/AgentWorkspace.vue')
    assert '/api/agent/suggestions/feedback' in src, '建议卡没有接「不感兴趣」'
    assert '/api/agent/suggestions/adopt' in src, '建议卡没有接「采纳」'
    assert 'suggest-list' in src
    assert '加入今日任务' in src or '已加入今日任务' in src
