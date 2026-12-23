# -*- coding: utf-8 -*-
"""agent 域只读工具集（v8.6 升级批②）：让 Agent 能查数，而不是只靠一段快照。

为什么要工具：升级前 Agent 是「提示词编排 + 单次生成」——把一份 1200 字的现状
快照塞进 system，模型只能在那份快照的范围内说话，问「我错题本里哪几道反复错」
就只能泛泛而谈。工具把「查数」从提示词里挪到函数里：模型先决定查什么，再基于
真实结果作答。

三条硬约束（都由门禁钉住，不是风格偏好）：

1. **只读**。本文件不写库：没有 `session.add/commit/delete`，也不 import 任何
   产出/资料表。写操作只有两个（落暂存产物、导入资料空间），它们在 store.py，
   且必须由用户确认——「Agent 自己动手改数据」不在本批范围。
2. **归属只认 user_id**。工具入参只有 `user` 与 `agent`，没有「查别人」的参数
   入口；教师工具也只在本人创建的考试里聚合（v7.68 既定口径）。
3. **输出有界**。每条工具结果截到 `TOOL_TEXT_LIMIT`（1200 字）：工具结果会随
   对话一起落库并进历史窗口，不封顶就是把 prompt 撑爆。
"""
from database import db
from database.models import (Exam, ExamStudent, KnowledgeMastery, KnowledgePoint, Notebook,
                             Question, Result, StudyNote, StudyPlan, WrongAnswerRecord)

from agent.context import build_snapshot

# 单条工具结果上限（进对话历史的就是这段文本）
TOOL_TEXT_LIMIT = 1200
# 单次工具调用最多返回几行
TOOL_ROW_LIMIT = 10


def _cap(text):
    text = (text or '').strip()
    return text[:TOOL_TEXT_LIMIT]


def _limit(args, default=5, high=TOOL_ROW_LIMIT):
    try:
        n = int((args or {}).get('limit', default))
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, high))


def _kw(args):
    return str((args or {}).get('keyword') or '').strip()[:40]


def tool_profile_snapshot(user, agent, args):
    """当前学习/教学现状快照（就是 system 里那段画像背景，可让模型按需重读）。"""
    text, _fallback = build_snapshot(user, agent)
    return _cap(text) or '暂无学习记录'


def tool_wrong_answers(user, agent, args):
    """错题本里未攻克的题（按累计答错次数倒序）。"""
    rows = (WrongAnswerRecord.query
            .filter_by(user_id=user.id, is_mastered=False)
            .order_by(WrongAnswerRecord.wrong_count.desc(),
                      WrongAnswerRecord.last_wrong_at.desc())
            .limit(_limit(args)).all())
    if not rows:
        return '错题本里没有未攻克的题。'
    lines = []
    for r in rows:
        stem = (r.question.content if r.question else '') or '（题目已删除）'
        stem = ' '.join(stem.split())[:60]
        lines.append('· #%d 错 %d 次：%s' % (r.question_id, r.wrong_count or 1, stem))
    return _cap('\n'.join(lines))


def tool_knowledge_mastery(user, agent, args):
    """掌握度最低的知识点（原始 level，不套展示衰减）。"""
    rows = (KnowledgeMastery.query.filter_by(user_id=user.id)
            .order_by(KnowledgeMastery.level.asc()).limit(_limit(args)).all())
    if not rows:
        return '还没有知识点掌握度数据。'
    lines = []
    for m in rows:
        kp = db.session.get(KnowledgePoint, m.knowledge_point_id)
        if kp is None:
            continue
        lines.append('· %s：掌握度 %d（答 %d 对 %d）'
                     % (kp.name, int(m.level or 0), m.total_attempts or 0,
                        m.total_correct or 0))
    return _cap('\n'.join(lines)) or '还没有知识点掌握度数据。'


def tool_materials(user, agent, args):
    """我的资料空间里的资料（可按关键词过滤标题/正文）。

    查询口在 `store.search_materials`：资料表只许住在 store.py（门 20），工具
    不另开第二个入口。
    """
    from agent.store import search_materials
    rows = search_materials(user, _kw(args), _limit(args))
    if not rows:
        return '资料空间里没有匹配的资料。'
    lines = ['· %s（%s，%d 字）' % (r['title'], r['kind'], r['content_len'])
             for r in rows]
    return _cap('\n'.join(lines))


