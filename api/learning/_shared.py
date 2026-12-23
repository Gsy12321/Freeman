"""自我学习模块 拆分产物（v8.0 Phase A）：跨子域共享层。

整段搬移自 api/learning_routes.py：原文件顶部 import、Blueprint、以及被两个以上子域引用的 helper/常量。
逻辑零改动；下划线名靠 __all__ 显式导出，供子域 `from ._shared import *` 取用。
"""
"""自我学习模块 API

蓝图前缀：/api/learning
功能：错题本、自由刷题、学习计划、学习报告聚合、AI 答疑、
     专业学习路径 + 知识图谱（知识点/边/路径/选课/进度/资源）
"""
import json
import hashlib
import math
import os
import re
import time
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from flask import Blueprint, request, jsonify, Response, stream_with_context, send_from_directory
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from database import db
from database.models import (
    Question, Major, Course, Chapter, User,
    WrongAnswerRecord, PracticeSession, PracticeAnswer,
    StudyPlan, StudyPlanTask, StudyLog,
    Exam, ExamSession, ExamStudent, ExamStatusEnum, Answer, Result,
    KnowledgePoint, KnowledgeEdge,
    LearningPath, LearningPathNode,
    PlanTemplate, PlanTemplateItem, PlanSubject, PlanCategoryEnum,
    UserPathEnrollment, UserNodeProgress,
    KnowledgeMastery, UserKpNote, QuizAttempt, QuizAttemptAnswer,
    ReviewItem, StudyCheckin, PathCertificate, DailyTask,
    UserCertificate, CERT_CATEGORY_LABELS, CERT_VERIFY_LABELS,
    CertificateDisplay, StudyInsight, CERT_KIND_LABELS,
    INSIGHT_SECTION_LABELS, INSIGHT_PERIOD_LABELS,
    PAPER_SECTION_LABELS, INSIGHT_KIND_LABELS,
    AiChatConversation, AiChatMessage, FocusSession, StudyNote, ExplainCard,
    StudyNoteLink,
    StudyFolder, StudyMaterial, MaterialFavorite, MaterialReport, UserFollow,
    AiUsageLog, AiQuota, Notebook, AiAskRecord,
    question_knowledge_point,
)
from utils.security import limiter, RateLimitConfig, verify_token
from utils.uploads import save_upload, UPLOAD_DIR, ALLOWED_EXTENSIONS as _UPLOAD_EXTS
from utils.timeutil import (utcnow, iso_local, parse_dt, local_today, local_date,
                           local_day_start, fmt_local)
from utils.logger import logger
from utils.notify import create_notification
from api import learning_engine as eng
from api.exam_engine import check_objective
from utils.permissions import require_teacher
from utils.course_defaults import resolve_course_credit
from utils.namespace import (SELF_LEARN_MAJOR_NAME, SELF_LEARN_DESC_TOPIC,
                             SELF_LEARN_DESC_FRAMEWORK, TOPIC_CHAPTER_NAME)
from ai_service import (check_ai_quota, charge_ai_quota, log_ai_usage,
                        get_quota_info)


api_learning_bp = Blueprint('api_learning', __name__)

def sync_wrong_from_answers(user_id, source_type, source_id, answers_with_correct):
    """通用错题收录：传入 [(question_id, wrong_answer, correct_answer), ...]"""
    count = 0
    for qid, wrong, correct in answers_with_correct:
        if not db.session.get(Question, qid):
            continue
        existing = WrongAnswerRecord.query.filter_by(user_id=user_id, question_id=qid).first()
        if existing:
            existing.wrong_count = (existing.wrong_count or 1) + 1
            existing.is_mastered = False
            existing.mastered_at = None
            existing.last_wrong_at = utcnow()
            existing.wrong_answer = wrong[:2000] if wrong else None
            # v7.50 来源随最近一次答错处更新：旧逻辑只留首次来源，标签与实际不符
            existing.source_type = source_type
            existing.source_id = source_id
            if correct:
                existing.correct_answer = correct[:2000]
        else:
            db.session.add(WrongAnswerRecord(
                user_id=user_id, question_id=qid,
                source_type=source_type, source_id=source_id,
                wrong_answer=wrong[:2000] if wrong else None,
                correct_answer=correct[:2000] if correct else None,
            ))
        # 错题进入间隔复习队列（次日到期；已有卡则复活）
        eng.ensure_review_item(user_id, qid, source_type='wrong',
                              due_at=utcnow() + timedelta(days=1))
        count += 1
    db.session.commit()
    return count

