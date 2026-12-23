# -*- coding: utf-8 -*-
"""v8.6 批①~④ agent 域核心回归：配备、暂存区、导入资料空间、建议/对话、一键生成、四格式导出。

口径来源《用户Agent实施预案.md》：
- 「注册即配备」= `ensure_default_agent` 读取路径惰性建默认 Agent（不改注册线、
  迁移不补种存量），教师默认 teaching、学生默认 learning；
- 上限：每人 5 个 active Agent；重名含已停用（`_agent_name_uc` 是 user_id+name 全表唯一）；
- 暂存区：draft 超上限按 updated_at 旧先转 discarded（软删，不硬删）；
  未知形态回落 advice；
- 导入：material_id 非空返旧行（幂等）；advice/report 不在资料表 CHECK 白名单
  → 落库转 manual，暂存区保留原 kind；他人 folder 丢 folder_id 不报错；
- 批③ 生成：三条路径（六形态/advice/report）共同一套额度+日志+暂存口径，
  **产出只进 agent_artifact 绝不直写 study_material**（拍板②）；降级落稿仍入库但
  不发通知，report 降级时不拿对话降级话术冒充报告（改按快照如实汇总）；
- 批④ 导出：md 块解析只有一份真源（docx/pdf/ipynb 三渲染器同吃一棵块树），
  导出是只读操作不改 artifact 状态；暂存区是私人空间（教师也看不到学生产物，
  一律 404）；PDF 缺中文字体时如实 500 不凑豆腐渣 PDF（拍板⑤ B 路线）。

后端走 conftest 会话临时库；反向验牙基线钉 899f806（v8.5 收尾提交），
浅克隆不可达时 skip，与 v7.66 同法；批② 接线基线另钉 913ead1、批③ 钉 6c8f3cd、
批④ 钉 63f93f2。
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = '899f806'
BASE2 = '913ead1'   # 批① 收尾提交 = 批② 接线前基线
BASE3 = '6c8f3cd'   # 批② 代码提交 = 批③ 接线前基线
BASE4 = '63f93f2'   # 批③ 代码提交 = 批④ 接线前基线
BASE5 = '2663d34'   # 批⑤ 收尾提交 = 批⑥ 接线前基线


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


@pytest.fixture(scope='module')
def ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    # flask-limiter 4.x 的 app.extensions['limiter'] 是实例 set，init_app 按 app
    # 归账：worker.build_worker_app() 造的实例只进 worker 自己的 set。逐个关掉
    # prod.app 上全部实例，才免疫「init_security 重绑 sec.limiter 模块全局」
    # 导致的共跑顺序耦合（门 16 先跑时 sec.limiter 已不是路由装饰器持的那个）。
    for lim in set(prod.app.extensions.get('limiter') or ()) | {sec.limiter}:
        if lim is not None:
            lim.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        import agent.models     # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}
        db.session.remove()


def _register(c, name, role='student'):
    r = c.post('/api/register', json={'username': name, 'password': 'ag66-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


# ── 服务层：配备与上限 ──────────────────────────────────────────

def test_ensure_default_agent_lazy_by_role(ctx):
    from agent.store import ensure_default_agent, list_profiles
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s1')
        u = _user('ag66_s1')
        a = ensure_default_agent(u)
        assert a.is_default and a.scope == 'learning' and a.status == 'active'
        assert ensure_default_agent(u).id == a.id, '二次调用不得重建'
        _register(ctx['c'], 'ag66_t1', role='teacher')
        t = _user('ag66_t1')
        assert ensure_default_agent(t).scope == 'teaching', '教师默认教学口径'
        items = list_profiles(u)
        assert len(items) == 1 and items[0]['id'] == a.id


def test_agent_cap_and_name_unique(ctx):
    from agent.store import create_profile, disable_profile, ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s2')
        u = _user('ag66_s2')
        first = ensure_default_agent(u)          # 「学习助手」
        for i in range(3):                       # 默认 + 3 = 4 个 active
            agent, err = create_profile(u, '助手%d' % i)
            assert err is None, err
        dup, err = create_profile(u, '助手0')
        assert dup is None and '占用' in err, '重名必须被拒'
        ok, err = create_profile(u, '溢出号')    # 名额未满，第 5 个合法
        assert err is None and ok is not None
        _, err = create_profile(u, '溢出二号')
        assert err and '最多' in err, '第 6 个必须被拒'
        # 停用的名字也不能复用（`_agent_name_uc` 是 user_id+name 全表唯一，
        # 不分 status）——但停用腾出的名额可以新建其它名字的 Agent
        disable_profile(u, first.id)
        _, err = create_profile(u, '学习助手')
        assert err and '占用' in err, '已停用行仍占唯一索引'
        ok, err = create_profile(u, '新伙伴')
        assert err is None and ok is not None, '停用后名额应释放'


def test_disable_repromotes_default(ctx):
    from agent.store import create_profile, disable_profile, ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s3')
        u = _user('ag66_s3')
        first = ensure_default_agent(u)
        second, _ = create_profile(u, '二号助手')
        agent, err = disable_profile(u, first.id)
        assert err is None
        assert agent.status == 'disabled' and not agent.is_default
        assert second.is_default, '停掉默认后剩下的顶上来'
        assert ensure_default_agent(u).id == second.id


# ── 服务层：暂存区 ──────────────────────────────────────────────

def test_save_artifact_kind_fallback_and_limit(ctx):
    from agent.store import save_artifact
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s4')
        u = _user('ag66_s4')
        a = save_artifact(u, 'bogus_kind', '怪形态', '正文')
        assert a.kind == 'advice', '未知形态回落 advice'
        assert a.status == 'draft'
        big = save_artifact(u, 'lecture', '长文', 'x' * 40000)
        assert len(big.content) == 30000, '正文截断口径与资料库一致'


def test_draft_trim_fifo_soft(ctx, monkeypatch):
    import agent.store as st
    monkeypatch.setattr(st, 'MAX_DRAFT_PER_USER', 3)
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s5')
        u = _user('ag66_s5')
        ids = [st.save_artifact(u, 'summary', '第%d份' % i, '内容').id
               for i in range(5)]
        from agent.models import AgentArtifact
        from database import db
        states = {i: db.session.get(AgentArtifact, i).status for i in ids}
        assert states[ids[0]] == states[ids[1]] == 'discarded', '最旧先弃'
        assert all(states[i] == 'draft' for i in ids[2:])


def test_import_idempotent_and_kind_mapping(ctx):
    from agent.store import import_to_material, save_artifact
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s6')
        u = _user('ag66_s6')
        a1 = save_artifact(u, 'advice', '本周学习建议', '先补二分查找')
        m, err = import_to_material(u, a1.id)
        assert err is None and m is not None
        assert m.kind == 'manual', 'advice 不在资料 CHECK 白名单 → 落库转 manual'
        assert m.source == 'ai' and m.user_id == u.id
        from agent.models import AgentArtifact
        from database import db
        assert db.session.get(AgentArtifact, a1.id).kind == 'advice', '暂存区保留原形态'
        m2, err2 = import_to_material(u, a1.id)
        assert m2.id == m.id, '重复导入返旧行（幂等）'
        a2 = save_artifact(u, 'lecture', '讲义一份', '正文')
        m3, _ = import_to_material(u, a2.id)
        assert m3.kind == 'lecture', '可导入形态不映射'


def test_import_folder_ownership(ctx):
    from agent.store import import_to_material, save_artifact
    from database import db
    from database.models import StudyFolder
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_s7')
        _register(ctx['c'], 'ag66_s8')
        u, v = _user('ag66_s7'), _user('ag66_s8')
        f = StudyFolder(user_id=v.id, name='他人文件夹')
        db.session.add(f)
        db.session.commit()
        a = save_artifact(u, 'report', '学情报告', '内容')
        m, err = import_to_material(u, a.id, folder_id=f.id)
        assert err is None and m.folder_id is None, '他人 folder 丢弃不报错'


# ── HTTP 层：契约与越权 ─────────────────────────────────────────

def test_http_profiles_flow(ctx):
    c = ctx['c']
    assert c.get('/api/agent/profiles').status_code == 401
    tok = _register(c, 'ag66_h1')
    r = c.get('/api/agent/profiles', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    items = r.get_json()['items']
    assert len(items) == 1 and items[0]['is_default']
    r = c.post('/api/agent/profiles', headers=_auth(tok),
               json={'name': '写作教练', 'persona': '严谨', 'scope': 'custom'})
    assert r.status_code == 201, r.get_json()
    aid = r.get_json()['item']['id']
    r = c.put('/api/agent/profiles/%d' % aid, headers=_auth(tok),
              json={'name': '写作教练2'})
    assert r.status_code == 200 and r.get_json()['item']['name'] == '写作教练2'
    r = c.delete('/api/agent/profiles/%d' % aid, headers=_auth(tok))
    assert r.status_code == 200 and '已停用' in r.get_json()['message']


def test_http_artifacts_flow(ctx):
    c = ctx['c']
    tok = _register(c, 'ag66_h2')
    other = _register(c, 'ag66_h3')
    with ctx['app'].app_context():
        from agent.store import save_artifact
        aid = save_artifact(_user('ag66_h2'), 'summary', '摘要草稿', '原文').id
    r = c.get('/api/agent/artifacts', headers=_auth(tok))
    assert r.status_code == 200
    ids = [a['id'] for a in r.get_json()['items']]
    assert aid in ids and 'content' not in r.get_json()['items'][0]
    r = c.get('/api/agent/artifacts/%d' % aid, headers=_auth(other))
    assert r.status_code == 404, '他人产物不暴露存在性'
    r = c.get('/api/agent/artifacts/%d' % aid, headers=_auth(tok))
    assert r.get_json()['item']['content'] == '原文'
    r = c.put('/api/agent/artifacts/%d' % aid, headers=_auth(tok),
              json={'content': '改过的正文'})
    assert r.status_code == 200 and r.get_json()['item']['origin'] == 'manual'
    r = c.post('/api/agent/artifacts/%d/import' % aid, headers=_auth(tok), json={})
    assert r.status_code == 200 and r.get_json()['material_id'], r.get_json()
    mid = r.get_json()['material_id']
    r = c.post('/api/agent/artifacts/%d/import' % aid, headers=_auth(tok), json={})
    assert r.get_json()['material_id'] == mid, 'HTTP 层同样幂等'
    r = c.put('/api/agent/artifacts/%d' % aid, headers=_auth(tok),
              json={'content': '再改'})
    assert r.status_code == 400, '已入库的到资料库编辑，暂存区不再接受改动'
    r = c.get('/api/agent/status', headers=_auth(tok))
    assert r.get_json()['counts']['imported'] >= 1
    r = c.delete('/api/agent/artifacts/%d' % aid, headers=_auth(tok))
    assert r.status_code == 200
    with ctx['app'].app_context():
        from database import db
        from database.models import StudyMaterial
        assert db.session.get(StudyMaterial, mid).status == 'active', '删暂存不连带删资料'
    r = c.get('/api/agent/status', headers=_auth(tok))
    body = r.get_json()
    assert body['agent']['is_default'] and body['counts']['discarded'] >= 1
    assert body['limits'] == {'max_agents': 5, 'max_draft': 100}
    assert body['kind_names']['advice'] == '学习建议'


def test_blueprint_registered(ctx):
    names = set(ctx['app'].blueprints)
    assert 'api_agent' in names, 'agent 蓝图未进装配（registry 白名单失配）'
    rules = {r.rule for r in ctx['app'].url_map.iter_rules()}
    assert '/api/agent/profiles' in rules and '/api/agent/status' in rules
    assert '/api/agent/generate' in rules, '批③ 生成端点未注册到 url_map'
    assert '/api/agent/artifacts/<int:aid>/export.md' in rules, '批④ 导出端点未注册'
    assert '/api/agent/artifacts/<int:aid>/export.mm' in rules, '补丁四 导图单独导出未注册'
    assert '/api/agent/attach' in rules, '补丁四 附件解析端点未注册'
    assert '/api/agent/chat/stream' in rules, '升级批 流式对话未注册'
    assert '/api/agent/conversations' in rules, '升级批 会话历史未注册'
    assert '/api/agent/conversations/<int:cid>/messages' in rules
    # v8.9 关系/共享/同步三组端点
    assert '/api/agent/profiles/<int:aid>/default' in rules, '设为默认未注册'
    assert '/api/agent/profiles/<int:aid>/export.json' in rules, '配置包导出未注册'
    assert '/api/agent/profiles/import' in rules, '配置包导入未注册'
    assert '/api/agent/artifacts/export.json' in rules, '产物包导出未注册'
    assert '/api/agent/artifacts/import' in rules, '产物包导入未注册'
    assert '/api/agent/profiles/<int:aid>/share' in rules, '模板分享未注册'
    assert '/api/agent/shared/templates' in rules, '社区模板列表未注册'
    assert '/api/agent/profiles/fork' in rules, '模板套用未注册'
    assert '/api/agent/artifacts/<int:aid>/share' in rules, '产物分享未注册'
    assert '/api/agent/artifacts/<int:aid>/share-link' in rules, '只读链接未注册'
    assert '/api/agent/shared/<token>' in rules, '只读链接读取未注册'
    assert '/api/agent/artifacts/<int:aid>/sync' in rules, '产物同步未注册'
    # v8.17 P1-4：异步生成作业三条（受理/进度/取消）
    assert '/api/agent/generate/jobs' in rules, '生成作业受理未注册'
    assert '/api/agent/generate/jobs/<int:jid>' in rules, '生成作业进度未注册'
    assert '/api/agent/generate/jobs/<int:jid>/cancel' in rules, '生成作业取消未注册'
    # 端点数与门禁快照 ROUTE_PIN['agent'] 对账（同一方法多路径只算一次）
    n = sum(len({m for m in r.methods if m not in ('OPTIONS', 'HEAD')})
            for r in ctx['app'].url_map.iter_rules()
            if r.rule.startswith('/api/agent'))
    assert n == 50, '本蓝图实测 %d 个端点，与 v8.17 生成异步化批快照不一致' % n


# ── HTTP 层批②：合理建议与带人设对话 ──────────────────────

def _stub_chat(monkeypatch, chunks):
    """替身 chat_stream_iter：记录入参并 yield 分片。engine 是函数级 import，
    打 services 真源即生效（ai_service 活转发口径，v8.5 红线）。"""
    import ai_service.services as svc
    seen = {}

    def fake(messages, system):
        seen['messages'] = list(messages)
        seen['system'] = system
        for c in chunks:
            yield c
    monkeypatch.setattr(svc, 'chat_stream_iter', fake)
    return seen


def _stub_suggest(monkeypatch):
    """替身 ai_suggest_daily_tasks：学生侧建议默认会真外呼模型，凡不是专门验
    AI 链路的用例都得先上桩（v8.5「AI 外呼一律打替身」红线）。"""
    import ai_service.services as svc

    def fake(session, context_text):
        return ['桩：复学矩阵乘法 5 题']
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', fake)


def test_http_suggestions_ai_and_fallback(ctx, monkeypatch):
    import ai_service.services as svc
    c = ctx['c']
    tok = _register(c, 'ag66_x1')
    calls = []

    def fake(session, context_text):
        calls.append(context_text)
        return ['复学矩阵乘法 5 题', '清理到期复习 10 道', '推进路径节点「行列式」']
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', fake)
    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai' and len(body['items']) == 3
    assert body['scope'] == 'learning'
    assert '今日' in body['basis'] and '打卡' in body['basis'], '快照需含画像行'
    assert len(calls) == 1 and calls[0] == body['basis'], '入参就是快照文本'

    def boom(session, context_text):
        raise RuntimeError('模型抖动')
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', boom)
    r2 = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r2.status_code == 200, 'AI 抖动不该给用户 500'
    body2 = r2.get_json()
    assert body2['source'] == 'rule' and body2['items'], '降级规则兜底且非空'


def test_http_chat_persist_and_persona_order(ctx, monkeypatch):
    from database import db
    from database.models import AiChatConversation, AiChatMessage, AiUsageLog
    c = ctx['c']
    tok = _register(c, 'ag66_x2')
    ra = c.post('/api/agent/profiles', headers=_auth(tok),
                json={'name': '线性代数陪练', 'persona': '只用一句话点破错因',
                      'scope': 'custom'})
    aid = ra.get_json()['item']['id']
    seen = _stub_chat(monkeypatch, ['同学很', '快记住了。'])
    q = '秩和行列式有什么关系，会考吗？' + '长' * 60
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'agent_id': aid, 'message': q})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['reply'] == '同学很快记住了。' and body['degraded'] is False
    assert body['agent_id'] == aid
    with ctx['app'].app_context():
        conv = db.session.get(AiChatConversation, body['conversation_id'])
        assert conv.context == 'agent#%d' % aid, '拍板⑦：同表不加列，context 作来源标记'
        assert conv.title == q[:30]
        rows = (AiChatMessage.query.filter_by(conversation_id=conv.id)
                .order_by(AiChatMessage.id).all())
        assert [m.role for m in rows] == ['user', 'assistant']
        assert rows[1].content == body['reply'] and not rows[1].degraded
        from database.models import AiQuota
        assert db.session.get(AiQuota, conv.user_id).used_today == 1
        log = (AiUsageLog.query.filter_by(user_id=conv.user_id, action='agent_chat')
               .order_by(AiUsageLog.id.desc()).first())
        assert log is not None and log.status == 'success'
    sys_text = seen['system']
    assert 'AI 服务暂不可用' not in sys_text
    assert '为学空间' in sys_text, '平台底座必须在最前'
    assert '拒绝提供任何考试作弊帮助' in sys_text
    i_persona = sys_text.find('只用一句话点破错因')
    assert i_persona > sys_text.find('为学空间'), 'persona 只作追加段，位次红线'
    assert i_persona > sys_text.find('今日'), '画像背景居中人设追加在后'
    assert seen['messages'] == [{'role': 'user', 'content': q}]


def test_http_chat_degraded_marks_and_counts(ctx, monkeypatch):
    from database import db
    from database.models import AiChatMessage, AiQuota, AiUsageLog
    c = ctx['c']
    tok = _register(c, 'ag66_x3')
    _stub_chat(monkeypatch, ['【AI 服务暂不可用，以下为系统自动建议】\n先到错题本回顾'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '等价无穷小怎么用'})
    assert r.status_code == 200 and r.get_json()['degraded'] is True
    with ctx['app'].app_context():
        m = (AiChatMessage.query.filter_by(role='assistant')
             .order_by(AiChatMessage.id.desc()).first())
        assert m is not None and m.degraded is True
        # v8.10 口径变更：降级回复**不扣额度**（用户拿到的是系统兜底话术，不是模型
        # 输出；v8.6~v8.9 是「有回复就扣」）。AI 日志仍记 degraded，成本可查。
        assert db.session.get(AiQuota, _user('ag66_x3').id).used_today == 0
        log = (AiUsageLog.query.filter_by(user_id=_user('ag66_x3').id)
               .order_by(AiUsageLog.id.desc()).first())
        assert log.action == 'agent_chat' and log.status == 'degraded'


def test_http_chat_empty_and_window(ctx, monkeypatch):
    from database import db
    from database.models import AiChatConversation, AiChatMessage
    c = ctx['c']
    tok = _register(c, 'ag66_x4')
    seen = _stub_chat(monkeypatch, ['好'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '   '})
    assert r.status_code == 400 and r.get_json()['message'] == '请输入问题或上传附件'
    with ctx['app'].app_context():
        n0 = AiChatConversation.query.count()
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '第一问'})
    cid = r.get_json()['conversation_id']
    with ctx['app'].app_context():
        assert AiChatConversation.query.count() == n0 + 1, '空提问不建会话'
        for i in range(13):
            db.session.add(AiChatMessage(conversation_id=cid,
                                         role='user' if i % 2 else 'assistant',
                                         content='补录%d' % i))
        db.session.commit()
    r2 = c.post('/api/agent/chat', headers=_auth(tok),
                json={'message': '第十二窗口的尾巴', 'conversation_id': cid})
    assert r2.status_code == 200 and r2.get_json()['conversation_id'] == cid
    win = seen['messages']
    assert len(win) == 12 and win[-1] == {'role': 'user', 'content': '第十二窗口的尾巴'}
    assert win[0]['content'] == '补录2', '只带最近 12 条（含本轮）'
    with ctx['app'].app_context():
        conv = db.session.get(AiChatConversation, cid)
        assert (conv.context or '').startswith('agent#'), \
            '首轮建的会话带来源标记，续聊不改写'


def test_http_chat_errors(ctx, monkeypatch):
    from database import db
    from database.models import AiChatConversation, AiChatMessage, AiQuota
    from utils.timeutil import local_today
    c = ctx['c']
    tok = _register(c, 'ag66_x5')
    other = _register(c, 'ag66_x6')
    r = c.post('/api/agent/chat', json={'message': '你好'})
    # 不带 Bearer 的不安全请求先被 CSRF 拦（400）而非视图 401：/api/agent/* 不在
    # _CSRF_EXEMPT_PATHS，带 token 才豁免 CSRF——两种拒法都不泄露业务面
    assert r.status_code == 400 and 'CSRF' in r.get_json().get('message', ''), \
        '实测被 CSRF 前置拦下（带 Bearer 才豁免），不得泄露业务面'
    _stub_chat(monkeypatch, ['正常回复'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': ''})
    assert r.status_code == 400
    r = c.get('/api/agent/suggestions')
    assert r.status_code == 401
    with ctx['app'].app_context():
        u = _user('ag66_x5')
        db.session.add(AiQuota(user_id=u.id, daily_limit=5, used_today=5,
                               reset_date=local_today()))
        db.session.commit()
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '再问一次'})
    assert r.status_code == 429 and '额度' in r.get_json()['message']
    with ctx['app'].app_context():
        assert (AiChatConversation.query.filter_by(user_id=_user('ag66_x5').id)
                .count() == 0), '额度拦截在建会话之前，不留孤儿行'


def test_http_chat_other_conversation_404(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag66_x7')
    other = _register(c, 'ag66_x8')
    _stub_chat(monkeypatch, ['第一轮回复'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '我的会话'})
    cid = r.get_json()['conversation_id']
    r2 = c.post('/api/agent/chat', headers=_auth(other),
                json={'message': '偷看', 'conversation_id': cid})
    assert r2.status_code == 404 and r2.get_json()['message'] == '会话不存在'
    r3 = c.post('/api/agent/chat', headers=_auth(tok),
                json={'message': '接着聊', 'conversation_id': cid})
    assert r3.status_code == 200 and r3.get_json()['conversation_id'] == cid
    seen = _stub_chat(monkeypatch, ['第二轮回复'])
    c.post('/api/agent/chat', headers=_auth(tok),
           json={'message': '第三轮提问', 'conversation_id': cid})
    roles = [m['role'] for m in seen['messages']]
    assert roles[-1] == 'user' and 'assistant' in roles[:-1], '续聊带得上历史'


def test_http_agent_pick_gates(ctx, monkeypatch):
    from database import db
    from agent.store import create_profile, disable_profile, ensure_default_agent
    c = ctx['c']
    tok = _register(c, 'ag66_x9')
    other = _register(c, 'ag66_x10')
    with ctx['app'].app_context():
        u = _user('ag66_x9')
        agent, _err = create_profile(u, '影子助手')
        aid = agent.id
    _stub_chat(monkeypatch, ['哈'])
    _stub_suggest(monkeypatch)
    r = c.post('/api/agent/chat', headers=_auth(other),
               json={'agent_id': aid, 'message': '借你的 Agent 用用'})
    assert r.status_code == 404, '他人 Agent 不暴露存在性'
    r = c.get('/api/agent/suggestions?agent_id=%d' % aid, headers=_auth(other))
    assert r.status_code == 404
    with ctx['app'].app_context():
        disable_profile(_user('ag66_x9'), aid)
    r = c.get('/api/agent/suggestions?agent_id=%d' % aid, headers=_auth(tok))
    assert r.status_code == 404, '停用的 Agent 视同不存在'
    r = c.get('/api/agent/suggestions?agent_id=999999', headers=_auth(tok))
    assert r.status_code == 404, '不存在的 id 同口径 404'
    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r.status_code == 200, '不带 id 惰性默认仍可建议'
    # 脏 id 口径：本机 PG 实测拿串直比整型主键不报错（当无匹配行），但两个端点
    # 原先对同一个脏值一个回 404、一个被 type=int 吞成默认 Agent 回 200——
    # 收口后两处同 404，也不再把跨后端行为押在驱动兼容上
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'agent_id': 'abc', 'message': '脏 id'})
    assert r.status_code == 404, '非法 agent_id 视同不存在'
    r = c.get('/api/agent/suggestions?agent_id=abc', headers=_auth(tok))
    assert r.status_code == 404, '两处端点对脏 id 同口径'
    r = c.get('/api/agent/suggestions?agent_id=', headers=_auth(tok))
    assert r.status_code == 200, '空串按未选处理，走默认'
    with ctx['app'].app_context():
        did = ensure_default_agent(_user('ag66_x9')).id
    r = c.get('/api/agent/suggestions?agent_id=%d' % did, headers=_auth(tok))
    assert r.status_code == 200, '数字串 id 正常选中本人 Agent'
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'agent_id': str(did), 'message': '字符串 id 也能聊'})
    assert r.status_code == 200


def test_http_teacher_suggestions_ai_and_fallback(ctx, monkeypatch):
    """批③ 定版教师向提示词：teaching scope 走本域自拼指令，不再固定 rule。

    批② 遗留口径（教师侧 AI 的 system 被 `ai_suggest_daily_tasks` 写死为学生向）
    已由 `_teacher_items` 替掉，但两条红线不变：不得外呼学生向函数（否则得到
    一堆「今日多刷 10 题」），名单/得分聚合口径照 v7.68 只算本人考试名单。"""
    from database import db
    from database.models import Exam, ExamStudent, Result
    from utils.timeutil import utcnow
    import ai_service.services as svc
    c = ctx['c']
    tok = _register(c, 'ag66_t2', role='teacher')
    tok_s = _register(c, 'ag66_s11')
    _register(c, 'ag66_s12')
    calls = []

    def spy(session, context_text):
        calls.append(context_text)
        raise AssertionError('教师侧不得套学生向 ai_suggest_daily_tasks')
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', spy)
    with ctx['app'].app_context():
        t, s, s2 = _user('ag66_t2'), _user('ag66_s11'), _user('ag66_s12')
        e = Exam(title='期中线代', status='ended', start_time=utcnow(),
                 end_time=utcnow(), duration=90, creator_id=t.id)
        db.session.add(e)
        db.session.commit()
        db.session.add(ExamStudent(exam_id=e.id, student_id=s.id))
        db.session.add(ExamStudent(exam_id=e.id, student_id=s2.id))
        # result.exam_id+student_id 全表唯一，零分母行只能用第二个学生造
        db.session.add(Result(exam_id=e.id, student_id=s.id, score=40, total_score=100))
        db.session.add(Result(exam_id=e.id, student_id=s2.id, score=90, total_score=0))
        db.session.commit()
    seen = _stub_chat(monkeypatch,
                      ['["讲评共性错题：平均得分率仅 40%", "给未提交名单的学生补授权"]'])
    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['scope'] == 'teaching' and body['source'] == 'ai'
    # v8.14：items 是对象数组（text/why/action/...），文案取 text
    assert body['items'][0]['text'].startswith('讲评共性错题'), 'JSON 数组解析成建议列表'
    assert not calls, '教师建议不得外呼学生向函数'
    assert '考试覆盖学生 2 人' in body['basis']
    assert '邀请 2 人，已出成绩 2 人' in body['basis']
    assert '平均得分率 40%' in body['basis'], 'total_score=0 的行不进分子分母'
    sys_text = seen['system']
    assert '面向高校教师的督学助手' in sys_text, '教学向指令而非学生向任务建议'
    assert '每日任务建议' not in sys_text
    assert '为学空间' in sys_text, '平台底座仍居首，教师指令只作追加段'
    # 模型回非 JSON → 降级规则，不给用户 500
    _stub_chat(monkeypatch, ['抱歉，我暂时给不出建议'])
    r2 = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r2.status_code == 200, '解析失败不得冒泡成 500'
    body2 = r2.get_json()
    assert body2['source'] == 'rule' and body2['items'], '回落规则建议且非空'


# ── HTTP 层批③：一键生成落暂存区 ──────────────────────

def _stub_generate(monkeypatch, content='# 桩讲义正文', degraded=False):
    """替身 ai_generate_material：本函数动辄让模型写几千 token（超时 180s），
    凡验的不是真实模型链路的用例都必须先桩（v8.5「AI 外呼一律打替身」红线）。"""
    import ai_service.services as svc
    seen = {}

    def fake(session, prompt, kind='lecture', subject=None, difficulty=None):
        seen['args'] = (prompt, kind, subject, difficulty)
        return content, degraded
    monkeypatch.setattr(svc, 'ai_generate_material', fake)
    return seen


def test_http_generate_material_to_draft(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota, AiUsageLog, Notification, StudyMaterial
    from agent.models import AgentArtifact
    c = ctx['c']
    tok = _register(c, 'ag66_g1')
    seen = _stub_generate(monkeypatch, content='# 矩阵的秩\n\n## 定义')
    with ctx['app'].app_context():
        n_mat = StudyMaterial.query.count()
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'lecture', 'topic': '矩阵的秩'})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body['degraded'] is False and body['source'] == 'ai'
    art = body['artifact']
    assert art['kind'] == 'lecture' and art['kind_name'] == '结构化讲义'
    assert art['status'] == 'draft' and art['origin'] == 'oneshot'
    assert art['title'] == '矩阵的秩' and art['content'].startswith('# 矩阵的秩')
    assert seen['args'] == ('矩阵的秩', 'lecture', None, None), '形态/主题直透既有生成面'
    with ctx['app'].app_context():
        uid = _user('ag66_g1').id
        assert StudyMaterial.query.count() == n_mat, '拍板②：生成只进暂存区，不直写资料库'
        row = db.session.get(AgentArtifact, art['id'])
        assert row.user_id == uid and row.material_id is None
        assert (Notification.query.filter_by(related_type='agent',
                                            related_id=art['id']).count() == 1)
        assert db.session.get(AiQuota, uid).used_today == 1, '生成类占额度（同资料生成口径）'
        log = (AiUsageLog.query.filter_by(user_id=uid, action='agent_generate:lecture')
               .order_by(AiUsageLog.id.desc()).first())
        assert log is not None and log.status == 'success'
    # 暂存 → 入库：可入库形态沿用原 kind（不走 manual 映射）
    r2 = c.post('/api/agent/artifacts/%d/import' % art['id'], headers=_auth(tok), json={})
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json()['kind'] == 'lecture'
    with ctx['app'].app_context():
        assert StudyMaterial.query.count() == n_mat + 1
        assert db.session.get(AgentArtifact, art['id']).status == 'imported'


def test_http_generate_advice_and_report(ctx, monkeypatch):
    from database import db
    from agent.models import AgentArtifact
    c = ctx['c']
    tok = _register(c, 'ag66_g2')
    _stub_suggest(monkeypatch)
    r = c.post('/api/agent/generate', headers=_auth(tok), json={'kind': 'advice'})
    assert r.status_code == 201, r.get_json()
    art = r.get_json()['artifact']
    assert art['kind'] == 'advice' and art['kind_name'] == '学习建议'
    assert art['title'] == '本周学习行动建议'
    assert '# 本周学习行动建议' in art['content']
    assert '桩：复学矩阵乘法 5 题' in art['content'], '建议得先渲染成清单再进暂存区'
    assert '> 依据：' in art['content']
    # report 走对话公开面（不新造第二套生成通道），提示词按 scope 分流
    seen = _stub_chat(monkeypatch, ['# 个人学情报告\n\n## 当前进度\n今日已打卡'])
    r2 = c.post('/api/agent/generate', headers=_auth(tok), json={'kind': 'report'})
    assert r2.status_code == 201, r2.get_json()
    body = r2.get_json()
    art2 = body['artifact']
    assert art2['kind'] == 'report' and art2['kind_name'] == '学情报告'
    assert body['degraded'] is False
    assert '个人学情报告' in seen['system'] and '为学空间' in seen['system']
    assert (seen['system'].find('为学空间') < seen['system'].find('个人学情报告')
            ), '平台底座居首，报告指令只作追加段'
    assert seen['messages'] == [{'role': 'user', 'content': '请生成一份学情报告。'}]
    with ctx['app'].app_context():
        rows = (AgentArtifact.query.filter_by(user_id=_user('ag66_g2').id)
                .order_by(AgentArtifact.id).all())
        assert [x.kind for x in rows] == ['advice', 'report']
        assert rows[1].agent_id == rows[0].agent_id, '同一 Agent 的多份产物归因一致'


def test_http_generate_degraded_paths(ctx, monkeypatch):
    from database import db
    from database.models import Notification
    from agent.models import AgentArtifact
    c = ctx['c']
    tok = _register(c, 'ag66_g3')
    # 六形态降级：框架大纲照落 draft，带 error 但不发通知（v7.18 口径）
    _stub_generate(monkeypatch, content='#### 框架大纲\n- 章节一', degraded=True)
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'summary', 'topic': '高数期中'})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body['degraded'] is True and body['source'] == 'rule'
    art = body['artifact']
    assert art['error'] and '框架大纲' in art['error']
    with ctx['app'].app_context():
        assert (Notification.query.filter_by(related_type='agent',
                                            related_id=art['id']).count() == 0), \
            '降级不得发“已生成”伪成功通知'
    # report 降级：对话链路的降级文案是一段回答不是报告，改按快照如实汇总
    _stub_chat(monkeypatch, ['【AI 服务暂不可用，以下为系统自动建议】\n关于「请生成一份学情报告。」'])
    r2 = c.post('/api/agent/generate', headers=_auth(tok), json={'kind': 'report'})
    assert r2.status_code == 201, r2.get_json()
    art2 = r2.get_json()['artifact']
    assert 'AI 服务暂不可用' not in art2['content'], '不能把降级话术当报告正文存下来'
    assert '以下为系统自动建议' not in art2['content']
    assert '## 现状' in art2['content'] and '## 下一步' in art2['content']
    assert '今日' in art2['content'], '快照里的真实数据仍进正文'
    assert '画像快照' in art2['error'] and r2.get_json()['degraded'] is True
    with ctx['app'].app_context():
        assert (AgentArtifact.query.filter_by(user_id=_user('ag66_g3').id,
                                             status='draft').count() == 2)


def test_http_generate_gates(ctx, monkeypatch):
    from database import db
    from database.models import AiQuota
    from agent.models import AgentArtifact
    from utils.timeutil import local_today
    from agent.store import create_profile, ensure_default_agent
    c = ctx['c']
    tok = _register(c, 'ag66_g4')
    other = _register(c, 'ag66_g5')
    _stub_suggest(monkeypatch)
    _stub_generate(monkeypatch)
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'nope', 'topic': 'x'})
    assert r.status_code == 400 and '未知' in r.get_json()['message']
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'lecture', 'topic': '  '})
    assert r.status_code == 400 and '主题' in r.get_json()['message']
    r = c.post('/api/agent/generate', json={'kind': 'advice'})
    assert r.status_code == 400 and 'CSRF' in r.get_json().get('message', ''), \
        '写操作不带 Bearer 先被 CSRF 拦（与 chat 同实况）'
    with ctx['app'].app_context():
        uid = _user('ag66_g4').id
        db.session.add(AiQuota(user_id=uid, daily_limit=3, used_today=3,
                               reset_date=local_today()))
        db.session.commit()
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'lecture', 'topic': '行列式'})
    assert r.status_code == 429 and '额度' in r.get_json()['message']
    with ctx['app'].app_context():
        assert AgentArtifact.query.filter_by(user_id=uid).count() == 0, '额度拦截在生成之前'
        db.session.query(AiQuota).filter_by(user_id=uid).update({'used_today': 0})
        db.session.commit()
        ensure_default_agent(_user('ag66_g4'))
        a, err = create_profile(_user('ag66_g4'), '生成专用')
        gid = a.id
    r = c.post('/api/agent/generate', headers=_auth(other),
               json={'kind': 'advice', 'agent_id': gid})
    assert r.status_code == 404, '他人 Agent 不暴露存在性'
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'advice', 'agent_id': 'abc'})
    assert r.status_code == 404, '脏 id 与 suggestions/chat 同口径'
    r = c.post('/api/agent/generate', headers=_auth(tok),
               json={'kind': 'advice', 'agent_id': gid})
    assert r.status_code == 201 and r.get_json()['agent_id'] == gid
    with ctx['app'].app_context():
        row = AgentArtifact.query.filter_by(user_id=uid).order_by(
            AgentArtifact.id.desc()).first()
        assert row.agent_id == gid, '产物归到选中的 Agent 而不是默认那个'


def test_http_generate_origin_and_length_cap(ctx, monkeypatch):
    from database import db
    from agent.models import ARTIFACT_CONTENT_LIMIT, AgentArtifact
    c = ctx['c']
    tok = _register(c, 'ag66_g6')
    _stub_suggest(monkeypatch)
    _stub_chat(monkeypatch, ['首轮回复'])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '先聊一句'})
    cid = r.get_json()['conversation_id']
    r2 = c.post('/api/agent/generate', headers=_auth(tok),
                json={'kind': 'advice', 'conversation_id': cid})
    assert r2.status_code == 201, r2.get_json()
    art = r2.get_json()['artifact']
    assert art['origin'] == 'chat' and art['conversation_id'] == cid, '对话里生成要可回溯'
    # 脏 conversation_id 只忽略不报错：归因字段不该把一个合法生成拖成 404
    r3 = c.post('/api/agent/generate', headers=_auth(tok),
                json={'kind': 'advice', 'conversation_id': 'abc'})
    assert r3.status_code == 201
    assert r3.get_json()['artifact']['origin'] == 'oneshot'
    assert r3.get_json()['artifact']['conversation_id'] is None
    # 正文按 30000 截断（与资料库同口径），超长不 500
    _stub_generate(monkeypatch, content='长' * (ARTIFACT_CONTENT_LIMIT + 500))
    r4 = c.post('/api/agent/generate', headers=_auth(tok),
                json={'kind': 'lecture', 'topic': '超长讲义'})
    assert r4.status_code == 201, r4.get_json()
    assert r4.get_json()['artifact']['content_len'] == ARTIFACT_CONTENT_LIMIT
    with ctx['app'].app_context():
        assert (AgentArtifact.query.filter_by(user_id=_user('ag66_g6').id)
                .count() == 3)


# ── HTTP 层批④：四格式导出 ──────────────────────────────────

_MD = ('# 章节讲义\n\n这是正文段落。\n\n- 项1\n- 项2\n\n1. 第一\n2. 第二\n\n'
       '```python\nprint("hi 中文")\n```\n\n> 引用一行\n\n'
       '| 列A | 列B |\n|---|---|\n| 1 | 2 |\n')


def _mk_artifact(user, title='矩阵的秩 讲义', content=_MD, kind='lecture'):
    from agent.store import save_artifact
    return save_artifact(user, kind, title, content, origin='oneshot')


def test_exporters_block_tree_single_source(ctx):
    """块树是真源：七样块齐备，三渲染器同吃一棵树（parity 红线）。"""
    import io
    import json
    from agent.exporters import (artifact_to_cells, export_docx, export_ipynb,
                                 export_md, parse_md_blocks)
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_e0')
        a = _mk_artifact(_user('ag66_e0'))
        kinds = [b[0] for b in parse_md_blocks(a.content)]
        assert kinds == ['h', 'p', 'ul', 'ol', 'code', 'quote', 'table'], \
            '块树七样缺一样就说明渲染器开始各说各话'
        md = export_md(a)
        assert md.startswith('# 矩阵的秩 讲义') and '形态：结构化讲义' in md
        assert export_docx(a)[:2] == b'PK'
        nb = json.loads(export_ipynb(a).decode('utf-8'))
        assert nb['nbformat'] == 4 and nb['nbformat_minor'] == 5
        cells = artifact_to_cells(a.content)
        assert [c['cell_type'] for c in cells] == ['markdown', 'code', 'markdown'], \
            '代码围栏单独成 code cell，其余并 markdown cell'
        # docx 回读：标题/列表/代码/表格四样都真落进了文档结构
        from docx import Document
        doc = Document(io.BytesIO(export_docx(a)))
        heads = [p.text for p in doc.paragraphs if p.style.name.startswith('Heading')]
        assert '章节讲义' in heads and '矩阵的秩 讲义' in heads
        bullets = [p.text for p in doc.paragraphs if p.style.name == 'List Bullet']
        assert bullets == ['项1', '项2']
        assert doc.tables and doc.tables[0].cell(1, 1).text == '2', '表格要真成表'


def test_exporters_mermaid_outline(ctx):
    """补丁三：mermaid 块导出不再吐源码，docx/pdf 落层级大纲，两代语法都救。"""
    import io
    from agent.exporters import ExportError, _mermaid_outline, export_docx, export_pdf
    graph_md = ('# 导图\n\n```mermaid\ngraph TD\n'
                '  A[卷积神经网络] --> B[卷积层]\n'
                '  A --> C[池化层]\n'
                '  B --> D[3x3 卷积]\n```\n')
    mindmap_md = ('# 导图\n\n```mermaid\nmindmap\n'
                  '  root((人工智能))\n'
                  '    机器学习\n'
                  '      监督学习\n'
                  '    深度学习\n```\n')
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag66_e5')
        u = _user('ag66_e5')
        # 单元口径：graph 边表 / mindmap 缩进 / 解析不了返回 None
        g = _mermaid_outline('graph TD\n  A[卷积神经网络] --> B[卷积层]\n'
                             '  A --> C[池化层]\n  B --> D[3x3 卷积]')
        assert g and g[0] == (0, '卷积神经网络')
        assert (2, '3x3 卷积') in g and (1, '池化层') in g
        m = _mermaid_outline('mindmap\n  root((人工智能))\n    机器学习\n'
                             '      监督学习\n    深度学习')
        assert m == [(0, '人工智能'), (1, '机器学习'), (2, '监督学习'), (1, '深度学习')]
        assert _mermaid_outline('这只是随手写的一段话') is None
        # docx 回读：落大纲行、不落 --> 源码；mindmap 旧语法存量产物同样救回
        from docx import Document
        doc = Document(io.BytesIO(export_docx(_mk_artifact(u, title='CNN 导图', content=graph_md, kind='mindmap'))))
        texts = [p.text for p in doc.paragraphs]
        assert '思维导图（层级大纲）：' in texts
        assert '• 卷积层' in texts and '• 3x3 卷积' in texts
        assert not any('-->' in t for t in texts), 'mermaid 源码不该再原样吐进 Word'
        doc2 = Document(io.BytesIO(export_docx(_mk_artifact(u, title='AI 导图', content=mindmap_md, kind='mindmap'))))
        assert '• 监督学习' in [p.text for p in doc2.paragraphs], '旧 mindmap 语法也要救'
        # PDF：无中文字体的环境（CI ubuntu runner）export_pdf 如实抛 ExportError，
        # 与 test_http_export_four_formats 的 500 容忍分支同口径，不得硬断字节头
        try:
            pdf = export_pdf(_mk_artifact(u, title='PDF 导图', content=graph_md, kind='mindmap'))
            assert pdf[:4] == b'%PDF'
        except ExportError as e:
            # 只放过字体档；fpdf2 缺失等其它 ExportError 是真故障，不得静默吞
            if '中文字体' not in str(e):
                pytest.fail('PDF 失败只允许是字体环境问题，实收：%s' % e)


def test_http_export_four_formats(ctx):
    """四条端点各自 200 + mimetype + 文件名，且导出不改暂存区语义。"""
    from urllib.parse import quote
    from agent.models import AgentArtifact
    c = ctx['c']
    with ctx['app'].app_context():
        tk = _register(c, 'ag66_e1')
        a = _mk_artifact(_user('ag66_e1'))
        aid = a.id
        checks = {
            'md': ('text/markdown', lambda r: '# 章节讲义' in r.get_data(as_text=True)
                   and '形态：结构化讲义' in r.get_data(as_text=True)),
            'docx': ('wordprocessingml', lambda r: r.data[:2] == b'PK'),
            'pdf': ('application/pdf', lambda r: r.data[:4] == b'%PDF'),
            'ipynb': ('x-ipynb', lambda r: '"nbformat": 4' in r.get_data(as_text=True)),
        }
        for fmt, (mime, body_ok) in checks.items():
            r = c.get('/api/agent/artifacts/%d/export.%s' % (aid, fmt),
                      headers=_auth(tk))
            if fmt == 'pdf':
                # CI/无中文字体环境允许 500 如实拒（不凑豆腐渣 PDF）；本机必有
                # simhei，下面的 200 分支就是实测牙
                if r.status_code == 500:
                    assert '中文字体' in r.get_json()['message']
                    continue
            assert r.status_code == 200, (fmt, r.status_code, r.get_data()[:120])
            assert mime in r.mimetype, (fmt, r.mimetype)
            cd = r.headers['Content-Disposition']
            assert cd.startswith("attachment; filename=export.%s" % fmt)
            assert quote('矩阵的秩 讲义') in cd, '中文文件名要走 filename*'
            assert body_ok(r), fmt
        # 只读性：导出后 status/content 一律不变（「已导出」不污染暂存区语义）
        from database import db
        row = db.session.get(AgentArtifact, aid)
        assert row.status == 'draft' and row.content == _MD


def test_http_export_owner_and_gates(ctx):
    """暂存区是私人空间：无 token 401、教师也看不到学生产物 404、discarded 可导。"""
    c = ctx['c']
    with ctx['app'].app_context():
        tk_s = _register(c, 'ag66_e2')
        a = _mk_artifact(_user('ag66_e2'))
        aid = a.id
        tk_t = _register(c, 'ag66_e2t', role='teacher')
    for fmt in ('md', 'docx', 'pdf', 'ipynb'):
        url = '/api/agent/artifacts/%d/export.%s' % (aid, fmt)
        r = c.get(url)
        assert r.status_code == 401, '%s 未登录必须 401' % fmt
        r = c.get(url, headers=_auth(tk_t))
        assert r.status_code == 404, '%s 教师不得看学生产物（不暴露存在性）' % fmt
        r = c.get('/api/agent/artifacts/999999/export.%s' % fmt, headers=_auth(tk_s))
        assert r.status_code == 404
    # 丢弃的也能导（回收站里的正文仍是用户的，get_artifact 本就含 discarded）
    from agent.store import discard_artifact
    with ctx['app'].app_context():
        discard_artifact(_user('ag66_e2'), aid)
    r = c.get('/api/agent/artifacts/%d/export.md' % aid, headers=_auth(tk_s))
    assert r.status_code == 200 and '# 章节讲义' in r.get_data(as_text=True)


def test_http_export_mindmap_only(ctx):
    """补丁四：导图单独导出——graph TD 双形态、旧 mindmap 语法升级、无图 400。"""
    from urllib.parse import quote
    c = ctx['c']
    graph_md = ('# 讲义\n\n正文段落。\n\n```mermaid\ngraph TD\n'
                '  A[卷积神经网络] --> B[卷积层]\n'
                '  B --> C[3x3 卷积]\n```\n')
    legacy_md = ('# 讲义\n\n```mermaid\nmindmap\n  root((人工智能))\n'
                 '    机器学习\n      监督学习\n```\n')
    nested_md = ('# 讲义\n\n- 人工智能\n  - 机器学习\n'
                 '    - 监督学习\n- 深度学习\n')
    plain_md = '只有正文没有图\n\n- 一\n- 二\n- 三\n'
    with ctx['app'].app_context():
        tk = _register(c, 'ag66_e6')
        u = _user('ag66_e6')
        id_g = _mk_artifact(u, title='CNN 导图', content=graph_md, kind='mindmap').id
        id_l = _mk_artifact(u, title='旧导图', content=legacy_md, kind='mindmap').id
        id_n = _mk_artifact(u, title='嵌套列表', content=nested_md, kind='mindmap').id
        id_p = _mk_artifact(u, title='无导图', content=plain_md, kind='advice').id
    r = c.get('/api/agent/artifacts/%d/export.mm' % id_g, headers=_auth(tk))
    assert r.status_code == 200, r.get_json()
    body = r.get_data(as_text=True)
    assert 'text/markdown' in r.mimetype
    assert quote('CNN 导图-思维导图.md') in r.headers['Content-Disposition']
    assert '## 层级大纲' in body and '- 卷积层' in body
    assert '```mermaid\ngraph TD' in body, '单独导出必须是 graph TD（Typora 8.x 可渲染）'
    # 旧 mindmap 语法存量产物：单独导出直接升级成 graph TD，不再带 mindmap 图类型
    r2 = c.get('/api/agent/artifacts/%d/export.mm' % id_l, headers=_auth(tk))
    b2 = r2.get_data(as_text=True)
    assert 'graph TD' in b2 and '人工智能' in b2
    assert '\nmindmap\n' not in b2, '旧图类型不得带进单独导出'
    # 嵌套列表形态回落（新模板产物无 mermaid 块时）
    r3 = c.get('/api/agent/artifacts/%d/export.mm' % id_n, headers=_auth(tk))
    assert r3.status_code == 200 and '- 监督学习' in r3.get_data(as_text=True)
    # 真没导图：400 如实说，不拿正文冒充
    r4 = c.get('/api/agent/artifacts/%d/export.mm' % id_p, headers=_auth(tk))
    assert r4.status_code == 400 and '思维导图' in r4.get_json()['message']


def test_http_agent_attach_and_chat_with_file(ctx, monkeypatch):
    """补丁四：附件解析（文本收/PDF·zip 拒）+ 带附件对话落库进模型窗口。"""
    import io
    from database.models import AiChatMessage
    c = ctx['c']
    tk = _register(c, 'ag66_e7')
    r = c.post('/api/agent/attach', headers=_auth(tk),
               data={'file': (io.BytesIO('附件文本要点'.encode('utf-8')), 'notes.md')},
               content_type='multipart/form-data')
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['text'] == '附件文本要点'
    r = c.post('/api/agent/attach', headers=_auth(tk),
               data={'file': (io.BytesIO(b'PK\x03\x04fake'), 'pack.zip')},
               content_type='multipart/form-data')
    assert r.status_code == 400 and 'docx' in r.get_json()['message']
    r = c.post('/api/agent/attach', headers=_auth(tk),
               data={'file': (io.BytesIO(b'%PDF-1.4 fake'), 'paper.pdf')},
               content_type='multipart/form-data')
    assert r.status_code == 400, 'PDF 无提取依赖，如实拒而不凑'
    # 只发附件（空问题）也合法：默认催办句 + 附件正文拼进用户句
    seen = _stub_chat(monkeypatch, ['我已读取附件内容'])
    r2 = c.post('/api/agent/chat', headers=_auth(tk), json={
        'message': '', 'attachments': [{'name': 'notes.md', 'text': '附件文本要点'}]})
    assert r2.status_code == 200, r2.get_json()
    last_user = [m for m in seen['messages'] if m['role'] == 'user'][-1]
    assert '〔附件：notes.md〕' in last_user['content']
    assert '请结合我上传的附件内容进行回答' in last_user['content']
    with ctx['app'].app_context():
        msg = (AiChatMessage.query
               .filter_by(conversation_id=r2.get_json()['conversation_id'], role='user')
               .order_by(AiChatMessage.id.desc()).first())
        assert '附件文本要点' in msg.content, '附件随用户句落库，后续轮次不丢'


def test_http_export_pdf_no_font_500(ctx, monkeypatch):
    """缺字体是环境问题：如实 500 带原因，不拿英文字体凑一份乱码 PDF。"""
    import agent.exporters as ex
    c = ctx['c']
    with ctx['app'].app_context():
        tk = _register(c, 'ag66_e3')
        a = _mk_artifact(_user('ag66_e3'))
        aid = a.id
    monkeypatch.setattr(ex, '_cjk_font', lambda: None)
    r = c.get('/api/agent/artifacts/%d/export.pdf' % aid, headers=_auth(tk))
    assert r.status_code == 500
    assert '中文字体' in r.get_json()['message']
    # 同一产物其余三格式不受影响（降级面只限于 PDF 这一格）
    assert c.get('/api/agent/artifacts/%d/export.md' % aid,
                 headers=_auth(tk)).status_code == 200


def test_http_export_filename_fallback_and_empty_body(ctx):
    """空标题回退「形态名_id」；空正文四格式都不炸，ipynb 至少留一个 cell。"""
    import json
    from urllib.parse import quote
    c = ctx['c']
    with ctx['app'].app_context():
        tk = _register(c, 'ag66_e4')
        a1 = _mk_artifact(_user('ag66_e4'), title='  ')
        a2 = _mk_artifact(_user('ag66_e4'), title='空正文', content='', kind='advice')
        id1, id2 = a1.id, a2.id
    r = c.get('/api/agent/artifacts/%d/export.md' % id1, headers=_auth(tk))
    assert r.status_code == 200
    assert quote('结构化讲义_%d.md' % id1) in r.headers['Content-Disposition']
    r = c.get('/api/agent/artifacts/%d/export.ipynb' % id2, headers=_auth(tk))
    assert r.status_code == 200
    nb = json.loads(r.get_data(as_text=True))
    assert len(nb['cells']) >= 1, '空正文也要产出合法 ipynb'
    for fmt in ('md', 'docx'):
        assert c.get('/api/agent/artifacts/%d/export.%s' % (id2, fmt),
                     headers=_auth(tk)).status_code == 200, fmt


# ── 升级批①：长期画像按条沉淀（memory.py）────────────────────

def _agent_of(username, role='student'):
    from agent.store import ensure_default_agent
    return ensure_default_agent(_user(username))


def test_formula_and_font_plumbing(ctx):
    """导出层公式落字 + 字体哈希/探针两条链（升级批②）。"""
    import hashlib
    from agent import exporters as ex
    from agent import formula
    from agent import fonts

    # 公式：常见物理/化学/数学记号压成 Unicode
    assert formula.render(r'$E=mc^{2}$') == 'E=mc²'
    assert formula.render(r'\ce{2H2 + O2 -> 2H2O}') == '2H₂ + O₂ → 2H₂O'
    assert formula.render(r'H_{2}O + CO_{2} -> H_{2}CO_{3}') == 'H₂O + CO₂ → H₂CO₃'
    assert formula.render(r'$\frac{a}{b} \le \alpha$') == '(a)/(b) ≤ α'
    # 正文安全：普通下划线标识符不得被当成下标
    assert formula.render('snake_case_name') == 'snake_case_name'

    # 块树：标题/正文转换，代码块原样
    blocks = ex.parse_md_blocks('## 结论 $x^{2}$\n\n反应 H_{2}O -> H_{2}\n\n```\na_1 = x^2\n```')
    conv = ex._mathify(blocks)
    assert conv[0][2].endswith('x²')
    assert conv[1][1] == '反应 H₂O → H₂'
    assert conv[-1][2] == 'a_1 = x^2', '代码块里的 _ 和 ^ 是运算符，不得转'

    # 字体哈希：登记了就按登记值判，未登记不校验（不校验 ≠ 不可用）
    import tempfile
    import os
    fd, path = tempfile.mkstemp(suffix='.ttf')
    os.write(fd, b'not-a-real-font')
    os.close(fd)
    try:
        assert fonts.sha256_of(path) == hashlib.sha256(b'not-a-real-font').hexdigest()
        assert fonts.verify(path, 'deadbeef') is False
        assert fonts.verify(path, fonts.sha256_of(path)) is True
        assert fonts.verify(path, None) is True
    finally:
        os.remove(path)

    # 字体链路状态可查（/agent/status 也回传这一项）
    st = fonts.status()
    assert set(st) >= {'cjk', 'math', 'bundled_dir', 'manifest_entries'}
    assert st['cjk'], '本机应至少有一个能画汉字的中文字体'


def test_math_font_really_has_symbols(ctx):
    """数学符号链不是「文件名对上就算」：探针字必须真在 cmap 里。"""
    from agent import fonts
    p = fonts.math_path()
    if p is None:
        pytest.skip('本机没有数学符号字体')
    assert fonts.probe(p, '∑∫√'), '数学字体缺探针符号'
    # DejaVu 这类「有符号没汉字」的字体只配当 fallback，不能当中文字体
    if 'DejaVu' in p:
        assert not fonts.probe(p, '汉字'), 'DejaVu 不应被判定为中文字体'


def test_memory_extract_dedupe_and_cap(ctx, monkeypatch):
    """规则抽取只认真实陈述、重复不叠行、超上限删最旧。"""
    from agent import memory as mem
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag67_m1')
        a = _agent_of('ag67_m1')
        added = mem.extract_from_chat(
            a, '我的目标是考研上岸；我不擅长极限计算。记住，以后用一句话总结。')
        kinds = {x['kind'] for x in added}
        assert 'goal' in kinds, '「我的目标是…」应沉淀为目标'
        assert 'weakness' in kinds, '「我不擅长…」应沉淀为薄弱点'
        # 重复同一句不新增（unique(agent_id, kind, content) + 显式查重）
        assert mem.extract_from_chat(a, '我的目标是考研上岸。') == [], '重复句不得叠行'
        # 上限：同类超限删最旧（memory._evict 用模块常量，可 monkeypatch）
        monkeypatch.setattr(mem, 'MAX_MEMORY_PER_KIND', 2)
        for i in range(3):
            mem.add_item(a, 'goal', '目标%d号' % i)
        goals = mem.summary(a)['goals']
        assert len(goals) == 2 and '目标0号' not in goals, '超上限应删最旧'
        # 空泛句子不入档（宁可漏记不误记）
        assert mem.extract_from_chat(a, '今天天气不错，随便问问。') == []


def test_memory_sync_is_per_kind_and_legacy_import(ctx):
    """update_profile 的 memory 是逐类同步：改目标不牵连薄弱点；旧 JSON 惰性导入。"""
    from database import db
    from agent import memory as mem
    from agent.store import update_profile
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag67_m2')
        u = _user('ag67_m2')
        a = _agent_of('ag67_m2')
        mem.add_item(a, 'weakness', '立体几何薄弱')
        _ok, err = update_profile(u, a.id, memory={'goals': ['过四级', '过四级', ' ']})
        assert err is None, err
        s = mem.summary(a)
        assert s['goals'] == ['过四级'], '去重且忽略空白'
        assert s['weaknesses'] == ['立体几何薄弱'], '改目标不得清掉薄弱点'

        # 旧 memory_json 惰性导入：表里一条都没有时才搬
        _register(ctx['c'], 'ag67_m3')
        a2 = _agent_of('ag67_m3')
        a2.memory_json = {'goals': ['旧目标A'], 'weaknesses': ['旧薄弱B']}
        db.session.commit()
        s2 = mem.summary(a2)
        assert s2['goals'] == ['旧目标A'] and s2['weaknesses'] == ['旧薄弱B']
        assert mem.import_legacy(a2) == 0, '导入过一次就不再重复'


# ── 升级批①：会话历史 5 端点 ───────────────────────────────

def test_http_conversations_crud_and_owner(ctx, monkeypatch):
    c = ctx['c']
    tok = _register(c, 'ag67_c1')
    other = _register(c, 'ag67_c2')
    _stub_chat(monkeypatch, ['好的'])
    r = c.post('/api/agent/conversations', headers=_auth(tok), json={})
    assert r.status_code == 201, r.get_json()
    cid = r.get_json()['item']['id']
    # 空会话在列表里（刷新页面也能回到它）
    items = c.get('/api/agent/conversations', headers=_auth(tok)).get_json()['items']
    assert [x['id'] for x in items] == [cid] and items[0]['message_count'] == 0
    # 续聊同一串
    r = c.post('/api/agent/chat', headers=_auth(tok),
               json={'message': '继续聊', 'conversation_id': cid})
    assert r.status_code == 200
    r = c.get('/api/agent/conversations/%d/messages' % cid, headers=_auth(tok))
    body = r.get_json()
    assert [m['role'] for m in body['items']] == ['user', 'assistant']
    # 改名
    r = c.patch('/api/agent/conversations/%d' % cid, headers=_auth(tok),
                json={'title': '新标题'})
    assert r.status_code == 200 and r.get_json()['item']['title'] == '新标题'
    r = c.patch('/api/agent/conversations/%d' % cid, headers=_auth(tok),
                json={'title': 'x' * 101})
    assert r.status_code == 400, '标题超列宽必须 400，不能静默截断'
    # 他人一律 404（不暴露存在性）
    assert c.get('/api/agent/conversations/%d/messages' % cid,
                 headers=_auth(other)).status_code == 404
    assert c.patch('/api/agent/conversations/%d' % cid, headers=_auth(other),
                   json={'title': '偷改'}).status_code == 404
    assert c.delete('/api/agent/conversations/%d' % cid,
                    headers=_auth(other)).status_code == 404
    assert c.get('/api/agent/conversations',
                 headers=_auth(other)).get_json()['items'] == []
    # 脏 agent_id 与 _pick_agent 同口径
    assert c.get('/api/agent/conversations?agent_id=abc',
                 headers=_auth(tok)).status_code == 404
    # 删除后消息也不可读
    r = c.delete('/api/agent/conversations/%d' % cid, headers=_auth(tok))
    assert r.status_code == 200
    assert c.get('/api/agent/conversations/%d/messages' % cid,
                 headers=_auth(tok)).status_code == 404


def test_http_conversation_delete_unbinds_artifact(ctx, monkeypatch):
    """删会话只解绑产物来源，不删产物（暂存区是用户资产）。"""
    from database import db
    from agent.models import AgentArtifact
    from agent.store import save_artifact
    c = ctx['c']
    tok = _register(c, 'ag67_c3')
    r = c.post('/api/agent/conversations', headers=_auth(tok), json={})
    cid = r.get_json()['item']['id']
    with ctx['app'].app_context():
        art = save_artifact(_user('ag67_c3'), 'advice', '对话引出的建议', '正文',
                            agent=_agent_of('ag67_c3'), origin='chat',
                            conversation_id=cid)
        art_id = art.id
    r = c.delete('/api/agent/conversations/%d' % cid, headers=_auth(tok))
    assert r.status_code == 200 and r.get_json()['unbound'] == 1, r.get_json()
    with ctx['app'].app_context():
        row = db.session.get(AgentArtifact, art_id)
        assert row is not None, '产物不得跟着会话被删'
        assert row.conversation_id is None, '来源会话应解绑'


# ── 升级批②：工具调用 + 流式端点 ──────────────────────────────

def _stub_chat_seq(monkeypatch, seq):
    """按调用次序依次吐出不同分片序列的替身（模拟「先查工具、再作答」）。"""
    import ai_service.services as svc
    calls = []
    it = iter(seq)

    def fake(messages, system):
        calls.append({'messages': [dict(m) for m in messages], 'system': system})
        try:
            chunks = next(it)
        except StopIteration:
            chunks = ['（替身没有更多分片）']
        for ch in chunks:
            yield ch
    monkeypatch.setattr(svc, 'chat_stream_iter', fake)
    return calls


def test_chat_tool_loop_two_steps(ctx, monkeypatch):
    """模型先回工具动作、再回答案：工具结果回灌、整轮只扣一次额度。"""
    from database import db
    from database.models import AiQuota
    c = ctx['c']
    tok = _register(c, 'ag67_t1')
    calls = _stub_chat_seq(monkeypatch, [
        ['{"tool": "wrong_answers", "args": {"limit": 3}}'],
        ['你错题本里有 3 道未攻克的题，先重做这几道。'],
    ])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '我错题本里有什么'})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['reply'].startswith('你错题本里')
    assert body['steps'] == 2 and body['tools'][0]['name'] == 'wrong_answers'
    assert len(calls) == 2
    second = calls[1]['messages']
    assert any('【工具结果 · wrong_answers】' in m['content'] for m in second), \
        '工具结果必须回灌给模型，否则第二轮等于没查'
    with ctx['app'].app_context():
        u = _user('ag67_t1')
        assert db.session.get(AiQuota, u.id).used_today == 1, '整轮只扣一次额度'


def test_chat_tool_loop_exhausted_is_honest(ctx, monkeypatch):
    """三步步步都查工具：如实汇总已查内容，不编一个「完整回答」。"""
    c = ctx['c']
    tok = _register(c, 'ag67_t2')
    action = ['{"tool": "profile_snapshot", "args": {}}']
    _stub_chat_seq(monkeypatch, [action, action, action])
    r = c.post('/api/agent/chat', headers=_auth(tok), json={'message': '我该学什么'})
    assert r.status_code == 200
    body = r.get_json()
    assert body['steps'] == 3
    assert '没有收敛' in body['reply'] or '如实' in body['reply'], body['reply'][:80]


def test_http_chat_stream_events_and_single_charge(ctx, monkeypatch):
    import json
    from database import db
    from database.models import AiChatMessage, AiQuota
    c = ctx['c']
    tok = _register(c, 'ag67_s1')
    _stub_chat(monkeypatch, ['第一段', '第二段'])
    r = c.post('/api/agent/chat/stream', headers=_auth(tok),
               json={'message': '今天学什么'}, buffered=True)
    assert r.status_code == 200
    assert r.headers['Content-Type'].startswith('text/event-stream')
    events = [json.loads(x[5:].strip())
              for x in r.get_data(as_text=True).splitlines() if x.startswith('data:')]
    types = [e['type'] for e in events]
    assert types[0] == 'meta' and types[-1] == 'done' and 'delta' in types, types
    assert ''.join(e['delta'] for e in events if e['type'] == 'delta') == '第一段第二段'
    cid = events[0]['conversation_id']
    with ctx['app'].app_context():
        rows = (AiChatMessage.query.filter_by(conversation_id=cid)
                .order_by(AiChatMessage.id).all())
        assert [m.role for m in rows] == ['user', 'assistant']
        assert rows[1].content == '第一段第二段', '流式也要整段落库（不能只存最后一片）'
        u = _user('ag67_s1')
        assert db.session.get(AiQuota, u.id).used_today == 1


def test_http_stream_quota_and_validation(ctx, monkeypatch):
    """流式端点的错误分流：额度不足 429、空消息 400、脏 Agent 404，都不是流。"""
    c = ctx['c']
    tok = _register(c, 'ag67_s2')

    def fake_quota(user):
        return False, {'used_today': 999, 'daily_limit': 1}
    import ai_service.gate as gate
    monkeypatch.setattr(gate, 'check_ai_quota', fake_quota)
    r = c.post('/api/agent/chat/stream', headers=_auth(tok), json={'message': 'hi'})
    assert r.status_code == 429, r.get_data(as_text=True)[:120]
    monkeypatch.undo()
    assert c.post('/api/agent/chat/stream', headers=_auth(tok),
                  json={'message': '  '}).status_code == 400
    assert c.post('/api/agent/chat/stream', headers=_auth(tok),
                  json={'message': 'hi', 'agent_id': 'abc'}).status_code == 404


# ── 升级批①：入参校验与溢出回传 ────────────────────────────

def test_http_input_validation_hardened(ctx):
    """名称对齐 String(30)、非字符串 400、limit 负值不炸、memory 非法 400。"""
    c = ctx['c']
    tok = _register(c, 'ag67_v1')
    r = c.post('/api/agent/profiles', headers=_auth(tok), json={'name': '长' * 31})
    assert r.status_code == 400 and '30' in r.get_json()['message']
    r = c.post('/api/agent/profiles', headers=_auth(tok), json={'name': 123})
    assert r.status_code == 400
    r = c.post('/api/agent/profiles', headers=_auth(tok), json={'name': '正常名字'})
    aid = r.get_json()['item']['id']
    r = c.put('/api/agent/profiles/%d' % aid, headers=_auth(tok),
              json={'memory': {'goals': '不是数组'}})
    assert r.status_code == 400
    # limit=-1 在 SQLite 是「不限」、PG 会直接报错：入口统一夹到 1..200
    assert c.get('/api/agent/artifacts?limit=-1', headers=_auth(tok)).status_code == 200
    assert c.get('/api/agent/artifacts?limit=abc', headers=_auth(tok)).status_code == 200


def test_generate_reports_trimmed(ctx, monkeypatch):
    """暂存溢出如实回传 trimmed（旧实现静默把旧草稿转进「已丢弃」）。"""
    from agent import store as st
    monkeypatch.setattr(st, 'MAX_DRAFT_PER_USER', 1)
    _stub_suggest(monkeypatch)
    c = ctx['c']
    tok = _register(c, 'ag67_v2')
    r1 = c.post('/api/agent/generate', headers=_auth(tok), json={'kind': 'advice'})
    assert r1.status_code == 201 and r1.get_json()['trimmed'] == 0
    r2 = c.post('/api/agent/generate', headers=_auth(tok), json={'kind': 'advice'})
    assert r2.status_code == 201 and r2.get_json()['trimmed'] >= 1, r2.get_json()




def _head(rel, base=BASE):
    old = subprocess.run(['git', 'show', '%s:%s' % (base, rel)],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        return None
    return old.stdout


def test_head_baseline_red():
    reach = subprocess.run(['git', 'cat-file', '-e', '%s^{commit}' % BASE],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip('基线 %s 不可达（浅克隆环境），跳过反向验牙' % BASE)
    old = _head('agent/routes.py')
    assert old is None, '基线里竟已有 agent/routes.py，验牙失效'
    assert os.path.isfile(os.path.join(ROOT, 'agent', 'routes.py'))
    gates = _head('tests/test_module_boundaries.py')
    assert gates and '_BP_TOTAL = 27' in gates, '基线蓝图总数应为 27'
    reg = _head('app_factory/registry.py')
    assert reg and "'agent'" not in reg, '基线注册表不应含 agent'


def test_head_baseline_batch2_red():
    # 批② 接线前基线 913ead1（批① 收尾）：批② 两件不存在、门禁快照仍是旧值
    reach = subprocess.run(['git', 'cat-file', '-e', '%s^{commit}' % BASE2],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip('基线 %s 不可达（浅克隆环境），跳过反向验牙' % BASE2)
    for rel in ('agent/engine.py', 'agent/context.py'):
        assert _head(rel, BASE2) is None, '基线里竟已有 %s，验牙失效' % rel
        assert os.path.isfile(os.path.join(ROOT, *rel.split('/')))
    routes = _head('agent/routes.py', BASE2)
    assert routes and 'api_agent_chat' not in routes and 'api_agent_suggestions' not in routes
    gates = _head('tests/test_module_boundaries.py', BASE2)
    assert gates and "'agent': 3" in gates and "'agent': 10" in gates, \
        '基线快照应为批① 的 3 文件/10 端点'


def test_head_baseline_batch3_red():
    # 批③ 接线前基线 6c8f3cd（批② 代码提交）：生成面与教师向指令全不存在
    reach = subprocess.run(['git', 'cat-file', '-e', '%s^{commit}' % BASE3],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip('基线 %s 不可达（浅克隆环境），跳过反向验牙' % BASE3)
    eng = _head('agent/engine.py', BASE3)
    assert eng and 'agent_generate' not in eng, '基线 engine 不应有生成编排'
    assert '_TEACH_ASK' not in eng, '基线教师侧还固定走 rule'
    assert os.path.isfile(os.path.join(ROOT, 'agent', 'engine.py'))
    routes = _head('agent/routes.py', BASE3)
    assert routes and 'api_agent_generate' not in routes
    gates = _head('tests/test_module_boundaries.py', BASE3)
    assert gates and "'agent': 12" in gates and "'agent': 13" not in gates, \
        '基线端点快照应为批② 的 12'


def test_head_baseline_batch4_red():
    # 批④ 接线前基线 63f93f2（批③ 代码提交）：导出面与 notebook 边全不存在
    reach = subprocess.run(['git', 'cat-file', '-e', '%s^{commit}' % BASE4],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip('基线 %s 不可达（浅克隆环境），跳过反向验牙' % BASE4)
    assert _head('agent/exporters.py', BASE4) is None, '基线里竟已有 exporters，验牙失效'
    assert os.path.isfile(os.path.join(ROOT, 'agent', 'exporters.py'))
    routes = _head('agent/routes.py', BASE4)
    assert routes and 'api_agent_export_md' not in routes
    gates = _head('tests/test_module_boundaries.py', BASE4)
    assert gates and "'agent': 13" in gates and "'agent': 17" not in gates, \
        '基线端点快照应为批③ 的 13'
    assert "'agent': ('agent', ('ai_service', 'database', 'utils'), False)" in gates, \
        '基线出向白名单不应含 notebook'


def test_head_baseline_batch6_red():
    # 批⑥ 接线前基线 2663d34（批⑤ docs 收尾）：门 20 尚未存在，但
    # store.py 当时已是域内唯一 StudyMaterial 写点（批⑥ 只升格结构约束，
    # 行为本就没变）。验牙验的是「新门不射旧码」——旧码已满足新门，旧门
    # 文件本身少一个 def。一旦未来谁把旧码改到不满足新门，本行不会误伤，
    # 因为 _head(...) 取的是固定历史而非浮动 HEAD。
    reach = subprocess.run(['git', 'cat-file', '-e', '%s^{commit}' % BASE5],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip('基线 %s 不可达（浅克隆环境），跳过反向验牙' % BASE5)
    gates = _head('tests/test_module_boundaries.py', BASE5)
    assert gates is not None
    assert 'test_agent_artifacts_must_pass_staging' not in gates, \
        '基线不应已有门 20 函数，否则本门不是本批新增'
    assert 'v8.6 批⑥ 新增门 20' not in gates
    assert os.path.isfile(os.path.join(ROOT, 'tests', 'test_module_boundaries.py'))
    # 批⑤ 前端已落地：Layout 已挂 `.agent-fab` 悬浮球，本批零前端改动
    layout = _head('frontend/src/views/Layout.vue', BASE5)
    assert layout and '.agent-fab' in layout, '基线批⑤ 已挂悬浮球，本批零前端改动'
    ws = _head('frontend/src/views/AgentWorkspace.vue', BASE5)
    assert ws and '/api/agent/status' in ws, '基线批⑤ 新页已存'