def tool_notes(user, agent, args):
    """我的学习笔记（可按关键词过滤标题/正文）。"""
    q = StudyNote.query.filter_by(user_id=user.id)
    kw = _kw(args)
    if kw:
        q = q.filter(db.or_(StudyNote.title.contains(kw),
                            StudyNote.content.contains(kw)))
    rows = q.order_by(StudyNote.updated_at.desc()).limit(_limit(args)).all()
    if not rows:
        return '没有匹配的笔记。'
    lines = []
    for r in rows:
        body = ' '.join((r.content or '').split())[:50]
        lines.append('· %s：%s' % (r.title, body))
    return _cap('\n'.join(lines))


def tool_teacher_exams(user, agent, args):
    """本人创建的考试与成绩概况（教师视角，本仓无班级表，按名单聚合）。"""
    exams = (Exam.query.filter_by(creator_id=user.id)
             .order_by(Exam.start_time.desc()).limit(_limit(args, default=3)).all())
    if not exams:
        return '近期没有创建过考试。'
    lines = []
    for e in exams:
        invited = ExamStudent.query.filter_by(exam_id=e.id).count()
        rows = Result.query.filter_by(exam_id=e.id).all()
        seg = '· 考试「%s」状态=%s，邀请 %d 人，已出成绩 %d 人' % (
            (e.title or '')[:20], e.status, invited, len(rows))
        scored = [r.score / r.total_score * 100 for r in rows if r.total_score]
        if scored:
            seg += '，平均得分率 %.0f%%' % (sum(scored) / len(scored))
        lines.append(seg)
    return _cap('\n'.join(lines))


def tool_review_due(user, agent, args):
    """最久没复习的错题（本仓没有「下次复习时间」字段，用距上次答错的天数近似）。"""
    from datetime import datetime
    rows = (WrongAnswerRecord.query
            .filter_by(user_id=user.id, is_mastered=False)
            .order_by(WrongAnswerRecord.last_wrong_at.asc())
            .limit(_limit(args)).all())
    if not rows:
        return '错题本里没有待复习的题。'
    now = datetime.utcnow()
    lines = []
    for r in rows:
        days = max((now - r.last_wrong_at).days, 0) if r.last_wrong_at else 0
        stem = (r.question.content if r.question else '') or '（题目已删除）'
        lines.append('· 已 %d 天未复习 · 错 %d 次：%s'
                     % (days, r.wrong_count or 1, ' '.join(stem.split())[:50]))
    return _cap('\n'.join(lines))


def tool_study_plans(user, agent, args):
    """我的学习计划与未完成任务（只看本人的 active 计划）。"""
    plans = (StudyPlan.query.filter_by(user_id=user.id, status='active')
             .order_by(StudyPlan.created_at.desc()).limit(_limit(args, default=3)).all())
    if not plans:
        return '当前没有进行中的学习计划。'
    lines = []
    for p in plans:
        tasks = p.tasks
        todo = [t for t in tasks if t.status != 'done']
        seg = '· 计划「%s」共 %d 项，未完成 %d 项' % (p.title[:20], len(tasks), len(todo))
        due = [t for t in todo if t.due_date]
        if due:
            seg += '，最近截止 %s' % min(t.due_date for t in due).isoformat()
        lines.append(seg)
        for t in todo[:3]:
            lines.append('  - %s（%s）' % ((t.title or '')[:40], t.task_type))
    return _cap('\n'.join(lines))


def tool_question_bank(user, agent, args):
    """题库检索（按题干/知识点关键词），只给题干与知识点，不给答案。"""
    kw = _kw(args)
    q = Question.query
    if kw:
        q = q.filter(db.or_(Question.content.contains(kw),
                            Question.knowledge.contains(kw)))
    rows = q.order_by(Question.id.desc()).limit(_limit(args)).all()
    if not rows:
        return '题库里没有匹配的题目。'
    lines = []
    for r in rows:
        stem = ' '.join((r.content or '').split())[:60]
        lines.append('· #%d［%s］%s' % (r.id, (r.knowledge or '未标知识点')[:20], stem))
    return _cap('\n'.join(lines))


