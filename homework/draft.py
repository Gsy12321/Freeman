# -*- coding: utf-8 -*-
"""作业练习域的草稿落库口（v8.9）：给 Agent 产物同步用。

与 `api/exam_draft.py` 同一分工：agent 侧只传结构化题目与标题，作业表结构、
状态默认值留在本域。只 flush 不 commit，由调用方把「建题 + 建作业 + 关联」
放进同一事务。

为什么是题集式（question_set）而不是开放式：Agent 生成的「作业练习」本身就是
一组可判分的题目，落到开放式作业里学生只能交一段文本，教师还得人工重判。
"""
from database import db
from homework.models import Homework, HomeworkQuestion, HomeworkStatusEnum, HomeworkTypeEnum


def create_homework_draft(user, title, question_rows, description='', course_id=None,
                          deadline=None, score=1.0, class_name=None):
    """建一份**草稿态**题集作业并关联题目，返回 Homework（不 commit）。

    `class_name`（v8.11）与考试侧同口径：本仓无班级表，存自由文本标签，
    空串一律存 NULL。
    """
    hw = Homework(title=str(title or '')[:200] or '未命名作业',
                  description=description or '',
                  hw_type=HomeworkTypeEnum.QUESTION_SET,
                  teacher_id=user.id, course_id=course_id, deadline=deadline,
                  class_name=(str(class_name or '').strip()[:50] or None),
                  status=HomeworkStatusEnum.DRAFT)
    db.session.add(hw)
    db.session.flush()
    for i, q in enumerate(question_rows):
        db.session.add(HomeworkQuestion(homework_id=hw.id, question_id=q.id,
                                        score=float(score or 1.0), order=i))
    db.session.flush()
    return hw


__all__ = ['create_homework_draft']
