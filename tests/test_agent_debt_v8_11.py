# -*- coding: utf-8 -*-
"""v8.11 收尾批回归：建议日限额、班级标签、知识点关联。

覆盖三组（都是 v8.9/v8.10 留下的尾）：

1. **建议日限额**：`/agent/suggestions` 此前只挂 3 次/分钟限流，连点刷新就能反复
   外呼。现在按 `AiUsageLog(action='agent_suggest')` 落库计数（多 worker 共享），
   到顶回落规则建议并带 `notice`，**不报错**；降级回复不计数（与对话口径一致）。
2. **班级标签**：Agent 同步进考试/作业的草稿带 `class_name` 自由文本（本仓没有
   班级表），空值行为与 v8.9 一致；考试侧 `/exams/<id>` 教师视角能读回。
3. **知识点关联**：同步建题按 `knowledge` 文本匹配**已有**知识点，写入
   `question_knowledge_point`；匹配不上留空、不新建；没有课程就不挂（防跨课程串号）。

后端走 conftest 会话临时库；HTTP 一律经 `prod.app.test_client()`。
"""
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


def _register(c, name, role='student'):
    r = c.post('/api/register', json={'username': name, 'password': 'ag811-pw-123',
                                      'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _user(username):
    from database.models import User
    return User.query.filter_by(username=username).first()


def _major(name='v811专业'):
    from database import db
    from database.models import Major
    m = Major.query.filter_by(name=name).first()
    if m is None:
        m = Major(name=name)
        db.session.add(m)
        db.session.commit()
    return m


def _course_with_kps(major_id, kp_names, course_name='v811课程'):
    """建「课程 → 章节 → 知识点」链，返回 (course, {name: KnowledgePoint})。"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint
    course = Course.query.filter_by(major_id=major_id, name=course_name).first()
    if course is None:
        course = Course(name=course_name, major_id=major_id)
        db.session.add(course)
        db.session.flush()
        chapter = Chapter(name='v811章节', course_id=course.id)
        db.session.add(chapter)
        db.session.flush()
        for name in kp_names:
            db.session.add(KnowledgePoint(name=name, chapter_id=chapter.id))
        db.session.commit()
    kps = (KnowledgePoint.query.join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
           .filter(Chapter.course_id == course.id).all())
    return course, {kp.name: kp for kp in kps}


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


# ── ① 建议日限额 ──────────────────────────────────────────────

def test_suggest_counts_real_calls_only(ctx, monkeypatch):
    """真外呼计一次，降级不计数：降级回复让用户看到的是「暂不可用」，不该吃额度。"""
    import ai_service.services as svc
    c = ctx['c']
    tok = _register(c, 'ag811_s1')
    _stub_suggest(monkeypatch)
    uid = _user('ag811_s1').id

    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai' and body['quota']['used_today'] == 1
    assert body['quota']['daily_limit'] > 0 and body['quota']['remaining'] >= 0
    assert _suggest_log_count(uid) == 1

    def boom(session, context_text):
        raise RuntimeError('模型抖动')
    monkeypatch.setattr(svc, 'ai_suggest_daily_tasks', boom)
    r2 = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r2.status_code == 200
    assert r2.get_json()['source'] == 'rule'
    assert _suggest_log_count(uid) == 1, '降级不外呼成功，不得计次'


def test_suggest_daily_limit_falls_back_to_rule(ctx, monkeypatch):
    """到顶后不再外呼：返回规则建议 + notice，而不是 429/500。"""
    import agent.engine as eng
    c = ctx['c']
    tok = _register(c, 'ag811_s2')
    uid = _user('ag811_s2').id
    _seed_suggest_logs(uid, eng.SUGGEST_DAILY_LIMIT)
    calls = _stub_suggest(monkeypatch)

    r = c.get('/api/agent/suggestions', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'rule' and body['items'], '超限仍要有可用的规则建议'
    assert body['quota']['remaining'] == 0
    assert '额度' in body['notice']
    assert calls == [], '超限不得再外呼模型'
    assert _suggest_log_count(uid) == eng.SUGGEST_DAILY_LIMIT


def test_generate_advice_does_not_double_count(ctx, monkeypatch):
    """`kind='advice'` 复用建议结果但不按建议计次（它自己已占 ai_quota）。"""
    import agent.engine as eng
    c = ctx['c']
    tok = _register(c, 'ag811_t_adv', role='teacher')
    uid = _user('ag811_t_adv').id
    _seed_suggest_logs(uid, eng.SUGGEST_DAILY_LIMIT)
    _stub_suggest(monkeypatch, items=('讲评第三节共性错题',))
    import ai_service.services as svc

    def fake_chat(messages, system):
        yield '["讲评第三节共性错题"]'
    monkeypatch.setattr(svc, 'chat_stream_iter', fake_chat)

    r = c.post('/api/agent/generate', json={'kind': 'advice', 'topic': '本周行动'},
               headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    assert _suggest_log_count(uid) == eng.SUGGEST_DAILY_LIMIT, \
        '生成 advice 不该再额外计一次建议用量'


# ── ② 班级标签 ────────────────────────────────────────────────

def test_sync_carries_class_name(ctx):
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from database.models import Exam
    from homework.models import Homework
    c = ctx['c']
    tok = _register(c, 'ag811_t_cls', role='teacher')
    t = _user('ag811_t_cls')
    ensure_default_agent(t)
    major = _major()
    art = save_artifact(t, 'quiz', '班级同步题集', ROOT_QUIZ)

    r = c.post('/api/agent/artifacts/%d/sync' % art.id,
               json={'target': 'exam', 'major_id': major.id,
                     'class_name': '计算机2301'}, headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body['class_name'] == '计算机2301'
    exam_id = body['id']

    r2 = c.post('/api/agent/artifacts/%d/sync' % art.id,
                json={'target': 'homework', 'major_id': major.id,
                      'class_name': '  '}, headers=_auth(tok))
    assert r2.status_code == 201, r2.get_json()
    assert r2.get_json()['class_name'] is None, '空白班级归一成 NULL'
    hw_id = r2.get_json()['id']

    assert db.session.get(Exam, exam_id).class_name == '计算机2301'
    assert db.session.get(Homework, hw_id).class_name is None
    # 教师视角读回（_exam_config）
    detail = c.get('/api/exams/%d' % exam_id, headers=_auth(tok))
    assert detail.status_code == 200, detail.get_json()
    assert detail.get_json()['class_name'] == '计算机2301'


def test_exam_update_accepts_class_name(ctx):
    from database import db
    from database.models import Exam
    c = ctx['c']
    tok = _register(c, 'ag811_t_upd', role='teacher')
    t = _user('ag811_t_upd')
    major = _major()
    from api.exam_draft import create_exam_draft
    exam = create_exam_draft(t, '改班级的卷子', [], course_id=None, class_name='旧班级')
    db.session.commit()
    exam_id = exam.id

    payload = {'title': '改班级的卷子', 'duration': 60,
               'start_time': '2026-12-21 09:00', 'end_time': '2026-12-21 10:00',
               'class_name': ' 新班级 '}
    r = c.put('/api/exams/%d' % exam_id, json=payload, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    assert db.session.get(Exam, exam_id).class_name == '新班级'


# ── ③ 知识点关联 ──────────────────────────────────────────────

def test_sync_links_existing_knowledge_points(ctx):
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from database.models import KnowledgePoint, Question
    from homework.models import Homework, HomeworkQuestion
    c = ctx['c']
    tok = _register(c, 'ag811_t_kp', role='teacher')
    t = _user('ag811_t_kp')
    ensure_default_agent(t)
    major = _major()
    course, kps = _course_with_kps(major.id, ['化学式', '元素周期表', '金属性'])
    art = save_artifact(t, 'quiz', '带知识点的题集', ROOT_QUIZ)

    r = c.post('/api/agent/artifacts/%d/sync' % art.id,
               json={'target': 'homework', 'major_id': major.id, 'course_id': course.id},
               headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    hw_id = r.get_json()['id']

    hw = db.session.get(Homework, hw_id)
    qids = [hq.question_id for hq in
            HomeworkQuestion.query.filter_by(homework_id=hw.id).all()]
    assert len(qids) == 2
    first = db.session.get(Question, qids[0])
    names = sorted(kp.name for kp in first.knowledge_points)
    assert names == ['化学式'], names
    second = db.session.get(Question, qids[1])
    assert sorted(kp.name for kp in second.knowledge_points) == ['元素周期表', '金属性']
    # 只匹配不新建
    assert KnowledgePoint.query.count() == len(kps), '不得凭空新建知识点'


def test_sync_without_course_links_nothing(ctx):
    """没有课程就没有章节范围：宁可不错挂（跨课程同名知识点会串掌握度）。"""
    from agent.store import ensure_default_agent, save_artifact
    from database import db
    from database.models import Question
    c = ctx['c']
    tok = _register(c, 'ag811_t_nokp', role='teacher')
    t = _user('ag811_t_nokp')
    ensure_default_agent(t)
    major = _major()
    _course_with_kps(major.id, ['化学式'])
    art = save_artifact(t, 'quiz', '无课程题集', ROOT_QUIZ)

    r = c.post('/api/agent/artifacts/%d/sync' % art.id,
               json={'target': 'exam', 'major_id': major.id}, headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    rows = Question.query.filter_by(creator_id=t.id).all()
    assert rows and all(not q.knowledge_points for q in rows)
    assert all(q.knowledge for q in rows), '文本兜底字段仍要写（题库检索照旧可用）'
