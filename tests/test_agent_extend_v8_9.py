# -*- coding: utf-8 -*-
"""v8.9 关系/导入导出/共享/同步 回归：Agent 与用户的关系加深那一批。

覆盖四组：

1. **关系更强**：设默认（旧默认自动摘除）、新建 Agent 时把用户既有学习数据同步
   进画像（source=auto）；
2. **导入导出**：配置包/产物包往返，名称冲突自动加后缀，坏 schema 拒收；
3. **共享**：模板分享成社区帖 → 列表可查 → 他人套用（fork_count 自增）；
   产物只读链接可读、过期即失效；
4. **同步**：习题产物 → 考试/作业**草稿**（不发布），仅教师可用，major 缺失如实 400。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。
"""
import datetime

import pytest

ROOT_QUIZ = (
    '第1题【单选题】难度：简单\n'
    '题干：水的化学式是？\n'
    'A. CO2\n'
    'B. H2O\n'
    'C. NaCl\n'
    'D. O2\n'
    '答案：B\n'
    '解析：水由两个氢原子和一个氧原子组成。\n'
    '知识点：化学式\n'
    '\n'
    '第2题【多选题】难度：中等\n'
    '题干：下列属于碱金属的是？\n'
    'A. 锂\n'
    'B. 钠\n'
    'C. 铁\n'
    'D. 钾\n'
    '答案：ABD\n'
    '解析：铁是过渡金属。\n'
    '知识点：元素周期表,金属性\n'
)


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