def _kp_path_map(kp_ids):
    """v7.43 方案 A7一期：{kp_id: [{path_id, title}]} 知识点→学习路径反查，一次 IN join 批量，杜绝逐任务查"""
    ids = sorted({k for k in kp_ids if k})
    if not ids:
        return {}
    rows = db.session.query(LearningPathNode.knowledge_point_id, LearningPathNode.path_id, LearningPath.title) \
        .join(LearningPath, LearningPathNode.path_id == LearningPath.id) \
        .filter(LearningPathNode.knowledge_point_id.in_(ids)).all()
    out = defaultdict(list)
    seen = set()
    for _kp, _pid, _ptitle in rows:
        if (_kp, _pid) in seen:
            continue
        seen.add((_kp, _pid))
        out[_kp].append({'path_id': _pid, 'title': _ptitle})
    return out

# ── 学习报告（聚合查询 StudyLog + Result + Competition） ──────────

def _report_overview_payload(user_id, days):
    """学习概览聚合（按 user_id 参数化，供本人/公开报告两种入口复用）"""
    cutoff = utcnow() - __import__('datetime').timedelta(days=days)

    # 练习/考试/竞赛聚合
    logs = StudyLog.query.filter_by(user_id=user_id).filter(StudyLog.studied_at >= cutoff).all()
    log_total = sum(l.total_questions for l in logs)
    log_correct = sum(l.correct_count for l in logs)

    # 错题统计
    wrong_total = WrongAnswerRecord.query.filter_by(user_id=user_id).count()
    wrong_unmastered = WrongAnswerRecord.query.filter_by(user_id=user_id, is_mastered=False).count()
    wrong_mastered = wrong_total - wrong_unmastered

    # 活跃学习计划
    active_plans = StudyPlan.query.filter_by(user_id=user_id, status='active').count()

    # 最近 7 天每日学习时长聚合（从 StudyLog 逐日求和）
    daily = db.session.query(
        func.date(StudyLog.studied_at).label('day'),
        func.sum(StudyLog.time_spent_sec).label('time_sec'),
        func.sum(StudyLog.total_questions).label('total'),
        func.sum(StudyLog.correct_count).label('correct'),
    ).filter(
        StudyLog.user_id == user_id,
        StudyLog.studied_at >= utcnow() - __import__('datetime').timedelta(days=7),
    ).group_by(func.date(StudyLog.studied_at)).all()

    daily_map = {str(r.day): {'time_sec': int(r.time_sec or 0),
                               'total': int(r.total or 0),
                               'correct': int(r.correct or 0)} for r in daily}

    return {
        'period_days': days,
        'total_questions': log_total,
        'correct_count': log_correct,
        'score_ratio': round(log_correct / log_total, 4) if log_total else 0,
        'total_time_sec': sum(l.time_spent_sec for l in logs),
        'sessions_count': len(logs),
        'wrong_total': wrong_total,
        'wrong_unmastered': wrong_unmastered,
        'wrong_mastered': wrong_mastered,
        'active_plans': active_plans,
        'daily': daily_map,
    }

def _question_min_dict(q):
    return {
        'id': q.id,
        'content': q.content,
        'type': q.type,
        'options': q.options,
        'difficulty': q.difficulty,
        'knowledge': q.knowledge,
    }

# 客观题白名单：仅此四类可自动判对错，其余（主观/编程无 OJ）返回 None 走人工/自评链路
_OBJECTIVE_TYPES = ('single_choice', 'true_false', 'multiple_choice', 'fill_blank')

