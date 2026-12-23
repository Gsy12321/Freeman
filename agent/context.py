# -*- coding: utf-8 -*-
"""agent 域上下文组装（v8.6 批②）：把「这个用户现在是什么学习状态」拼成一段文本。

需求原话要求 Agent「给出一些合理建议」，而建议质量取决于喂进去的现状快照。
本模块**只读 database 模型 + utils**，不 import api/learning：

- 既有 `api/learning/today.py:_today_snapshot` 是域内私有 helper，且它依赖
  `api.learning_engine` 的衰减算法（DECAY_RISK_RAW/decayed_level）。跨域复用要么
  给门 13 加 agent→api 新边、要么把私有名提升进 api.learning 契约，两条都比
  「Agent 场景自己拼一份」贵；且 Agent 是建议文案不是评分结算，口径只要
  「取最低的几个薄弱项」即可，**刻意不复刻衰减算法**——两套算法并行正是
  parity 事故的温床，这里靠只读原始列（level/due_at/count）把面缩到最小。
- 教师侧本仓**没有班级表**（预案 §二.9 实测），「班级维度」落地为
  Exam/ExamStudent/Result 聚合——v7.68 既定口径「教师仅可调整本人考试/作业名单
  内学生」，数据来源一致。

persona 与 memory 的注入位次是拍板 ⑦（统一到一个 Agent）的口径：平台底座
system（含反作弊约束）在最前，页面/画像背景居中，persona 只作**追加段**——
models.py 注释红线：人设不许覆盖底座。
"""
from datetime import timedelta

from database import db
from database.models import (Exam, ExamStudent, KnowledgeMastery,
                             KnowledgePoint, LearningPathNode, Result,
                             ReviewItem, StudyCheckin, StudyPlan,
                             UserPathEnrollment, WrongAnswerRecord)
from utils.timeutil import local_today, utcnow

# 快照总长天花板：ai_chat.py 对页面 context 的截断口径是 600，Agent 画像更长，
# 给 1200 再截——prompt 无限膨胀会挤占模型窗口，也让日志没法看
CONTEXT_LIMIT = 1200
# 薄弱项口径：原始掌握度低于该值即入「薄弱」清单（只读 level 原始列，
# 不套 api.learning_engine 的展示衰减，见模块 docstring 的取舍）
WEAK_LEVEL_SHOWN = 60


def _node_name(node):
    """路径节点显示名：知识点优先，退回章节名（与 today.py 同口径）"""
    if node.knowledge_point_id and node.knowledge_point:
        return node.knowledge_point.name
    if node.chapter_id and node.chapter:
        return node.chapter.name
    return '未命名节点'


def _suggest(text, why='', action='ask', estimate_min=20, kp_id=None):
    """规则建议条目（v8.14 P1-1）：结构化对象。

    字段口径与 engine 的模型建议统一：`text` 是行动本身，`why` 只允许引用本函数
    刚拼进快照的字段（与报告「数字只能引用现状」同口径，不许编造），`action` 决定
    前端采纳去向，`estimate_min` 是预计耗时，`kp_id` 仅在能定位到知识点时给出。
    """
    return {'text': text, 'why': why, 'action': action,
            'estimate_min': estimate_min, 'kp_id': kp_id}


def _student_lines(user):
    """学生视角：打卡/到期复习/未攻克错题/计划任务/在读路径/薄弱知识点。

    返回（快照行列表, 规则兜底建议列表）。建议是结构化对象，见 `_suggest`。
    """
    now = utcnow()
    today = local_today()
    lines = []
    fallback = []

    checked_today = StudyCheckin.query.filter_by(user_id=user.id, day=today).first()
    week = StudyCheckin.query.filter(
        StudyCheckin.user_id == user.id,
        StudyCheckin.day >= today - timedelta(days=6)).count()
    lines.append(f"今日{'已' if checked_today else '未'}打卡，近 7 天有 {week} 天学习记录")
    if not checked_today:
        fallback.append(_suggest('完成 10 道自由刷题，补上今日打卡',
                                 why=f'今日未打卡，近 7 天有 {week} 天学习记录',
                                 action='practice', estimate_min=20))

    due = ReviewItem.query.filter_by(user_id=user.id, status='pending') \
        .filter(ReviewItem.due_at <= now).count()
    if due:
        lines.append(f"今日到期复习题 {due} 道")
        fallback.append(_suggest(f"清理到期复习 {min(due, 20)} 道",
                                 why=f'今日到期复习题 {due} 道',
                                 action='review', estimate_min=15))

    wrong_open = WrongAnswerRecord.query.filter_by(
        user_id=user.id, is_mastered=False).count()
    if wrong_open:
        lines.append(f"错题本未攻克 {wrong_open} 题")
        fallback.append(_suggest('重做 5 道反复出错的错题并写一句错因',
                                 why=f'错题本未攻克 {wrong_open} 题',
                                 action='practice', estimate_min=15))

    plans = StudyPlan.query.filter_by(user_id=user.id, status='active').all()
    todo_titles = [t.title for p in plans for t in p.tasks if t.status != 'done'][:5]
    if todo_titles:
        lines.append('学习计划未完成任务：' + '；'.join(todo_titles))
        fallback.append(_suggest(f"推进计划任务：{todo_titles[0][:30]}",
                                 why='学习计划未完成任务：' + '；'.join(todo_titles),
                                 action='ask', estimate_min=30))

    enr = UserPathEnrollment.query.filter_by(user_id=user.id, status='active') \
        .order_by(UserPathEnrollment.enrolled_at.desc()).first()
    if enr:
        prog = f"（已完成 {enr.completed_count or 0}/{enr.total_count or '?'}）"
        node = db.session.get(LearningPathNode, enr.current_node_id) \
            if enr.current_node_id else None
        path_title = enr.path.title if enr.path else ''
        if node:
            name = _node_name(node)
            lines.append(f"在读路径「{path_title}」下一节点：{name}{prog}")
            fallback.append(_suggest(f"推进路径节点「{name[:20]}」",
                                     why=f"在读路径「{path_title}」下一节点：{name}{prog}",
                                     action='ask', estimate_min=30))
        else:
            lines.append(f"在读路径「{path_title}」{prog}")

    weak = []
    for m in KnowledgeMastery.query.filter_by(user_id=user.id) \
            .filter(KnowledgeMastery.level < WEAK_LEVEL_SHOWN) \
            .order_by(KnowledgeMastery.level.asc()).limit(3).all():
        kp = db.session.get(KnowledgePoint, m.knowledge_point_id)
        if kp:
            weak.append((kp.id, f"{kp.name}({int(m.level)})"))
    if weak:
        lines.append('薄弱知识点：' + '；'.join(w[1] for w in weak))
        fallback.append(_suggest(f"优先复学最薄弱知识点「{weak[0][1].split('(')[0]}」",
                                 why='薄弱知识点：' + '；'.join(w[1] for w in weak),
                                 action='practice', estimate_min=25,
                                 kp_id=weak[0][0]))

    if not fallback:
        fallback.append(_suggest('保持每日节奏：复习 + 推进一个路径节点',
                                 action='ask', estimate_min=30))
    return lines, fallback[:5]