def _register(c, name, role='student'):
    r = c.post('/api/register', json={'username': name, 'password': 'ag87-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _major(name='同步专业'):
    from database import db
    from database.models import Major
    m = Major.query.filter_by(name=name).first()
    if m is None:
        m = Major(name=name)
        db.session.add(m)
        db.session.commit()
    return m


def _knowledge_point(name='同步测试知识点'):
    """知识点必须挂在章节→课程→专业下（三列表都 NOT NULL），建链后返回 KP。"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint
    kp = KnowledgePoint.query.filter_by(name=name).first()
    if kp is None:
        major = _major()
        course = Course(name='同步课程', major_id=major.id)
        db.session.add(course)
        db.session.flush()
        chapter = Chapter(name='同步章节', course_id=course.id)
        db.session.add(chapter)
        db.session.flush()
        kp = KnowledgePoint(name=name, chapter_id=chapter.id)
        db.session.add(kp)
        db.session.commit()
    return kp


# ── ① 关系更强 ────────────────────────────────────────────────

def test_set_default_profile_moves_flag(ctx):
    from agent.store import create_profile, ensure_default_agent, get_profile, set_default_profile
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag87_s_default')
        u = _user('ag87_s_default')
        first = ensure_default_agent(u)
        second, err = create_profile(u, '第二助手')
        assert err is None
        assert first.is_default and not second.is_default
        agent, err = set_default_profile(u, second.id)
        assert err is None and agent.is_default
        assert not get_profile(u, first.id).is_default, '旧默认必须摘掉'
        assert ensure_default_agent(u).id == second.id, '读取路径也跟着换'
        again, err = set_default_profile(u, 999999)
        assert again is None and err


def test_profile_sync_from_records(ctx):
    from agent.memory import summary
    from agent.store import ensure_default_agent
    from database import db
    from database.models import KnowledgeMastery, StudyPlan
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag87_s_sync')
        u = _user('ag87_s_sync')
        plan = StudyPlan(user_id=u.id, title='期末冲刺', start_date=datetime.date.today())
        kp = _knowledge_point()
        db.session.add(plan)
        db.session.commit()
        db.session.add(KnowledgeMastery(user_id=u.id, knowledge_point_id=kp.id, level=20.0))
        db.session.commit()
        agent = ensure_default_agent(u)
        mem = summary(agent)
        assert any('期末冲刺' in g for g in mem['goals']), mem
        assert any('同步测试知识点' in w for w in mem['weaknesses']), mem
        from agent.models import AgentMemoryItem
        src = {m.source for m in AgentMemoryItem.query.filter_by(agent_id=agent.id).all()}
        assert src == {'auto'}, '同步来的条目应标 auto'


# ── ② 导入导出 ────────────────────────────────────────────────

def test_profile_pack_roundtrip_and_suffix(ctx):
    from agent.portable import PROFILE_SCHEMA, import_profile, profile_payload
    from agent.store import create_profile, ensure_default_agent
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag87_s_pack')
        u = _user('ag87_s_pack')
        ensure_default_agent(u)
        src, err = create_profile(u, '打包助手', '你是一位严谨的助教', 'custom')
        assert err is None
        from agent.memory import sync_kind
        sync_kind(src, 'goal', ['过六级'])
        payload = profile_payload(src)
        assert payload['schema'] == PROFILE_SCHEMA and payload['memory']['goals'] == ['过六级']
        # 同名再导入 → 自动加后缀，不覆盖原 Agent
        clone, err = import_profile(u, payload)
        assert err is None and clone.name == '打包助手-导入', clone.name
        from agent.memory import summary
        assert summary(clone)['goals'] == ['过六级']
        bad, err = import_profile(u, {'schema': 'agent-profile/9', 'name': 'x'})
        assert bad is None and '版本' in err


def test_artifact_pack_roundtrip(ctx):
    from agent.portable import ARTIFACT_SCHEMA, export_artifacts, import_artifacts
    from agent.store import list_artifacts, save_artifact
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag87_s_apack')
        u = _user('ag87_s_apack')
        save_artifact(u, 'quiz', '打包题集', ROOT_QUIZ)
        pack = export_artifacts(u)
        assert pack['schema'] == ARTIFACT_SCHEMA and pack['count'] >= 1
        # 包是给「换环境/给别人」的：导进另一个账号才有意义（v8.10 起同账号导入
        # 会按 title+content 查重，全被跳过——同一份资产不该在暂存区翻倍）
        _register(ctx['c'], 'ag87_s_apack2')
        u2 = _user('ag87_s_apack2')
        before = len(list_artifacts(u2, status='all'))
        n, skipped, err = import_artifacts(u2, pack)
        assert err is None and n >= 1 and skipped == 0
        assert len(list_artifacts(u2, status='all')) == before + n
        # 再导一次：全是重复条目，一条都不该新增
        again, dup, err = import_artifacts(u2, pack)
        assert err is None and again == 0 and dup == n, (again, dup)
        assert len(list_artifacts(u2, status='all')) == before + n
        bad, dup_bad, err = import_artifacts(u2, {'schema': 'agent-artifacts/9',
                                                  'items': []})
        assert bad == 0 and '版本' in err
        empty, dup_empty, err = import_artifacts(u2, {'items': []})
        assert empty == 0 and err


# ── ③ 共享 ───────────────────────────────────────────────────

def test_share_profile_to_community_and_fork(ctx):
    from agent.share import fork_profile, list_templates, share_profile_to_community
    from agent.store import create_profile, ensure_default_agent, list_profiles
    from database import db
    from database.models import CommunityPost
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'ag87_s_share')
        owner = _user('ag87_s_share')
        ensure_default_agent(owner)
        src, err = create_profile(owner, '分享助手', '耐心讲解', 'learning')
        assert err is None
        from agent.memory import sync_kind
        sync_kind(src, 'goal', ['通过期末'])
        share, err = share_profile_to_community(owner, src)
        assert err is None and share.post_id
        post = db.session.get(CommunityPost, share.post_id)
        assert post is not None and post.category == 'resource' and not post.deleted
        assert 'Agent模板' in (post.tags or '')
        items = list_templates()
        assert any(i['post_id'] == share.post_id and i['name'] == '分享助手' for i in items)
        # 静态段优先于 <token>：/agent/shared/templates 必须命中列表而不是被当令牌
        r = ctx['c'].get('/api/agent/shared/templates', headers=_auth(tok))
        assert r.status_code == 200, r.get_json()
        assert any(i['post_id'] == share.post_id for i in r.get_json()['items'])
        # 他人套用
        _register(ctx['c'], 'ag87_s_fork')
        other = _user('ag87_s_fork')
        forked, err = fork_profile(other, share.post_id)
        assert err is None, err
        assert forked.name == '分享助手'
        from agent.memory import summary
        assert summary(forked)['goals'] == ['通过期末']
        assert any(p['id'] == forked.id for p in list_profiles(other))
        assert share.fork_count == 1, '套用次数要自增'
        none_agent, err = fork_profile(other, 999999)
        assert none_agent is None and '不是 Agent 模板' in err


def test_artifact_share_link_read_and_expire(ctx):
    from agent.share import create_artifact_link, read_shared
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from utils.timeutil import utcnow
    with ctx['app'].app_context():
        _register(ctx['c'], 'ag87_s_link')
        u = _user('ag87_s_link')
        ensure_default_agent(u)
        a = save_artifact(u, 'summary', '链接文档', '# 摘要\n正文内容')
        share, err = create_artifact_link(u, a)
        assert err is None and share.token
        again, err = create_artifact_link(u, a)
        assert again.id == share.id, '有效期内复用同一 token'
        payload, err = read_shared(share.token)
        assert err is None and payload['content'].startswith('# 摘要')
        assert payload['scope'] == 'login', '无学校字段，口径如实退化为登录可看'
        share.expires_at = utcnow() - datetime.timedelta(hours=1)
        db.session.commit()
        stale, err = read_shared(share.token)
        assert stale is None and '过期' in err
        missing, err = read_shared('not-a-token')
        assert missing is None and '失效' in err


# ── ④ 同步到考试/作业草稿 ─────────────────────────────────────

def test_parse_quiz_markdown():
    from agent.quiz import parse_questions
    items = parse_questions(ROOT_QUIZ)
    assert len(items) == 2
    q1, q2 = items
    assert q1['type'] == 'single_choice' and q1['difficulty'] == 'easy'
    assert q1['options'] == ['CO2', 'H2O', 'NaCl', 'O2'], '选项不带字母前缀'
    assert q1['answer'] == 'B' and '两个氢原子' in q1['analysis']
    assert q2['type'] == 'multiple_choice' and q2['answer'] == 'ABD'
    assert q2['difficulty'] == 'medium'
    assert parse_questions('随便一段没有题目的话') == []


def test_sync_requires_teacher_and_major(ctx):
    from agent.store import ensure_default_agent, save_artifact
    with ctx['app'].app_context():
        token = _register(ctx['c'], 'ag87_s_stu')
        u = _user('ag87_s_stu')
        ensure_default_agent(u)
        a = save_artifact(u, 'quiz', '学生题集', ROOT_QUIZ)
        r = ctx['c'].post('/api/agent/artifacts/%d/sync' % a.id,
                          json={'target': 'exam', 'major_id': _major().id},
                          headers=_auth(token))
        assert r.status_code == 403, r.get_json()


def test_sync_to_exam_and_homework_draft(ctx):
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from database.models import Exam, Question
    from homework.models import Homework
    with ctx['app'].app_context():
        token = _register(ctx['c'], 'ag87_t_sync', role='teacher')
        t = _user('ag87_t_sync')
        ensure_default_agent(t)
        major = _major()
        art = save_artifact(t, 'quiz', '同步题集', ROOT_QUIZ)

        r = ctx['c'].post('/api/agent/artifacts/%d/sync' % art.id,
                          json={'target': 'exam', 'major_id': major.id},
                          headers=_auth(token))
        assert r.status_code == 201, r.get_json()
        body = r.get_json()
        assert body['question_count'] == 2 and body['edit_path'].startswith('/exams/')
        exam = db.session.get(Exam, body['id'])
        assert exam is not None and exam.status == 'draft' and exam.creator_id == t.id
        assert len(exam.exam_questions) == 2

        r2 = ctx['c'].post('/api/agent/artifacts/%d/sync' % art.id,
                           json={'target': 'homework', 'major_id': major.id},
                           headers=_auth(token))
        assert r2.status_code == 201, r2.get_json()
        hw = db.session.get(Homework, r2.get_json()['id'])
        assert hw is not None and hw.status == 'draft'
        assert len(hw.hw_questions) == 2
        # 题目真进了题库（creator 是同步的教师）
        assert Question.query.filter_by(creator_id=t.id).count() >= 4

        # 缺专业且无课程可反推 → 400 明说
        r3 = ctx['c'].post('/api/agent/artifacts/%d/sync' % art.id,
                           json={'target': 'exam'}, headers=_auth(token))
        assert r3.status_code == 400 and '专业' in r3.get_json()['message']
        # 目标非法 → 400
        r4 = ctx['c'].post('/api/agent/artifacts/%d/sync' % art.id,
                           json={'target': 'bounty'}, headers=_auth(token))
        assert r4.status_code == 400


def test_sync_rejects_artifact_without_questions(ctx):
    from agent.store import ensure_default_agent, save_artifact
    with ctx['app'].app_context():
        token = _register(ctx['c'], 'ag87_t_noq', role='teacher')
        t = _user('ag87_t_noq')
        ensure_default_agent(t)
        a = save_artifact(t, 'advice', '纯建议', '这周建议多做题，注意休息。')
        r = ctx['c'].post('/api/agent/artifacts/%d/sync' % a.id,
                          json={'target': 'exam', 'major_id': _major().id},
                          headers=_auth(token))
        assert r.status_code == 400 and '没有识别到题目' in r.get_json()['message']