def _check_answer(q_type, student_answer, correct_answer):
    """客观题判分：返回 True/False；主观题返回 None（无法自动判对/错）。
    v5.26 起统一委托 exam_engine.check_objective，与考试/作业判分口径一致
    （多选提取字母+去重归一，脏格式存量答案不再误判），不另一套实现。"""
    if q_type not in _OBJECTIVE_TYPES:
        return None
    ok, _ratio = check_objective(q_type, student_answer, correct_answer)
    return ok

def _require_login():
    """登录校验（全民学习：自我学习模块不区分教师/学生角色，每个登录用户都可为自己学习）：
    返回 (user, None) 或 (None, error_response)"""
    user = verify_token()
    if not user:
        return None, (jsonify({'message': '请先登录'}), 401)
    return user, None

def _parse_plan_date(value):
    """解析前端 'YYYY-MM-DD' 计划日期；空值返回 None；非法值抛 ValueError"""
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])

def _can_view_path(path, user_id, enrollment=None):
    """路径可见性：已发布全员可见；草稿/归档仅创建者本人或已选课者可见
    （学习路径是给自己学的个人规划，草稿不公开）"""
    if path.status == 'published' or path.creator_id == user_id:
        return True
    return enrollment is not None

def _enroll_creator(path, user_id):
    """创建路径后创建者自动加入（自己的学习路径无需再点「加入学习」）；幂等"""
    existing = UserPathEnrollment.query.filter_by(user_id=user_id, path_id=path.id).first()
    if existing:
        if existing.status == 'abandoned':
            existing.status = 'active'
        return existing
    first_node = path.nodes[0] if path.nodes else None
    enr = UserPathEnrollment(
        user_id=user_id, path_id=path.id,
        total_count=len(path.nodes),
        current_node_id=first_node.id if first_node else None,
    )
    db.session.add(enr)
    return enr

def _apply_node_status(user, enr, node, status, time_spent=0):
    """节点状态流转核心（供手动进度更新与小测通过自动置掌握共用）：
    写 UserNodeProgress、重算选课进度与 current/completed 状态；
    status=mastered 时联动知识点掌握度抬升、计划任务自动核销与打卡。不 commit。
    """
    now = utcnow()
    prog = UserNodeProgress.query.filter_by(user_id=user.id, node_id=node.id).first()
    if not prog:
        prog = UserNodeProgress(user_id=user.id, path_id=enr.path_id, node_id=node.id)
        db.session.add(prog)
    prog.status = status
    if status == 'in_progress':
        prog.started_at = prog.started_at or now
    elif status == 'mastered':
        prog.started_at = prog.started_at or now
        prog.mastered_at = now
    else:  # not_started 重置 / skipped 跳过
        prog.mastered_at = None
    if time_spent > 0:
        prog.time_spent_sec = (prog.time_spent_sec or 0) + time_spent
    prog.attempts_count = (prog.attempts_count or 0) + 1
    db.session.flush()

    # 以 DB 实况重算选课进度（避免增量维护的并发误差）
    mastered_ids = {p.node_id for p in UserNodeProgress.query.filter_by(
        user_id=user.id, path_id=enr.path_id, status='mastered').all()}
    enr.completed_count = len(mastered_ids)
    all_nodes = LearningPathNode.query.filter_by(path_id=enr.path_id) \
        .order_by(LearningPathNode.order_num).all()
    next_node = next((n for n in all_nodes if n.id not in mastered_ids), None)
    enr.current_node_id = next_node.id if next_node else None
    just_completed = False
    if not next_node and all_nodes:
        if enr.status != 'completed':
            enr.status = 'completed'
            enr.completed_at = now
            just_completed = True
    elif enr.status == 'completed':
        enr.status = 'active'
        enr.completed_at = None

    # 掌握联动：节点掌握的知识点抬到已掌握线，并尝试自动核销计划任务
    if status == 'mastered' and node.knowledge_point_id:
        eng.bump_mastery_floor(user.id, node.knowledge_point_id, eng.MASTERED_LEVEL)
        eng.auto_complete_tasks(user.id, kp_ids=[node.knowledge_point_id])
        eng.touch_checkin(user.id, minutes=max(1, round((time_spent or 0) / 60)))
    if just_completed:
        # 路径首次全部掌握：发放「首程抵达」徽章（幂等，静默降级）
        eng.grant_learning_badges(user.id)
    return just_completed

