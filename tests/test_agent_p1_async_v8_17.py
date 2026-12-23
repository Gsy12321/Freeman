# -*- coding: utf-8 -*-
"""v8.17 P1-4 回归：生成异步化（受理即返回 + 占位产物 + 轮询 + 取消 + 回炉）。

七组用例对应评估文档 P1-4 的每一条改法与风险：

1. **受理即返回**：`POST /agent/generate/jobs` 回 202 且当场落一份 `generating`
   占位产物——请求断了也能在暂存区看到「这份在生成」，不再凭空冒稿。
2. **队列回填**：`process_once()` 跑完后正文落进同一份产物、`generating` 消失、
   扣一次额度、发一条通知（降级则既不扣也不发）。
3. **占位不可当成品**：空正文产物的「存入资料空间」必须 400，否则资料库会多出
   一份打不开的无正文资料。
4. **取消**：排队中的作业可取消，产物转 discarded，队列不再调模型。
5. **失败回炉**：AI 异常 attempts+1 回 pending（产物 error「正在重试」），超限
   failed 终态（error「可重试」），失败不扣额度。
6. **额度不足留队**：受理后额度被用光 → 作业留在 pending、attempts 不涨。
7. **门禁口径**：`agent` 队列已进 `QUEUE_KINDS`，同步入口与异步入口共用同一套
   产出实现（`/agent/generate` 响应带 job_id）。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。
"""
import pytest

