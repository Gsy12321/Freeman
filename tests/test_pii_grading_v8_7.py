# -*- coding: utf-8 -*-
"""v8.7 身份数据分类分级 + 邮箱脱敏整改回归。

用户原话：「现在对于数据库中学生的身份信息以及教师的身份信息等是否做了分类分级
和脱敏」→ 审计结论「有基础防护但无分级体系、email 零脱敏、日志留痕」→
「不用上方案，直接开动整改！」。中途拍板：**注册/改密口令门不收紧**（开发阶段
保留测试便利，p5 取消），主题两账号口令不动。

本版落地口径：
  ① utils/pii.py 单源：四级分级字典 GRADE_LABELS/FIELD_GRADING + mask_email +
     redact_pii（新增身份字段必须登记，否则视为未定级）；
  ② 教师端两个名册端点默认脱敏，?reveal=1 显式取原文（门控不变：require_teacher
     + 考试归属 creator）；/students?search= 仍按邮箱原文 LIKE 服务端命中；
  ③ utils/logger.py 全部 handler 挂 _PiiFormatter，日志行落盘/上屏前洗掉邮箱
     原文（access.log 记完整 URL、notify 记收件人，单源兜住不靠调用点自觉）；
  ④ 前端 ExamDashboard 邀请弹窗加「显示完整邮箱」开关（名册+候选表同步重拉），
     本地 email 二次过滤移除（遮蔽串匹原文必误删，口径交服务端）。

静态门反向验牙钉 BASE=eeb8142（v8.6 补丁四收尾提交，本版接线前 HEAD），
不可复用 596393b/dd46c96；浅克隆不可达时 skip。
"""
import io
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 本版接线前最后一个提交（v8.6 补丁四 test 收尾），验牙基线钉死于此
BASE = 'eeb8142'

STU_EMAIL = 'zhaosen87@edu.cn'
TCH_EMAIL = 'teacher87@school.edu'


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _git_show(path):
    """取 BASE 时点旧码；基线不可达（浅克隆）时 skip。"""
    r = subprocess.run(['git', '-C', ROOT, 'show', f'{BASE}:{path}'],
                       capture_output=True)
    if r.returncode != 0:
        pytest.skip(f'验牙基线 {BASE} 不可达（浅克隆？）: {path}')
    return r.stdout.decode('utf-8', errors='replace')


def _src(rel):
    return io.open(os.path.join(ROOT, rel), encoding='utf-8').read()


@pytest.fixture(scope='module')
def ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    # 限流免疫要走扩展集合（历史上 fixture 只关模块全局那把会漏）
    from utils import security as sec
    holders = set(prod.app.extensions.get('limiter') or ()) | {sec.limiter}
    for lm in holders:
        if lm is not None:
            lm.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        import homework.models  # noqa: F401
        db.create_all()
        c = prod.app.test_client()

        def reg(name, role, email):
            r = c.post('/api/register', json={'username': name, 'password': 'pi87-pw-123',
                                              'email': email, 'role': role})
            assert r.status_code == 200, r.get_json()
            return r.get_json()['token']

        t1 = reg('pi87teacher1', 'teacher', TCH_EMAIL)
        t2 = reg('pi87teacher2', 'teacher', 'other87@school.edu')
        s1 = reg('pi87student1', 'student', STU_EMAIL)
        from database.models import User
        sid = User.query.filter_by(username='pi87student1').first().id

        from datetime import timedelta
        from utils.timeutil import iso_local, utcnow
        now = utcnow()
        r = c.post('/api/exams', json={
            'title': 'pi87 名册测验', 'duration': 60,
            'start_time': iso_local(now - timedelta(hours=1)),
            'end_time': iso_local(now + timedelta(hours=2))}, headers=_auth(t1))
        assert r.status_code == 200, r.get_json()
        exam_id = r.get_json()['id']
        r = c.post(f'/api/exams/{exam_id}/invite', json={'student_ids': [sid]},
                   headers=_auth(t1))
        assert r.status_code == 200, r.get_json()

        yield {'c': c, 't1': t1, 't2': t2, 's1': s1, 'exam': exam_id, 'sid': sid}
        db.session.remove()


# ── pii 单源单元 ────────────────────────────────────────────────

def test_mask_email_boundaries():
    from utils.pii import mask_email
    assert mask_email('zhangsan@edu.cn') == 'z***@edu.cn'
    assert mask_email('a@qq.com') == '*@qq.com'          # 单字符 local 不叠原文
    assert mask_email('ab@qq.com') == 'a***@qq.com'
    assert mask_email('x+y@sub.domain.org') == 'x***@sub.domain.org'
    assert mask_email('UPPER@X.COM') == 'U***@X.COM'
    assert mask_email(None) is None and mask_email('') == ''  # 空值不造假
    assert mask_email('broken-no-at') == '***'                # 脏值宁可全遮


def test_redact_pii_wipes_emails_in_text():
    from utils.pii import redact_pii
    line = ('GET http://h/api/students?search=gao@test.cn&course_id=3 '
            '- IP: 10.0.0.1 - mail cc prof_a@x.edu.cn done')
    out = redact_pii(line)
    assert 'gao@test.cn' not in out and 'prof_a@x.edu.cn' not in out
    assert 'g***@test.cn' in out and 'p***@x.edu.cn' in out
    assert 'course_id=3' in out  # 非 PII 参数不误伤


def test_redact_pii_never_raises():
    from utils.pii import redact_pii
    # 日志兜底路径：非字符串进、字符串出，绝不抛
    assert isinstance(redact_pii(b'bytes\xff'), str)
    assert redact_pii(123) == '123'