def _insight_moment_excerpt(text, limit=500):
    """从 Markdown 正文里取一段可作短动态的纯文本摘要（去标记、去引用行）。"""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('>'):
            continue
        lines.append(re.sub(r'^#{1,6}\s*', '', line))
    return ' '.join(lines)[:limit]

def _publish_community_moment(user, kind_name, title, body_text, anonymous):
    """把一份学习资产发成社区动态（长文形态），返回新建的 CommunityMoment。"""
    from database.models import CommunityMoment
    anon_index = None
    if anonymous:
        max_idx = db.session.query(func.max(CommunityMoment.anon_index)).filter(
            CommunityMoment.author_id == user.id,
            CommunityMoment.is_anonymous == True,  # noqa: E712
        ).scalar()
        anon_index = (max_idx or 0) + 1
    moment = CommunityMoment(
        author_id=user.id,
        content=_insight_moment_excerpt(f'[{kind_name}] {title}\n{body_text}'),
        long_body=body_text[:20000],
        is_long=True,
        visibility='public',
        is_anonymous=bool(anonymous),
        anon_index=anon_index,
    )
    db.session.add(moment)
    db.session.flush()
    return moment

_MD_LINK_RE = re.compile(r'!?\[([^\]]*)\]\(([^)\s]*)\)')

def _md_excerpt(text, limit=100):
    """把 Markdown 正文压成卡片摘要：去图片/链接语法（保留链接文字）、代码块、
    标题/列表/引用符号与强调星号，公式折叠为「[公式]」，并压缩空白。

    旧实现 `re.sub('[#*`>-]', '')` 会把正文里的连字符一并删掉，却管不住
    `![图](/uploads/x.png)` 与 `$$\\lim\\dots$$` 这种源码噪声直接露到卡片上，故收敛为专用函数。
    """
    s = text or ''
    s = re.sub(r'```[\s\S]*?```', ' ', s)                    # 代码块整体去掉
    # 公式（先于行内码处理，统一折叠为一个标记，不致摘要被 LaTeX 源码占满）
    s = re.sub(r'\$\$[\s\S]+?\$\$', '[公式]', s)
    s = re.sub(r'\\\([\s\S]+?\\\)', '[公式]', s)
    s = re.sub(r'\\\[([\s\S]+?)\\\]', '[公式]', s)
    # 行内 $...$：沿用 RichContent 的严格口径（首尾不得为空白），避免「$10 与 $20」这类金额被误折叠
    s = re.sub(r'\$([^\s$](?:[^$]*?[^\s$])?)\$', '[公式]', s)
    s = _MD_LINK_RE.sub(lambda m: m.group(1) or ' ', s)      # [文字](链) / ![](链) → 文字
    s = re.sub(r'`([^`]*)`', r'\1', s)                       # 行内码
    s = re.sub(r'^\s{0,3}#{1,6}\s*', '', s, flags=re.M)      # 标题
    s = re.sub(r'^\s{0,3}(?:[-*+]|\d+[.、])\s+', '', s, flags=re.M)  # 列表符号
    s = re.sub(r'^\s{0,3}>\s?', '', s, flags=re.M)           # 引用
    s = re.sub(r'\*\*|\*|~~|==', '', s)                      # 强调/删除线（不动下划线，避免碎标识符）
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:limit]

