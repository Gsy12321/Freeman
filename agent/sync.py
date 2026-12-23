# -*- coding: utf-8 -*-
"""agent 域产物同步（v8.9）：把「习题/作业练习」类产物同步进考试与作业模块。

需求原话是「生成的习题或作业练习，右键就能同步进在线考试模块与作业练习模块」，
且**先落草稿再跳编辑**（不直接发布）——所以这里只建 DRAFT 状态的卷子/作业，
学生看不到，教师改完考期、分值、班级后才由原模块的发布接口放出去。

三条硬口径：
1. **只有教师能同步**：题库/考试/作业三张表都属于教务，学生同步进去等于凭空
   往公共题库投题（`Question.creator_id` 会变成学生）。学生侧入口在前端也隐藏，
   但后端必须自己判，不靠前端。
2. **题目必须落到题库**：考试/作业与题目的关系是 `ExamQuestion`/`HomeworkQuestion`
   关联表，不存在「只属于这份卷子」的题。落库要 major_id（题库必填），优先用
   前端选的，其次从 course 反推，都没有就 400 要求先选专业。
3. **跨域只走公开口**：建题/建卷走 `api.exam_draft`，建作业走 `homework.draft`；
   agent 域不 import Exam/Question/Homework 模型（门 13 钉住）。
"""
from database import db

# 同步目标：在线考试 / 作业练习
SYNC_TARGET_EXAM = 'exam'
SYNC_TARGET_HOMEWORK = 'homework'
SYNC_TARGETS = (SYNC_TARGET_EXAM, SYNC_TARGET_HOMEWORK)
SYNC_TARGET_NAMES = {SYNC_TARGET_EXAM: '在线考试', SYNC_TARGET_HOMEWORK: '作业练习'}
# 与 Homework.title 的 200 对齐；Exam.title 是 100，建卷时再各自截断
SYNC_TITLE_LIMIT = 200


def _resolve_major(major_id, course_id):
    """定位题目所属专业：显式 major_id 优先，其次由 course 反推，非法一律 None。"""
    from database.models import Course, Major
    mid = None
    try:
        if major_id not in (None, ''):
            mid = int(major_id)
        elif course_id not in (None, ''):
            course = db.session.get(Course, int(course_id))
            mid = course.major_id if course is not None else None
    except (TypeError, ValueError):
        return None
    if mid is None or db.session.get(Major, mid) is None:
        return None
    return mid


def _resolve_course(course_id):
    from database.models import Course
    try:
        if course_id in (None, ''):
            return None
        return int(course_id) if db.session.get(Course, int(course_id)) else None
    except (TypeError, ValueError):
        return None


def sync_artifact(user, artifact, target, title=None, major_id=None, course_id=None,
                  duration=60, score=1.0, class_name=None):
    """把产物解析成题目并落成考试/作业草稿，返回 (payload, error)。

    事务边界在整个函数：建题、建卷、关联任一步失败都整体回滚——否则题库里会
    留下一批没有归属卷子的孤儿题目，教师既看不到也用不上。

    `class_name`（v8.11）：本仓没有班级表，这里是**自由文本标签**，原样透传给
    考试/作业草稿；空值行为与 v8.9 完全一致（不带班级）。
    """
    from agent.quiz import parse_questions

    if not user.is_teacher():
        return None, '仅教师可同步到在线考试/作业练习'
    if target not in SYNC_TARGETS:
        return None, '同步目标只能是 exam 或 homework'
    items = parse_questions(artifact.content)
    if not items:
        return None, ('这份产物里没有识别到题目。练习题需按「第N题【单选题】难度：简单 / '
                      '题干： / A. 选项 / 答案：A / 解析：」的固定格式生成')
    mid = _resolve_major(major_id, course_id)
    if mid is None:
        return None, '请先选择题目所属专业（题库建题必填，可由课程反推）'
    cid = _resolve_course(course_id)
    cls = (str(class_name or '').strip()[:50] or None)
    name = (str(title or '').strip() or artifact.title or '')[:SYNC_TITLE_LIMIT]
    description = '由 Agent 产物「%s」同步生成，请核对考期/题分后再发布。' % artifact.title

    from api.exam_draft import create_exam_draft, create_questions
    from homework import create_homework_draft
    try:
        rows = create_questions(user, items, mid, cid)
        if target == SYNC_TARGET_EXAM:
            obj = create_exam_draft(user, name, rows, description=description,
                                    duration=duration, course_id=cid, score=score,
                                    class_name=cls)
            edit_path = '/exams/%d/edit' % obj.id
            obj_id = obj.id
        else:
            obj = create_homework_draft(user, name, rows, description=description,
                                        course_id=cid, score=score, class_name=cls)
            edit_path = '/homeworks/manage?homework=%d' % obj.id
            obj_id = obj.id
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return {'target': target, 'target_name': SYNC_TARGET_NAMES[target],
            'id': obj_id, 'question_count': len(rows),
            'major_id': mid, 'course_id': cid, 'class_name': cls,
            'edit_path': edit_path,
            'message': '已生成%s草稿（%d 道题），请到编辑页核对后发布'
                       % (SYNC_TARGET_NAMES[target], len(rows))}, None



__all__ = ['SYNC_TARGETS', 'SYNC_TARGET_EXAM', 'SYNC_TARGET_HOMEWORK',
           'SYNC_TARGET_NAMES', 'sync_artifact']