def test_pii_formatter_masks_log_records():
    import logging
    from utils.logger import _PiiFormatter
    buf = []
    h = logging.Handler()
    h.setFormatter(_PiiFormatter('%(message)s'))
    h.emit = lambda rec: buf.append(h.format(rec))
    lg = logging.getLogger('pi87_gate')
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        lg.info('sent notification to real.student@school.edu ok')
    finally:
        lg.removeHandler(h)
    assert 'real.student@school.edu' not in buf[0], buf[0]
    assert 'r***@school.edu' in buf[0]


def test_field_grading_tracks_user_model():
    """分级字典防漂移：登记的 user.* 列必须是模型真实字段，核心身份字段必须在册。"""
    from database.models import User
    from utils.pii import FIELD_GRADING, GRADE_LABELS
    assert len(GRADE_LABELS) == 4
    for key in FIELD_GRADING:
        table, col = key.split('.')
        if table == 'user':
            assert hasattr(User, col), f'分级字典登记了不存在的列 {key}'
    assert FIELD_GRADING['user.password_hash'][0] == 'L1'
    assert FIELD_GRADING['user.email'][0] == 'L2'


# ── HTTP 分级下发 ───────────────────────────────────────────────

def test_exam_roster_default_masked(ctx):
    r = ctx['c'].get(f"/api/exams/{ctx['exam']}/students", headers=_auth(ctx['t1']))
    assert r.status_code == 200, r.get_json()
    row = [x for x in r.get_json() if x['id'] == ctx['sid']][0]
    assert row['email'] == 'z***@edu.cn'
    assert STU_EMAIL not in r.data.decode('utf-8')  # 整份响应不含原文


def test_exam_roster_reveal_returns_plaintext(ctx):
    r = ctx['c'].get(f"/api/exams/{ctx['exam']}/students?reveal=1",
                     headers=_auth(ctx['t1']))
    assert r.status_code == 200
    row = [x for x in r.get_json() if x['id'] == ctx['sid']][0]
    assert row['email'] == STU_EMAIL


def test_exam_roster_gates_unchanged(ctx):
    # 非创建者教师与学生都进不来（reveal 不改变门，只改变字段形态）
    url = f"/api/exams/{ctx['exam']}/students"
    assert ctx['c'].get(url, headers=_auth(ctx['t2'])).status_code == 403
    assert ctx['c'].get(url + '?reveal=1', headers=_auth(ctx['t2'])).status_code == 403
    assert ctx['c'].get(url, headers=_auth(ctx['s1'])).status_code == 403


def test_students_list_masked_reveal_and_search(ctx):
    c = ctx['c']
    r = c.get('/api/students', headers=_auth(ctx['t1']))
    assert r.status_code == 200
    hit = [x for x in r.get_json() if x['id'] == ctx['sid']]
    assert hit and hit[0]['email'] == 'z***@edu.cn'
    r = c.get('/api/students?reveal=1', headers=_auth(ctx['t1']))
    hit = [x for x in r.get_json() if x['id'] == ctx['sid']][0]
    assert hit['email'] == STU_EMAIL
    # 服务端 search 按原文 LIKE：输全邮箱仍能命中（返回行本身保持遮蔽）
    r = c.get('/api/students', query_string={'search': STU_EMAIL},
              headers=_auth(ctx['t1']))
    ids = [x['id'] for x in r.get_json()]
    assert ctx['sid'] in ids
    row = [x for x in r.get_json() if x['id'] == ctx['sid']][0]
    assert row['email'] == 'z***@edu.cn'


def test_students_list_student_forbidden_even_with_reveal(ctx):
    r = ctx['c'].get('/api/students?reveal=1', headers=_auth(ctx['s1']))
    assert r.status_code == 403
    # 无 token 也进不来
    assert ctx['c'].get('/api/students').status_code in (401, 403)


# ── 静态门 + 反向验牙（钉 BASE=eeb8142） ────────────────────────

def test_pii_module_absent_at_base():
    r = subprocess.run(['git', '-C', ROOT, 'cat-file', '-e', f'{BASE}:utils/pii.py'],
                       capture_output=True)
    if r.returncode != 0:
        return  # 基线没有该文件 = 牙为真
    pytest.fail('utils/pii.py 在基线已存在，反向验牙失效（BASE 钉错？）')


def test_backend_wiring_present_and_absent_at_base():
    sr_now, lg_now = _src('api/student_routes.py'), _src('utils/logger.py')
    assert 'from utils.pii import mask_email' in sr_now
    assert sr_now.count('if reveal else mask_email(') == 2  # 两名册端点都接
    assert '_reveal_requested' in sr_now
    assert lg_now.count('_PiiFormatter(') >= 5              # 4 handler + 类定义
    assert 'class _PiiFormatter(logging.Formatter)' in lg_now
    # 反向验牙：基线旧码不含本版新串
    assert 'mask_email' not in _git_show('api/student_routes.py')
    base_logger = _git_show('utils/logger.py')
    assert '_PiiFormatter' not in base_logger
    assert 'from utils.pii import' not in base_logger


def test_frontend_wiring_present_and_absent_at_base():
    vue = _src('frontend/src/views/ExamDashboard.vue')
    assert 'revealEmail' in vue
    assert 'reloadStudentsWithReveal' in vue
    assert '显示完整邮箱' in vue
    assert 'params.reveal = 1' in vue
    # 旧的本地 email 过滤必删（遮蔽串匹原文会误删服务端命中行）
    assert 's.email.includes(keyword)' not in vue
    base_vue = _git_show('frontend/src/views/ExamDashboard.vue')
    assert 'revealEmail' not in base_vue
    assert 's.email.includes(keyword)' in base_vue  # 证明该删的确实曾存在