# ── v7.28 Obsidian 式双链：图谱与反向链接（只读聚合，零表结构变更） ──
# 口径与前端 frontend/src/utils/wiki.js 的 WIKI_RE 一致，改一处要同步另一处。
# 为什么不建边表：本阶段边是从正文现算的派生数据，落库就要面对「历史笔记回填 +
# PG/SQLite 镜像同步新表 + 改名后边陈旧」三重风险；先按只读聚合上线，边表留到后续
# 单独评估。上限 1000 篇，超出按最近更新截断，避免大账号一次拉全表拖垮请求。
_WIKI_RE = re.compile(r'\[\[([^\]\|#]{1,200})(?:#[^\]\|]*)?(?:\|([^\]]{1,200}))?\]\]')

def _extract_wiki_targets(text):
    """抽取正文里的 [[目标]] 标题，去重保序；别名不参与解析，目标始终是 [[#]] 前那段"""
    out, seen = [], set()
    for m in _WIKI_RE.finditer(str(text or '')):
        t = (m.group(1) or '').strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out

# ── 学习附件上传（v4.6 统一白名单：文档/表格/压缩包/图片/视频/代码）────

_UPLOAD_DIR = UPLOAD_DIR  # 与竞赛/悬/作业共用 utils/uploads 公共落盘目录

# ── v7.18 资料附件：用户自行添加文档/链接/视频/图片/思维导图 ──
# 一条资料最多 20 个附件（笔记那边是 9，资料常是「一节课全套素材」故放宽）
_MATERIAL_ATT_MAX = 20

# 后缀 → 展示类型（前端据此选渲染器：图/视频/PDF 内联， Office 文档只给下载）
_ATT_TYPE_BY_EXT = {
    '.doc': 'doc', '.docx': 'doc', '.txt': 'text', '.md': 'text', '.markdown': 'text',
    '.pdf': 'pdf',
    '.xls': 'sheet', '.xlsx': 'sheet', '.csv': 'sheet',
    '.ppt': 'slide', '.pptx': 'slide',
    '.png': 'image', '.jpg': 'image', '.jpeg': 'image', '.gif': 'image', '.webp': 'image',
    '.mp4': 'video', '.webm': 'video',
    '.zip': 'archive', '.rar': 'archive', '.7z': 'archive',
    '.py': 'code', '.java': 'code', '.c': 'code', '.cpp': 'code',
    '.js': 'code', '.ts': 'code', '.css': 'code', '.sql': 'code', '.html': 'code',
}

# 链接类附件允许声明的展示形态（外链不下载，按类型内嵌/新开窗口）
_ATT_LINK_TYPES = ('link', 'video', 'image', 'mindmap')

def _att_type(ext, declared=None):
    """附件展示类型：优先用户指定（link/mindmap 等无后缀形态），否则按后缀查表。"""
    if declared in ('link', 'mindmap'):
        return declared
    return _ATT_TYPE_BY_EXT.get((ext or '').lower(), 'doc')

