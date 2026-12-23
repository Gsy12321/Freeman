# -*- coding: utf-8 -*-
"""api 域公开的「草稿落库」口（v8.9）：给 Agent 产物同步用的两条建库函数。

为什么要单独一个模块而不是在 agent 里直接写 Exam/Question 表：
agent 是产出域，考试与题库属于在线考试域。门 13 的出向白名单要求跨域引用
**显式收在一处**，本模块就是这个「一处」——agent 侧只传结构化题目与标题，
表结构、状态默认值、缓存失效都留在考试域内，将来考试域改表不必回头改 agent。

两条函数都**只 flush 不 commit**：调用方（agent.sync）要把「建题 + 建卷 + 关联」
放在同一个事务里，任一步失败整体回滚，不留下没有试卷的孤儿题目。
"""
from datetime import timedelta

from database import db
from database.models import (Chapter, Exam, ExamQuestion, ExamStatusEnum,
                             KnowledgePoint, Question)

# `knowledge` 文本里常见的分隔符：半角/全角逗号、顿号、分号、斜杠
_KP_SEPS = ('，', '、', '；', ';', '/', '|')


def knowledge_names(text):
    """把 `knowledge` 文本切成知识点名列表（去重、保序、逐项截断到 80）。"""
    raw = str(text or '')
    for sep in _KP_SEPS:
        raw = raw.replace(sep, ',')
    out = []
    for name in raw.split(','):
        name = name.strip()[:80]
        if name and name not in out:
            out.append(name)
    return out


def link_knowledge_points(rows, course_id):
    """按 `knowledge` 文本把题目挂到**已有**知识点，返回挂上的边数。

    v8.11 收的债：同步建题此前只写 `Question.knowledge` 字符串，而知识点主数据
    源早就是 `question_knowledge_point` 多对多表（v7.53）——结果是 Agent 同步来的
    题在「知识点掌握度/薄弱项/组卷推荐」里全都不算数，看起来像题库漏题。

    三条口径：
    1. **只匹配不新建**：知识点是教师维护的课程结构，自动建一堆积压脏名比不挂
       更糟；匹配不上就留空，教师在题库编辑页手动挂。
    2. **只在课程内匹配**：没有 `course_id` 就没有章节范围，宁可不错挂（跨课程的
       同名知识点挂上去，掌握度会串到别的课）。
    3. **只匹配 active**：已废弃（软删）的知识点不再接纳新题。

    调用方保证在事务内（这里只 flush 不 commit）。
    """
    if not course_id:
        return 0
    wanted = set()
    for q in rows:
        wanted.update(knowledge_names(q.knowledge))
    if not wanted:
        return 0
    kps = (KnowledgePoint.query
           .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
           .filter(Chapter.course_id == course_id,
                   KnowledgePoint.status == 'active',
                   KnowledgePoint.name.in_(sorted(wanted)))
           .all())
    if not kps:
        return 0
    by_name = {}
    for kp in kps:
        by_name.setdefault(kp.name, kp)      # 章内同名由 _chapter_kp_uc 保证唯一
    linked = 0
    for q in rows:
        linked_kps = q.knowledge_points         # 触发一次懒加载，循环内不再查库
        for name in knowledge_names(q.knowledge):
            kp = by_name.get(name)
            if kp is not None and kp not in linked_kps:
                linked_kps.append(kp)
                linked += 1
    return linked


def create_questions(user, items, major_id, course_id=None, source='ai'):
    """批量落题库（不 commit），返回 [Question]。

    `items` 的字段与 `agent.quiz.parse_questions` 输出同形；这里只做类型兜底，
    不做语义猜测——解析不是本模块的事。落库后顺手把 `knowledge` 文本对上
    `question_knowledge_point`（见 `link_knowledge_points`）。
    """
    rows = []
    for it in items:
        options = it.get('options')
        rows.append(Question(
            content=str(it.get('content') or '')[:20000],
            options=(list(options) if options else None),
            answer=str(it.get('answer') or '')[:2000],
            analysis=str(it.get('analysis') or '')[:5000] or None,
            knowledge=str(it.get('knowledge') or '')[:500] or None,
            major_id=major_id, course_id=course_id,
            type=str(it.get('type') or 'single_choice'),
            difficulty=str(it.get('difficulty') or 'medium'),
            source=source, creator_id=user.id, is_public=False,
        ))
    if rows:
        db.session.add_all(rows)
        db.session.flush()
        link_knowledge_points(rows, course_id)
        db.session.flush()
    return rows


def create_exam_draft(user, title, question_rows, description='', duration=60,
                      start_time=None, end_time=None, course_id=None, score=1.0,
                      class_name=None):
    """建一份**草稿态**考试并关联题目，返回 Exam。

    起止时间不传时给「现在 ~ 7 天后」的占位值：Exam 的两列 NOT NULL，而这份卷子
    只是「同步进在线考试」的起点，用户会在编辑页里改成真实考期。

    `class_name`（v8.11）：本仓**没有班级表**（`agent/context.py` 的模块说明也
    记了这一事实），所以这里是自由文本标签而不是外键；空串一律存 NULL，避免
    「有值但值是空」和「没填」在筛选时分成两派。
    """
    from utils.timeutil import utcnow
    from utils.redis_cache import invalidate_exam_cache

    now = utcnow()
    start_time = start_time or now
    end_time = end_time or (start_time + timedelta(days=7))
    exam = Exam(title=str(title or '')[:100] or '未命名考试',
                description=description or '',
                start_time=start_time,
                end_time=end_time,
                duration=max(1, int(duration or 60)),
                creator_id=user.id, status=ExamStatusEnum.DRAFT,
                course_id=course_id,
                class_name=(str(class_name or '').strip()[:50] or None))
    db.session.add(exam)
    db.session.flush()
    for i, q in enumerate(question_rows):
        db.session.add(ExamQuestion(exam_id=exam.id, question_id=q.id,
                                    order=i + 1, score=float(score or 1.0)))
    db.session.flush()
    invalidate_exam_cache(user.id)
    return exam


__all__ = ['create_exam_draft', 'create_questions', 'knowledge_names',
           'link_knowledge_points']

