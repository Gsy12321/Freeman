"""作业中心 拆分产物（v8.0 Phase A）：跨子域共享层。

整段搬移自 homework/routes.py：原文件顶部 import、Blueprint、以及被两个以上子域引用的 helper/常量。
逻辑零改动；下划线名靠 __all__ 显式导出，供子域 `from ._shared import *` 取用。
"""
# -*- coding: utf-8 -*-
"""作业练习 API（v5.0）。

角色分流：教师=创建者资源校验（require_teacher + teacher_id 比对，与考试口径一致）；
学生=须在该作业发布名单。序列化红线：学生视角不下发题面答案/解析/OJ 用例，
未批改不总分（HomeworkSubmission.to_dict 内建）。
挂载：app.py 统一 url_prefix='/api'，本蓝图路径以 /homeworks 起。
"""
import os
import csv
import io
import random
import shutil
import uuid
from flask import Blueprint, Response, jsonify, request, send_from_directory
from database import db
from database.models import Question, User   # 课程存在性/归属校验收敛到 utils.catalog_scope
from utils.logger import logger
from utils.permissions import require_teacher, require_login
from utils.catalog_scope import normalize_scope
from utils.security import limiter
from utils.timeutil import utcnow, iso_local, parse_dt
from utils.notify import create_notification
from utils.uploads import UPLOAD_DIR as _UPLOAD_DIR, save_upload as _save_upload
from homework.models import (
    Homework, HomeworkQuestion, HomeworkStudent, HomeworkSubmission, HomeworkAnswer,
    HomeworkAiReview, HomeworkComment, HomeworkPeerReview,
    HomeworkGroup, HomeworkGroupMember,
    HomeworkTemplate, HomeworkSeries, HomeworkSeriesStatusEnum,
    HomeworkStatusEnum, HomeworkTypeEnum, SubmissionStatusEnum,
    PeerReviewStatusEnum, PeerReviewAuditEnum, HomeworkRubric,
    HomeworkProctorEvent, ProctorEventTypeEnum,
    ShowcaseStatusEnum,
    HomeworkAnnotation, AnnotationTypeEnum,
)
from homework.services import (
    finalize_submission, recompute_total, notify_homework_students, ai_suggest_grading,
    apply_late_penalty, blind_active, blind_label, ensure_submission_paper,
    build_class_review, build_submission_review, upsert_ai_review,
    build_class_analytics,
    distribute_peer_reviews, peer_review_summary, peer_review_received,
    compute_peer_final_score, _clean_dimension_scores, peer_review_dimensions,
    audit_peer_review, complete_peer_review_daily_task,
    homework_plagiarism_check, get_student_group, get_group_submission,
    sync_roster_from_groups,
    generate_homework_from_template, complete_homework_daily_task,
    preview_template_questions,
)


homework_bp = Blueprint('homework', __name__)

# ═══════════════════════ 通用助手 ═══════════════════════

def _get_own_homework(user, hw_id):
    hw = db.session.get(Homework, hw_id)
    if not hw:
        return None, (jsonify({'message': '作业不存在'}), 404)
    if hw.teacher_id != user.id:
        return None, (jsonify({'message': '无权操作他人作业'}), 403)
    return hw, None

def _in_roster(hw, user_id):
    """是否在发布名单：小组作业自动把小组成员同步进名单，故统一查 HomeworkStudent。"""
    return HomeworkStudent.query.filter_by(homework_id=hw.id, student_id=user_id).first()

def _my_submission(hw, user_id):
    """取本人（或本人小组）的提交。小组作业每组一份，组员共享。"""
    if hw.is_group:
        group = get_student_group(hw, user_id)
        if group:
            return get_group_submission(hw, group.id)
        return None
    return HomeworkSubmission.query.filter_by(homework_id=hw.id, student_id=user_id).first()

def _question_payload(hq, for_teacher):
    """题集式单题序列化：学生剥离 answer/analysis/test_cases（防答案泄露）。"""
    q = hq.question
    d = {'question_id': q.id, 'content': q.content, 'type': q.type,
         'options': q.options, 'score': hq.score, 'order': hq.order,
         'material': q.material}
    if for_teacher:
        d.update({'answer': q.answer, 'analysis': q.analysis,
                  'test_cases': q.test_cases, 'difficulty': q.difficulty})
    return d

# ═══════════════════════ v5.3 AI 讲评：班级共性分析 ═══════════════════════

def _get_class_review(hw):
    return HomeworkAiReview.query.filter_by(homework_id=hw.id, scope_key='class').first()

__all__ = [
    'AnnotationTypeEnum',
    'Blueprint',
    'Homework',
    'HomeworkAiReview',
    'HomeworkAnnotation',
    'HomeworkAnswer',
    'HomeworkComment',
    'HomeworkGroup',
    'HomeworkGroupMember',
    'HomeworkPeerReview',
    'HomeworkProctorEvent',
    'HomeworkQuestion',
    'HomeworkRubric',
    'HomeworkSeries',
    'HomeworkSeriesStatusEnum',
    'HomeworkStatusEnum',
    'HomeworkStudent',
    'HomeworkSubmission',
    'HomeworkTemplate',
    'HomeworkTypeEnum',
    'PeerReviewAuditEnum',
    'PeerReviewStatusEnum',
    'ProctorEventTypeEnum',
    'Question',
    'Response',
    'ShowcaseStatusEnum',
    'SubmissionStatusEnum',
    'User',
    '_UPLOAD_DIR',
    '_clean_dimension_scores',
    '_get_class_review',
    '_get_own_homework',
    '_in_roster',
    '_my_submission',
    '_question_payload',
    '_save_upload',
    'ai_suggest_grading',
    'apply_late_penalty',
    'audit_peer_review',
    'blind_active',
    'blind_label',
    'build_class_analytics',
    'build_class_review',
    'build_submission_review',
    'complete_homework_daily_task',
    'complete_peer_review_daily_task',
    'compute_peer_final_score',
    'create_notification',
    'csv',
    'db',
    'distribute_peer_reviews',
    'ensure_submission_paper',
    'finalize_submission',
    'generate_homework_from_template',
    'get_group_submission',
    'get_student_group',
    'homework_bp',
    'homework_plagiarism_check',
    'io',
    'iso_local',
    'jsonify',
    'limiter',
    'logger',
    'normalize_scope',
    'notify_homework_students',
    'os',
    'parse_dt',
    'peer_review_dimensions',
    'peer_review_received',
    'peer_review_summary',
    'preview_template_questions',
    'random',
    'recompute_total',
    'request',
    'require_login',
    'require_teacher',
    'send_from_directory',
    'shutil',
    'sync_roster_from_groups',
    'upsert_ai_review',
    'utcnow',
    'uuid',
]
