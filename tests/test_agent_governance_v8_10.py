# -*- coding: utf-8 -*-
"""v8.10 治理批回归：默认位唯一性、停用/恢复闭环、额度口径、分享回收。

覆盖五组（都是 v8.9 留下的尾）：

1. **默认唯一**：数据库层部分唯一索引挡「两个默认」（迁移 0066）；
2. **停用/恢复**：`restore_profile` 是「停用后想用回原名」的唯一出口，
   名额满时如实拒绝；
3. **额度**：`/agent/status` 回传当日余额；降级回复**不扣**额度（先扣后判是
   v8.9 的旧口径）；
4. **会话归属**：切 Agent 后拿旧会话 id 续聊 → 404（只验 user_id 会把 A 的
   人设接到 B 的历史上）；一键生成的 `conversation_id` 也要校验归属；
5. **分享回收**：我分享过的可查、可撤回（社区帖同步软删）、24 小时内重复分享
   复用上一篇、过期链接惰性清理。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。跨 app_context
只用主键整数——对象在 teardown/commit 后会 detached/expired，读属性会炸。
"""
import datetime

import pytest
from sqlalchemy.exc import IntegrityError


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
        db.session.remove()


_TOKENS = {}


def _register(c, name, role='student'):
    r = c.post('/api/register', json={'username': name, 'password': 'ag90-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    tok = r.get_json()['token']
    _TOKENS[name] = tok
    return tok


def _token_of(ctx, username):
    """跨 app_context 只带主键，但 HTTP 请求要 token：注册时留一份，避免为了
    拿 token 再读一遍 User 对象（commit 后对象已 expired）。"""
    return _TOKENS[username]


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _stub_chat(monkeypatch, chunks):
    """替身 chat_stream_iter：engine 是函数级 import，打 services 真源即生效。"""
    import ai_service.services as svc

    def fake(messages, system):
        for c in chunks:
            yield c
    monkeypatch.setattr(svc, 'chat_stream_iter', fake)


def _stub_suggest(monkeypatch, items=None):
    import ai_service.services as svc

    def fake(session, context_text):
        return list(items or ['桩：复习行列式'])
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', fake)


# ── ① 默认位唯一 ─────────────────────────────────────────────

def test_default_flag_unique_at_db_level(ctx):
    from agent.store import create_profile, ensure_default_agent
    from database import db
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_def')
        u = _user('ag90_s_def')
        first = ensure_default_agent(u)
        second, err = create_profile(u, '第二助手')
        assert err is None and first.is_default and not second.is_default
        # 绕过服务层直接置第二个默认 → 部分唯一索引必须挡住
        second.is_default = True
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


# ── ② 停用 / 恢复 ────────────────────────────────────────────

def test_restore_profile_roundtrip(ctx):
    from agent.store import (create_profile, disable_profile, ensure_default_agent,
                             list_profiles, restore_profile)
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_restore')
        u = _user('ag90_s_restore')
        ensure_default_agent(u)
        tmp, err = create_profile(u, '临时助手')
        assert err is None
        tmp_id = tmp.id
        disable_profile(u, tmp_id)
        assert all(p['id'] != tmp_id for p in list_profiles(u)), '默认口径不含停用行'
        all_items = list_profiles(u, include_disabled=True)
        assert any(p['id'] == tmp_id and p['status'] == 'disabled' for p in all_items)
        back, err = restore_profile(u, tmp_id)
        assert err is None and back.status == 'active' and not back.is_default
        none_agent, err = restore_profile(u, 999999)
        assert none_agent is None and err == 'Agent 不存在'


def test_restore_rejected_when_cap_reached(ctx):
    from agent.store import (create_profile, disable_profile, ensure_default_agent,
                             restore_profile)
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_cap')
        u = _user('ag90_s_cap')
        ensure_default_agent(u)
        created = []
        for i in range(4):                       # 默认 + 4 = 5（上限）
            item, err = create_profile(u, '助手%d' % i)
            assert err is None, err
            created.append(item.id)
        victim = created[0]
        disabled, err = disable_profile(u, victim)
        assert err is None and disabled.status == 'disabled'
        _, err = create_profile(u, '补位助手')    # 名额又被占满
        assert err is None, err
        blocked, err = restore_profile(u, victim)
        assert blocked is None and '最多' in err, '名额满时应如实拒绝，不得静默挤人'


def test_ensure_default_after_disabling_all(ctx):
    """全停用后再进工作台：必须补一个默认，且不能撞「名称唯一含停用行」。"""
    from agent.store import create_profile, disable_profile, ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_redefault')
        u = _user('ag90_s_redefault')
        first = ensure_default_agent(u)          # 学习助手（默认）
        second, err = create_profile(u, '二号助手')
        assert err is None
        disable_profile(u, first.id)
        disable_profile(u, second.id)
        again = ensure_default_agent(u)          # 原名被停用行占着 → 加序号，不 500
        assert again is not None and again.name == '学习助手2', again.name
        assert again.is_default and again.status == 'active'


# ── ③ 额度口径 ──────────────────────────────────────────────

def test_status_returns_quota(ctx):
    from database.models import AiQuota
    from database import db
    c = ctx['c']
    tok = _register(c, 'ag90_s_quota')
    r = c.get('/api/agent/status', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    quota = r.get_json()['quota']
    assert quota['unlimited'] is False and quota['daily_limit'] >= 1
    assert quota['remaining'] == quota['daily_limit'] - quota['used_today']
    with ctx['app'].app_context():
        u = _user('ag90_s_quota')
        row = db.session.get(AiQuota, u.id)
        assert row is None or row.used_today == 0, '只是看状态，不该扣额度'


def test_degraded_chat_charges_no_quota(ctx, monkeypatch):
    from database.models import AiQuota, AiUsageLog
    from database import db
    c = ctx['c']
    tok = _register(c, 'ag90_s_degrade')
    _stub_chat(monkeypatch, ['【AI 服务暂不可用，以下为系统自动建议】', '先看错题。'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '今天学什么'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['degraded'] is True
    with ctx['app'].app_context():
        u = _user('ag90_s_degrade')
        quota = db.session.get(AiQuota, u.id)
        assert quota is None or (quota.used_today or 0) == 0, '降级回复不该扣额度'
        assert AiUsageLog.query.filter_by(user_id=u.id, action='agent_chat',
                                          status='degraded').count() == 1, '成本仍要留痕'
    # 真拿到模型输出时照旧扣一次
    _stub_chat(monkeypatch, ['先复习行列式。'])
    r2 = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '再来一次'})
    assert r2.status_code == 200 and r2.get_json()['degraded'] is False
    with ctx['app'].app_context():
        u = _user('ag90_s_degrade')
        assert db.session.get(AiQuota, u.id).used_today == 1


# ── ④ 会话归属 ──────────────────────────────────────────────

def test_chat_rejects_conversation_of_other_agent(ctx):
    from agent.store import create_conversation, create_profile, ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_conv')
        u = _user('ag90_s_conv')
        a = ensure_default_agent(u)
        b, err = create_profile(u, '另一个助手')
        assert err is None
        conv_id, b_id = create_conversation(u, a, '甲的会话').id, b.id
    # 切到 b 却拿 a 的会话 id 续聊：必须 404（此判定在模型调用之前，无需打桩）
    r = ctx['c'].post('/api/agent/chat', headers=_auth(_token_of(ctx, 'ag90_s_conv')),
                      json={'agent_id': b_id, 'conversation_id': conv_id,
                            'message': '继续'})
    assert r.status_code == 404, r.get_json()


def test_generate_validates_conversation_owner(ctx, monkeypatch):
    from agent.models import AgentArtifact
    from agent.store import create_conversation, create_profile, ensure_default_agent
    _stub_suggest(monkeypatch)
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_gen')
        u = _user('ag90_s_gen')
        a = ensure_default_agent(u)
        b, err = create_profile(u, '生成助手')
        assert err is None
        conv_a = create_conversation(u, a, '甲的会话').id
        conv_b = create_conversation(u, b, '乙的会话').id
        b_id, u_id = b.id, u.id
    tok = _token_of(ctx, 'ag90_s_gen')
    # 归因指向别的 Agent 的会话 → 丢弃归因，但产物照常生成
    r = ctx['c'].post('/api/agent/generate', headers=_auth(tok),
                      json={'agent_id': b_id, 'kind': 'advice',
                            'conversation_id': conv_a})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body['artifact']['conversation_id'] is None, '脏归因不得落到产物上'
    assert body['artifact']['origin'] == 'oneshot'
    # 同一个 Agent 的会话 → 归因保留
    r2 = ctx['c'].post('/api/agent/generate', headers=_auth(tok),
                       json={'agent_id': b_id, 'kind': 'advice',
                             'conversation_id': conv_b})
    assert r2.status_code == 201, r2.get_json()
    assert r2.get_json()['artifact']['conversation_id'] == conv_b
    with ctx['app'].app_context():
        assert AgentArtifact.query.filter_by(user_id=u_id, status='draft').count() == 2


# ── ⑤ 分享回收 ──────────────────────────────────────────────

def test_my_shares_and_revoke(ctx):
    from agent.share import (fork_profile, list_my_shares, share_profile_to_community)
    from agent.store import create_profile, ensure_default_agent
    from database import db
    from database.models import CommunityPost
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_share')
        owner = _user('ag90_s_share')
        ensure_default_agent(owner)
        src, err = create_profile(owner, '回收助手', '耐心讲解', 'learning')
        assert err is None
        share, err = share_profile_to_community(owner, src)
        assert err is None and share.post_id
        post_id, owner_id = share.post_id, owner.id
        items = list_my_shares(owner)
        assert len(items) == 1 and items[0]['kind'] == 'profile'
        assert not items[0]['revoked'] and not items[0]['expired']
    tok = _token_of(ctx, 'ag90_s_share')
    r = ctx['c'].get('/api/agent/shares', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    sid = r.get_json()['items'][0]['id']
    r2 = ctx['c'].delete('/api/agent/shares/%d' % sid, headers=_auth(tok))
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json()['item']['post_retracted'] is True
    with ctx['app'].app_context():
        post = db.session.get(CommunityPost, post_id)
        assert post is not None and post.deleted, '社区帖必须同步软删'
        assert list_my_shares(_user('ag90_s_share')) == [], '撤回后不该再出现'
        gone, err = fork_profile(_user('ag90_s_share'), post_id)
        assert gone is None and '不是 Agent 模板' in err
    r3 = ctx['c'].delete('/api/agent/shares/%d' % sid, headers=_auth(tok))
    assert r3.status_code == 404, '重复撤回按不存在处理'


def test_share_reuses_post_within_window(ctx):
    from agent.share import share_artifact_to_community, share_profile_to_community
    from agent.store import create_profile, ensure_default_agent, save_artifact
    from database.models import CommunityPost
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_reuse')
        u = _user('ag90_s_reuse')
        ensure_default_agent(u)
        agent, err = create_profile(u, '复用助手')
        assert err is None
        s1, err = share_profile_to_community(u, agent)
        assert err is None
        s2, err = share_profile_to_community(u, agent)
        assert err is None and s2.id == s1.id, '24 小时内重复分享复用上一篇'
        assert CommunityPost.query.filter_by(author_id=u.id).count() == 1
        art = save_artifact(u, 'summary', '复用文档', '# 摘要\n正文')
        a1, err = share_artifact_to_community(u, art)
        assert err is None
        a2, err = share_artifact_to_community(u, art)
        assert err is None and a2.id == a1.id
        assert CommunityPost.query.filter_by(author_id=u.id).count() == 2


def test_expired_share_cleanup(ctx):
    from agent.models import AgentShare
    from agent.share import cleanup_expired, create_artifact_link, read_shared
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from utils.timeutil import utcnow
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag90_s_expire')
        u = _user('ag90_s_expire')
        ensure_default_agent(u)
        art = save_artifact(u, 'summary', '过期文档', '# 摘要\n正文')
        share, err = create_artifact_link(u, art, hours=1)
        assert err is None and share.token
        share_id, token = share.id, share.token
        # 造一条 30 天前就过期的记录：留存期（7 天）之外，该被清理
        share.expires_at = utcnow() - datetime.timedelta(days=30)
        db.session.commit()
        assert cleanup_expired() >= 1
        assert db.session.get(AgentShare, share_id) is None
        payload, err = read_shared(token)
        assert payload is None and '失效' in err