from agent.models import (GEN_CANCELLED, GEN_DONE, GEN_FAILED, GEN_PENDING,
                          AgentArtifact, AgentGenJob)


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
    r = c.post('/api/register', json={'username': name, 'password': 'ag817-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


@pytest.fixture(autouse=True)
def _isolate_jobs(ctx):
    """每条用例开头清掉在飞作业：`process_once` 是**全库**排空，上一个用例留下的
    pending 行会让「本轮出了几份」的断言互相污染（模块级共用一份临时库）。"""
    from database import db
    from agent.models import GEN_ACTIVE, AgentGenJob
    with ctx['app'].app_context():
        AgentGenJob.query.filter(AgentGenJob.status.in_(GEN_ACTIVE)).delete(
            synchronize_session=False)
        db.session.commit()
    yield


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _stub_generate(monkeypatch, text='# 桩讲义\n\n正文', degraded=False, raises=None):
    """替身 `ai_generate_material`：一次生成动辄几千 token，一律打桩（v8.5 红线）。"""
    import ai_service.services as svc
    calls = []

    def fake(session, topic, kind='lecture', subject=None, difficulty=None):
        calls.append(topic)
        if raises is not None:
            raise raises
        return text, degraded
    monkeypatch.setattr(svc, 'ai_generate_material', fake)
    return calls


def _accept(c, tok, kind='lecture', topic='矩阵的秩', **extra):
    body = {'kind': kind, 'topic': topic}
    body.update(extra)
    r = c.post('/api/agent/generate/jobs', headers=_auth(tok), json=body)
    assert r.status_code == 202, r.get_json()
    return r.get_json()


def _drain(app, limit=3):
    from agent.queue import process_agent_jobs
    with app.app_context():
        return process_agent_jobs(limit)


# ── ① 受理即返回 + 占位产物 ────────────────────────────────────

def test_accept_returns_job_with_generating_placeholder(ctx, monkeypatch):
    from database import db
    c = ctx['c']
    calls = _stub_generate(monkeypatch)
    tok = _register(c, 'ag817_a1')
    data = _accept(c, tok)
    assert data['job']['status'] == GEN_PENDING
    assert data['artifact']['generating'] is True
    assert data['artifact']['content_len'] == 0
    assert calls == [], '受理阶段不得外呼（队列才是生产方）'
    jid, aid = data['job']['id'], data['artifact']['id']

    # 列表页与详情页都要标「生成中」：否则用户看到一份空草稿，以为生成坏了
    items = c.get('/api/agent/artifacts', headers=_auth(tok)).get_json()['items']
    hit = [x for x in items if x['id'] == aid]
    assert hit and hit[0]['generating'] is True
    detail = c.get('/api/agent/artifacts/%d' % aid, headers=_auth(tok)).get_json()
    assert detail['item']['generating'] is True

    # 进度端点：pending/running 都在跑，done 之后连正文一起回
    prog = c.get('/api/agent/generate/jobs/%d' % jid, headers=_auth(tok)).get_json()
    assert prog['status'] == GEN_PENDING and prog['artifact']['generating'] is True

    assert _drain(ctx['app']) == 1
    prog = c.get('/api/agent/generate/jobs/%d' % jid, headers=_auth(tok)).get_json()
    assert prog['status'] == GEN_DONE
    assert prog['artifact']['content'].startswith('# 桩讲义')
    assert prog['artifact']['generating'] is False
    assert prog['artifact']['content_len'] > 0
    with ctx['app'].app_context():
        # 同一份占位产物被回填，不是另起一份
        assert AgentArtifact.query.filter_by(user_id=_user('ag817_a1').id).count() == 1
        assert AgentGenJob.query.filter_by(id=jid).count() == 1
        assert calls == ['矩阵的秩'], '队列侧只外呼一次'
        db.session.remove()


def test_placeholder_cannot_be_imported(ctx, monkeypatch):
    _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_a2')
    data = _accept(c, tok)
    r = c.post('/api/agent/artifacts/%d/import' % data['artifact']['id'],
               headers=_auth(tok), json={})
    assert r.status_code == 400 and '正文' in r.get_json()['message'], \
        '空正文产物不得入库（会造出一份无正文资料）'
    # 生成中的产物也不许直接改：正文马上会被队列回填，手改只会被覆盖
    r2 = c.put('/api/agent/artifacts/%d' % data['artifact']['id'],
               headers=_auth(tok), json={'content': '抢先改'})
    assert r2.status_code == 400 and '生成中' in r2.get_json()['message']


# ── ② 队列回填：扣额度、发通知、降级不扣不发 ───────────────────────

def test_job_done_charges_once_and_notifies(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota, AiUsageLog, Notification
    _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_b1')
    data = _accept(c, tok)
    assert _drain(ctx['app']) == 1
    with ctx['app'].app_context():
        uid = _user('ag817_b1').id
        assert db.session.get(AiQuota, uid).used_today == 1, '生成类占一次额度'
        log = (AiUsageLog.query.filter_by(user_id=uid, action='agent_generate:lecture')
               .order_by(AiUsageLog.id.desc()).first())
        assert log is not None and log.status == 'success'
        assert Notification.query.filter_by(related_type='agent',
                                            related_id=data['artifact']['id']).count() == 1
        db.session.remove()


def test_job_degraded_does_not_charge_or_notify(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota, Notification
    _stub_generate(monkeypatch, text='#### 框架大纲', degraded=True)
    c = ctx['c']
    tok = _register(c, 'ag817_b2')
    data = _accept(c, tok, kind='summary', topic='高数期中')
    assert _drain(ctx['app']) == 1
    prog = c.get('/api/agent/generate/jobs/%d' % data['job']['id'],
                 headers=_auth(tok)).get_json()
    assert prog['status'] == GEN_DONE
    assert '大纲' in (prog['error'] or '') and '大纲' in (prog['artifact']['error'] or '')
    with ctx['app'].app_context():
        uid = _user('ag817_b2').id
        assert db.session.get(AiQuota, uid).used_today == 0, '降级成稿不扣额度'
        assert Notification.query.filter_by(related_type='agent',
                                            related_id=data['artifact']['id']).count() == 0, \
            '降级不得发「已生成」伪成功通知'
        db.session.remove()


# ── ③ 取消（排队中）──────────────────────────────────────────

def test_cancel_pending_job(ctx, monkeypatch):
    from database import db
    calls = _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_c1')
    data = _accept(c, tok)
    jid = data['job']['id']
    r = c.post('/api/agent/generate/jobs/%d/cancel' % jid, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['job']['status'] == GEN_CANCELLED
    assert _drain(ctx['app']) == 0
    assert calls == [], '已取消的作业不得再外呼'
    with ctx['app'].app_context():
        a = db.session.get(AgentArtifact, data['artifact']['id'])
        assert a.status == 'discarded' and a.error == '已取消'
        db.session.remove()
    # 已结束的作业再取消：409（不静默成功）
    r2 = c.post('/api/agent/generate/jobs/%d/cancel' % jid, headers=_auth(tok))
    assert r2.status_code == 409


def test_job_endpoints_are_owner_only(ctx, monkeypatch):
    _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_c2')
    other = _register(c, 'ag817_c3')
    jid = _accept(c, tok)['job']['id']
    assert c.get('/api/agent/generate/jobs/%d' % jid,
                 headers=_auth(other)).status_code == 404
    assert c.post('/api/agent/generate/jobs/%d/cancel' % jid,
                  headers=_auth(other)).status_code == 404, '他人作业不暴露存在性'


# ── ④ 失败回炉：attempts 递增，超限终态，失败不扣额度 ─────────────────

def test_job_failure_retries_then_fails(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota
    from agent.models import GEN_MAX_ATTEMPTS
    _stub_generate(monkeypatch, raises=RuntimeError('模型抖动'))
    c = ctx['c']
    tok = _register(c, 'ag817_d1')
    data = _accept(c, tok)
    jid, aid = data['job']['id'], data['artifact']['id']
    for i in range(1, GEN_MAX_ATTEMPTS + 1):
        _drain(ctx['app'])
        prog = c.get('/api/agent/generate/jobs/%d' % jid, headers=_auth(tok)).get_json()
        assert prog['attempts'] == i
        if i < GEN_MAX_ATTEMPTS:
            assert prog['status'] == GEN_PENDING, '未超限应回炉重试'
        else:
            assert prog['status'] == GEN_FAILED, '超限应置终态'
    prog = c.get('/api/agent/generate/jobs/%d' % jid, headers=_auth(tok)).get_json()
    assert '可重试' in (prog['artifact']['error'] or '')
    # 终态之后不再重试
    assert _drain(ctx['app']) == 0
    with ctx['app'].app_context():
        assert db.session.get(AiQuota, _user('ag817_d1').id).used_today == 0, \
            '失败不扣额度'
        assert db.session.get(AgentArtifact, aid).content == ''
        db.session.remove()


# ── ⑤ 额度不足留队（不计 attempts）────────────────────────────

def test_job_holds_when_quota_runs_out(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota
    from utils.timeutil import local_today
    calls = _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_e1')
    data = _accept(c, tok)
    jid = data['job']['id']
    with ctx['app'].app_context():
        uid = _user('ag817_e1').id
        # 注册时已建过配额行：改它而不是再插一条（user_id 唯一）
        quota = db.session.get(AiQuota, uid)
        assert quota is not None
        quota.daily_limit, quota.used_today = 1, 1
        quota.reset_date = local_today()
        db.session.commit()
        db.session.remove()
    assert _drain(ctx['app']) == 0
    assert calls == [], '额度不足不该白打外呼'
    prog = c.get('/api/agent/generate/jobs/%d' % jid, headers=_auth(tok)).get_json()
    assert prog['status'] == GEN_PENDING and prog['attempts'] == 0
    assert '额度' in (prog['error'] or '')
    assert prog['artifact']['generating'] is True, '留队期间仍显示生成中（次日自动续跑）'


# ── ⑥ 抢占幂等 + 同步入口共用产线 + 队列已进清单 ─────────────────

def test_claim_is_idempotent_and_sync_shares_pipeline(ctx, monkeypatch):
    from database import db
    from agent.store import claim_gen_job, get_gen_job_by_id
    _stub_generate(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag817_f1')
    jid = _accept(c, tok)['job']['id']
    with ctx['app'].app_context():
        assert claim_gen_job(jid) is True
        assert claim_gen_job(jid) is False, '同一作业只能被抢一次（多 worker 不双生成）'
        # 抢占态复位成 pending，让队列接着跑完本用例（这里只验抢占语义）
        get_gen_job_by_id(jid).status = GEN_PENDING
        db.session.commit()
    assert _drain(ctx['app']) == 1
    # 同步入口与异步入口共用同一条产线：响应带 job_id，库里那条作业是 done
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'lecture', 'topic': '行列式'})
    assert r.status_code == 201, r.get_json()
    sync_jid = r.get_json()['job_id']
    assert sync_jid
    with ctx['app'].app_context():
        job = get_gen_job_by_id(sync_jid)
        assert job.status == GEN_DONE and job.artifact_id == r.get_json()['artifact']['id']


def test_agent_queue_registered_in_tasks():
    from app_factory import tasks
    import worker
    assert 'agent' in tasks.QUEUE_KINDS, '后台线程清单未接 Agent 生成队列'
    assert 'agent' in worker.KIND_CHOICES, 'worker 命令行无法单独起 Agent 队列'