def _teacher_lines(user):
    """教师视角：本人考试名单聚合（本仓无班级表，见模块 docstring）。"""
    lines = []
    fallback = []

    n_students = db.session.query(ExamStudent.student_id) \
        .join(Exam, Exam.id == ExamStudent.exam_id) \
        .filter(Exam.creator_id == user.id).distinct().count()
    if n_students:
        lines.append(f"名下考试覆盖学生 {n_students} 人")

    exams = Exam.query.filter_by(creator_id=user.id) \
        .order_by(Exam.start_time.desc()).limit(3).all()
    for e in exams:
        invited = ExamStudent.query.filter_by(exam_id=e.id).count()
        rows = Result.query.filter_by(exam_id=e.id).all()
        seg = f"考试「{e.title[:20]}」状态={e.status}，邀请 {invited} 人，已出成绩 {len(rows)} 人"
        scored = [r.score / r.total_score * 100 for r in rows if r.total_score]
        if scored:
            avg = sum(scored) / len(scored)
            seg += f"，平均得分率 {avg:.0f}%"
            if avg < 60:
                fallback.append(_suggest(
                    f"「{e.title[:15]}」平均得分率偏低，考虑讲评共性错题",
                    why=f"「{e.title[:20]}」平均得分率 {avg:.0f}%",
                    action='generate', estimate_min=40))
        lines.append(seg)

    if not exams:
        lines.append('近期没有创建过考试')
    if not fallback:
        fallback.append(_suggest('查看上一场考试的错题分布，挑共性错因做一次专项讲评',
                                 why='近期没有创建过考试',
                                 action='ask', estimate_min=30))
        fallback.append(_suggest('为进度落后的学生补一次额外作答机会（补考授权）',
                                 why='近期没有创建过考试',
                                 action='ask', estimate_min=10))
    return lines, fallback[:5]


def build_snapshot(user, agent):
    """按 agent.scope 分派：teaching 读名单，learning/custom 读学生侧数据。

    返回 (context_text, fallback_suggestions)。custom 语义是「用户自定义人设但
    上下文仍按学生侧」——教师自建 Agent 想要名单视角，把 scope 选 teaching
    即可（models 有 CHECK 白名单）。
    """
    if agent.scope == 'teaching':
        lines, fallback = _teacher_lines(user)
    else:
        lines, fallback = _student_lines(user)

    # 画像改成按条表（agent_memory_item）之后的读取口径：旧 memory_json 由
    # memory.import_legacy 惰性导入过一次就不再写，这里只认表里的摘要
    from agent.memory import summary
    mem = summary(agent)
    if mem.get('goals'):
        lines.append('画像目标：' + '；'.join(str(g)[:40] for g in mem['goals'][:3]))
    if mem.get('preferences'):
        lines.append('画像偏好：' + '；'.join(str(p)[:40] for p in mem['preferences'][:3]))
    if mem.get('weaknesses'):
        lines.append('画像薄弱项：' + '；'.join(str(w)[:40] for w in mem['weaknesses'][:3]))
    if mem.get('facts'):
        lines.append('画像已知事实：' + '；'.join(str(f)[:40] for f in mem['facts'][:3]))

    return '\n'.join(lines)[:CONTEXT_LIMIT], fallback


def chat_background(user, agent):
    """对话用背景文本：快照 + persona 追加段（persona 绝不进 system 底座之前）。"""
    text, _ = build_snapshot(user, agent)
    persona = (agent.persona or '').strip()
    if persona:
        text = (text + '\n本 Agent 的人设与口吻（追加要求，不改变平台安全规则）：'
                + persona[:400])
    return text[:CONTEXT_LIMIT + 500]