def _normalize_attachments(raw):
    """校验并规范化附件列表（写库前唯一入口，不接受裸传结构直接落库）。

    两类条目：
    - 文件类：{stored_name|filename,size,ext} —— stored_name 必须是单个路径段（挡目录穿越），
      后缀必须在上传白名单内（与 utils/uploads.py 同一口径，防绕过前端直传）；
    - 链接类：{url} —— 只收 http(s)，javascript:/data: 一律拒。
    非法条目直接丢弃（不整批报错）：用户粘了一堆链接不该因为其中一条格式不对就全存不下。
    """
    if not isinstance(raw, list):
        return []
    out = []
    for it in raw[:_MATERIAL_ATT_MAX]:
        if not isinstance(it, dict):
            continue
        url = str(it.get('url') or '').strip()[:1000]
        stored = os.path.basename(str(it.get('stored_name') or '').strip())
        name = str(it.get('name') or it.get('filename') or '').strip()[:200]
        if url and not stored:
            if not url.lower().startswith(('http://', 'https://')):
                continue
            declared = str(it.get('type') or 'link')
            if declared not in _ATT_LINK_TYPES:
                declared = 'link'
            out.append({'name': name or url[:80], 'type': declared, 'ext': '',
                        'url': url, 'size': 0,
                        'uploaded_at': str(it.get('uploaded_at') or '')[:32] or utcnow().isoformat()})
            continue
        if not stored:
            continue
        ext = os.path.splitext(stored)[1].lower()
        if ext not in _UPLOAD_EXTS:
            continue                      # 白名单外后缀：不落库，免得留下一条点不开的附件
        try:
            size = int(it.get('size') or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({'name': name or stored, 'type': _att_type(ext, str(it.get('type') or '')),
                    'ext': ext, 'stored_name': stored, 'size': size,
                    'uploaded_at': str(it.get('uploaded_at') or '')[:32] or utcnow().isoformat()})
    return out

def _attachments_out_items(atts, base):
    """附件输出（通用）：补上前端直接可用的 url 与受控下载/预览地址。

    图片/视频/PDF 走 /uploads/（UUID 名不可枚举，与笔记插图、题面图同一口径）；
    Office 文档与压缩包只给 API 下载地址（浏览器开不了 docx，内联只会是个碎图）。
    .html 附件不给内联预览：上传白名单里 html 属「代码」类，同源内联别人写的 html
    等于把存储型 XSS 请进来，故只下载（思维导图请用 mermaid/markdown 源文件或图片）。
    base 为「下载路由前缀」，最终拼成 {base}/{idx}/download[?inline=1]。"""
    out = []
    for i, a in enumerate(atts or []):
        if not isinstance(a, dict):
            continue
        d = dict(a)
        stored = d.get('stored_name')
        if stored:
            d['url'] = f'/uploads/{stored}'
            d['download_url'] = f'{base}/{i}/download'
            d['inline_url'] = (f'{base}/{i}/download?inline=1'
                               if d.get('type') in ('image', 'video', 'pdf', 'text') else None)
        else:
            d['url'] = d.get('url') or ''
            d['download_url'] = d['url']
            d['inline_url'] = d['url'] if d.get('type') in ('image', 'video') else None
        out.append(d)
    return out

def _attachments_out(m):
    """资料附件输出（资料库专用下载路由）"""
    return _attachments_out_items(m.attachment_json,
                                 f'/api/learning/materials/{m.id}/attachments')

def _material_to_dict(m, with_content=False, current_user_id=None,
                      primary=False, group_id=None):
    from ai_service import material_kind_name
    d = {'id': m.id, 'title': m.title, 'kind': m.kind,
         'kind_name': material_kind_name(m.kind), 'subject': m.subject,
         'difficulty': m.difficulty, 'folder_id': m.folder_id, 'source': m.source,
         'is_public': bool(m.is_public), 'views': m.views,
         # v7.66 主文件：is_primary 是手动标记；primary 是本次列表里算出的组内首要位
         # 置（手动优先、其次讲义形态）；group_id 为该组主文件 id，供前端把同主题
         # 文档联动成组展示（默认与 primary 同步下发，向后兼容旧调用方仅多出字段）。
         'is_primary': bool(m.is_primary), 'primary': bool(primary), 'group_id': group_id,
         'status': m.status, 'knowledge_point_id': m.knowledge_point_id,
         'knowledge_point_name': m.knowledge_point.name if m.knowledge_point else None,
         'plan_id': m.plan_id, 'task_id': m.task_id,
         'author': m.user.username if m.user else None, 'owner_id': m.user_id,
         'fav_count': len(m.favorites),
         'attachments': _attachments_out(m),
         'excerpt': _md_excerpt(m.content, 80),
         'created_at': iso_local(m.created_at), 'updated_at': iso_local(m.updated_at)}
    if current_user_id is not None:
        d['is_favorited'] = any(f.user_id == current_user_id for f in m.favorites)
    if with_content:
        d['content'] = m.content
        # v7.58 内嵌阅读/编辑面板要显示 专业→课程→章节 面包屑并预选知识点下拉，
        # 链路只在详情（with_content）补：列表 200 行逐行懒加载三连查不值得
        kp = m.knowledge_point
        if kp is not None:
            ch = kp.chapter
            co = ch.course if ch else None
            mj = co.major if co else None
            d.update({'chapter_id': ch.id if ch else None,
                      'chapter_name': ch.name if ch else None,
                      'course_id': co.id if co else None,
                      'course_name': co.name if co else None,
                      'major_id': mj.id if mj else None,
                      'major_name': mj.name if mj else None,
                      'kp_status': kp.status})
    return d

__all__ = [
    'AiAskRecord',
    'AiChatConversation',
    'AiChatMessage',
    'AiQuota',
    'AiUsageLog',
    'Answer',
    'Blueprint',
    'CERT_CATEGORY_LABELS',
    'CERT_KIND_LABELS',
    'CERT_VERIFY_LABELS',
    'CertificateDisplay',
    'Chapter',
    'Course',
    'DailyTask',
    'Exam',
    'ExamSession',
    'ExamStatusEnum',
    'ExamStudent',
    'ExplainCard',
    'FocusSession',
    'INSIGHT_KIND_LABELS',
    'INSIGHT_PERIOD_LABELS',
    'INSIGHT_SECTION_LABELS',
    'IntegrityError',
    'KnowledgeEdge',
    'KnowledgeMastery',
    'KnowledgePoint',
    'LearningPath',
    'LearningPathNode',
    'Major',
    'MaterialFavorite',
    'MaterialReport',
    'Notebook',
    'PAPER_SECTION_LABELS',
    'PathCertificate',
    'PlanCategoryEnum',
    'PlanSubject',
    'PlanTemplate',
    'PlanTemplateItem',
    'PracticeAnswer',
    'PracticeSession',
    'Question',
    'QuizAttempt',
    'QuizAttemptAnswer',
    'RateLimitConfig',
    'Response',
    'Result',
    'ReviewItem',
    'SELF_LEARN_DESC_FRAMEWORK',
    'SELF_LEARN_DESC_TOPIC',
    'SELF_LEARN_MAJOR_NAME',
    'StudyCheckin',
    'StudyFolder',
    'StudyInsight',
    'StudyLog',
    'StudyMaterial',
    'StudyNote',
    'StudyNoteLink',
    'StudyPlan',
    'StudyPlanTask',
    'TOPIC_CHAPTER_NAME',
    'UPLOAD_DIR',
    'User',
    'UserCertificate',
    'UserFollow',
    'UserKpNote',
    'UserNodeProgress',
    'UserPathEnrollment',
    'WrongAnswerRecord',
    '_ATT_LINK_TYPES',
    '_ATT_TYPE_BY_EXT',
    '_MATERIAL_ATT_MAX',
    '_MD_LINK_RE',
    '_OBJECTIVE_TYPES',
    '_UPLOAD_DIR',
    '_UPLOAD_EXTS',
    '_WIKI_RE',
    '_apply_node_status',
    '_att_type',
    '_attachments_out',
    '_attachments_out_items',
    '_can_view_path',
    '_check_answer',
    '_enroll_creator',
    '_extract_wiki_targets',
    '_insight_moment_excerpt',
    '_kp_path_map',
    '_material_to_dict',
    '_md_excerpt',
    '_normalize_attachments',
    '_parse_plan_date',
    '_publish_community_moment',
    '_question_min_dict',
    '_report_overview_payload',
    '_require_login',
    'api_learning_bp',
    'charge_ai_quota',
    'check_ai_quota',
    'check_objective',
    'create_notification',
    'date',
    'datetime',
    'db',
    'defaultdict',
    'eng',
    'fmt_local',
    'func',
    'get_quota_info',
    'hashlib',
    'iso_local',
    'json',
    'jsonify',
    'limiter',
    'local_date',
    'local_day_start',
    'local_today',
    'log_ai_usage',
    'logger',
    'math',
    'or_',
    'os',
    'parse_dt',
    'question_knowledge_point',
    'quote',
    're',
    'request',
    'require_teacher',
    'resolve_course_credit',
    'save_upload',
    'send_from_directory',
    'stream_with_context',
    'sync_wrong_from_answers',
    'time',
    'timedelta',
    'timezone',
    'utcnow',
    'uuid',
    'verify_token',
]