def tool_notebooks(user, agent, args):
    """我的代码笔记本（标题/语言/最近更新），不含 cell 内容。"""
    rows = (Notebook.query.filter_by(user_id=user.id, status='active')
            .order_by(Notebook.updated_at.desc()).limit(_limit(args)).all())
    if not rows:
        return '还没有代码笔记本。'
    from utils.timeutil import fmt_local
    return _cap('\n'.join('· %s（%s，更新于 %s）'
                          % ((n.title or '')[:30], n.language,
                             fmt_local(n.updated_at, '%Y-%m-%d %H:%M'))
                          for n in rows))


# 工具注册表：name -> (函数, 一行说明, 参数说明)。说明会拼进 system 提示词，
# 所以必须短——每多一句都在挤模型的上下文窗口。
TOOLS = {
    'profile_snapshot': (tool_profile_snapshot, '当前学习/教学现状快照', '无参数'),
    'wrong_answers': (tool_wrong_answers, '错题本未攻克的题',
                      '{"limit": 1-10}'),
    'review_due': (tool_review_due, '最久未复习的错题', '{"limit": 1-10}'),
    'knowledge_mastery': (tool_knowledge_mastery, '掌握度最低的知识点',
                          '{"limit": 1-10}'),
    'study_plans': (tool_study_plans, '学习计划与未完成任务',
                    '{"limit": 1-10}'),
    'materials': (tool_materials, '我的资料空间里的资料',
                  '{"keyword": "可选", "limit": 1-10}'),
    'notes': (tool_notes, '我的学习笔记', '{"keyword": "可选", "limit": 1-10}'),
    'notebooks': (tool_notebooks, '我的代码笔记本', '{"limit": 1-10}'),
    'question_bank': (tool_question_bank, '题库检索（不给答案）',
                      '{"keyword": "必填", "limit": 1-10}'),
    'teacher_exams': (tool_teacher_exams, '本人考试的名单与成绩概况',
                      '{"limit": 1-10}'),
}

# 动作协议里允许出现的键（模型偶尔多写 explanation，忽略即可）
_ACTION_KEYS = ('tool', 'args')


def tool_names():
    return sorted(TOOLS)


def tool_catalog():
    """给 system 提示词用的工具清单（纯文本，短）。"""
    lines = []
    for name in tool_names():
        _fn, desc, arg_desc = TOOLS[name]
        lines.append('- %s：%s，参数 %s' % (name, desc, arg_desc))
    return '\n'.join(lines)


def run_tool(user, agent, name, args=None):
    """执行一个只读工具。返回 {'ok', 'name', 'summary', 'text'}。

    未知工具不抛异常（模型可能编名字）：返回 ok=False + 可用清单，让下一轮自己改。
    """
    item = TOOLS.get(str(name or '').strip())
    if item is None:
        return {'ok': False, 'name': name, 'summary': '未知工具',
                'text': '没有这个工具，可用：' + '、'.join(tool_names())}
    fn, desc, _arg_desc = item
    try:
        text = fn(user, agent, args if isinstance(args, dict) else {})
    except Exception:
        return {'ok': False, 'name': name, 'summary': desc + ' 调用失败',
                'text': '工具执行失败，请改用现有信息作答。'}
    return {'ok': True, 'name': name, 'summary': desc, 'text': text}


def parse_action(text):
    """模型输出 → 工具动作；不是动作返回 None。

    协议刻意用**单对象 JSON**而不是函数调用格式：不引 tool_calling 依赖、不改
    ai_service 的 client，任何模型都能照着写。判定收得很紧（必须含 tool 键且
    是已知工具名），避免把正文里的 JSON 示例误当动作。
    """
    import json
    s = (text or '').strip()
    if not s.startswith('{') or not s.endswith('}'):
        return None
    try:
        data = json.loads(s)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    name = str(data.get('tool') or '').strip()
    if name not in TOOLS:
        return None
    args = data.get('args')
    return {'tool': name, 'args': args if isinstance(args, dict) else {},
            'raw': {k: data[k] for k in _ACTION_KEYS if k in data}}
