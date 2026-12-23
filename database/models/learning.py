"""database/models/learning.py — 自主学习：错题、刷题会话、学习日志、知识点与图谱、掌握度、专注计时

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：WrongAnswerRecord、PracticeSession、PracticeAnswer、StudyLog、question_knowledge_point、KnowledgePoint、KnowledgeEdge、KnowledgeMastery、UserKpNote、QuizAttempt、QuizAttemptAnswer、ReviewItem、FocusSession

学习资料只认 database/models/material.py 的 StudyMaterial；旧 LearningResource（表
learning_resource）已于 v8.18 下线（迁移 0072），本文件不再定义该模型。
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ learning ═══════════════



# ── 自我学习模块 ──────────────────────────────────────────────────────
class WrongAnswerRecord(db.Model):
    """错题本：记录用户答错的题目，支持自动收录（考试/竞赛/练习后）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    # 来源：exam 考试 / competition 竞赛 / practice 自由刷题
    source_type = db.Column(db.String(20), nullable=False)
    source_id = db.Column(db.Integer)
    wrong_answer = db.Column(db.Text)
    correct_answer = db.Column(db.Text)
    # 掌握标记：用户重做改对或手动标记后变 True
    is_mastered = db.Column(db.Boolean, nullable=False, default=False)
    wrong_count = db.Column(db.Integer, nullable=False, default=1)  # 累计答错次数
    last_wrong_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    mastered_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    # v4.4 逐题 AI 归因分析：错因诊断文本（重新生成会覆盖）
    ai_analysis = db.Column(db.Text)
    ai_analyzed_at = db.Column(UTCDateTime)

    __table_args__ = (
        # 同一用户同一题目保持单条，新增时累加 wrong_count
        db.UniqueConstraint('user_id', 'question_id', name='_wrong_question_uc'),
    )

    user = db.relationship('User', backref=db.backref('wrong_records', cascade='all, delete-orphan'), lazy=True)
    question = db.relationship('Question')


class PracticeSession(db.Model):
    """自由刷题会话（不计分/不计时，纯练习）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100))           # 练习名称（可选）
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    status = db.Column(db.String(20), nullable=False, default='in_progress')  # in_progress / completed
    questions_count = db.Column(db.Integer, default=0)
    correct_count = db.Column(db.Integer, default=0)
    total_time_sec = db.Column(db.Integer, default=0)
    start_time = db.Column(UTCDateTime, nullable=False, default=utcnow)
    end_time = db.Column(UTCDateTime)

    user = db.relationship('User', backref=db.backref('practice_sessions', cascade='all, delete-orphan'), lazy=True)
    answers = db.relationship('PracticeAnswer', backref='session', lazy=True,
                              cascade='all, delete-orphan')


class PracticeAnswer(db.Model):
    """练习会话内单题作答记录"""
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('practice_session.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    time_spent_sec = db.Column(db.Integer, default=0)
    answered_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    question = db.relationship('Question')


class StudyLog(db.Model):
    """学习日志：每次考试/竞赛/练习结束后聚合写入，供学习报告查询"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    log_type = db.Column(db.String(20), nullable=False)  # exam / competition / practice
    reference_id = db.Column(db.Integer)                  # exam_id / comp_id / session_id
    total_questions = db.Column(db.Integer, default=0)
    correct_count = db.Column(db.Integer, default=0)
    score_ratio = db.Column(db.Float)                     # 正确率 0-1
    time_spent_sec = db.Column(db.Integer, default=0)
    studied_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    user = db.relationship('User', backref=db.backref('study_logs', cascade='all, delete-orphan'), lazy=True)


# ── 专业学习路径 + 知识图谱 ──────────────────────────────────────────

# 题目-知识点 多对多关联表（新功能主数据源；Question.knowledge 旧字符串字段保留只读兜底）
question_knowledge_point = db.Table(
    'question_knowledge_point',
    db.Column('question_id', db.Integer, db.ForeignKey('question.id'), primary_key=True),
    db.Column('knowledge_point_id', db.Integer, db.ForeignKey('knowledge_point.id'), primary_key=True),
)


class KnowledgePoint(db.Model):
    """知识点：结构化实体，挂到章节下，替代逗号分隔字符串作为知识点主数据源"""
    id = db.Column(db.Integer, primary_key=True)
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.Text)
    order_num = db.Column(db.Integer, default=0)          # 章内顺序
    difficulty = db.Column(db.String(20), nullable=False, default='easy')  # easy/medium/hard
    status = db.Column(db.String(20), nullable=False, default='active')    # active/deprecated（软删）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('chapter_id', 'name', name='_chapter_kp_uc'),
        db.Index('ix_kp_chapter', 'chapter_id'),
        db.Index('ix_kp_name', 'name'),
    )

    chapter = db.relationship('Chapter', backref='knowledge_points')
    questions = db.relationship('Question', secondary=question_knowledge_point,
                                backref='knowledge_points', lazy=True)


class KnowledgeEdge(db.Model):
    """知识点关系边：prerequisite 前置依赖 / related 关联 / derived 衍生"""
    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)  # 前置/源
    target_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)  # 后继/目标
    relation_type = db.Column(db.String(20), nullable=False, default='prerequisite')
    weight = db.Column(db.Float, default=1.0)             # 关联强度，预留推荐用
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('source_id', 'target_id', 'relation_type', name='_edge_uc'),
        db.Index('ix_edge_source', 'source_id'),
        db.Index('ix_edge_target', 'target_id'),
    )

    source = db.relationship('KnowledgePoint', foreign_keys=[source_id])
    target = db.relationship('KnowledgePoint', foreign_keys=[target_id])


# ── 学习闭环：掌握度/笔记/小测/复习/打卡/证书 ────────────────────────

class KnowledgeMastery(db.Model):
    """知识点掌握度：答题数据驱动的 KP 级别掌握模型（存原始值，展示时按遗忘曲线衰减）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)
    level = db.Column(db.Float, nullable=False, default=0.0)   # 原始掌握度 0-100
    last_verified_at = db.Column(UTCDateTime, nullable=False, default=utcnow)  # 衰减锚点（最近一次验证时间）
    total_attempts = db.Column(db.Integer, nullable=False, default=0)
    total_correct = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'knowledge_point_id', name='_user_kp_mastery_uc'),
        db.Index('ix_mastery_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('kp_masteries', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint', backref='masteries')


class UserKpNote(db.Model):
    """个人知识笔记：每个知识点一篇总结笔记（upsert 语义，学完后沉淀为个人知识资产）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'knowledge_point_id', name='_user_kp_note_uc'),
        db.Index('ix_note_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('kp_notes', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint', backref='notes')


class QuizAttempt(db.Model):
    """轻量小测尝试：节点小测/路径终测共用（客观题即时判分，不走正式考试体系）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    scope_type = db.Column(db.String(20), nullable=False)   # node / path_final
    node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'))
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'))
    question_ids = db.Column(JSONType)                       # 组卷快照 [question_id, ...]
    questions_count = db.Column(db.Integer, nullable=False, default=0)
    correct_count = db.Column(db.Integer, nullable=False, default=0)
    score_ratio = db.Column(db.Float)                        # 0-1，完成后写入
    status = db.Column(db.String(20), nullable=False, default='in_progress')  # in_progress/completed
    started_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    completed_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.Index('ix_quiz_user_scope', 'user_id', 'scope_type'),
    )

    user = db.relationship('User', backref=db.backref('quiz_attempts', cascade='all, delete-orphan'))
    node = db.relationship('LearningPathNode')
    path = db.relationship('LearningPath')
    answers = db.relationship('QuizAttemptAnswer', backref='attempt', lazy=True,
                              cascade='all, delete-orphan')


class QuizAttemptAnswer(db.Model):
    """小测单题作答"""
    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('quiz_attempt.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    answered_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    question = db.relationship('Question')


class ReviewItem(db.Model):
    """间隔复习卡（简化 SM-2）：错题/衰减知识点按遗忘曲线排期，到期进入今日复习队列"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    interval_days = db.Column(db.Integer, nullable=False, default=1)
    repetitions = db.Column(db.Integer, nullable=False, default=0)   # 连续答对次数
    ease = db.Column(db.Float, nullable=False, default=2.5)          # 难度因子 1.3~2.8
    due_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/retired
    source_type = db.Column(db.String(20), nullable=False, default='wrong')  # wrong/mastery_decay
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'question_id', name='_user_review_uc'),
        db.Index('ix_review_user_due', 'user_id', 'status', 'due_at'),
    )

    user = db.relationship('User', backref=db.backref('review_items', cascade='all, delete-orphan'))
    question = db.relationship('Question')


class FocusSession(db.Model):
    """专注计时会话：番茄钟/正计时登记线下与线上学习时长，结束后并入当日打卡"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    topic = db.Column(db.String(200))              # 专注主题（如「复习线性代数」）
    mode = db.Column(db.String(10), nullable=False, default='pomodoro')  # pomodoro 倒计时 / stopwatch 正计时
    planned_min = db.Column(db.Integer, nullable=False, default=25)      # 计划分钟数
    actual_sec = db.Column(db.Integer, nullable=False, default=0)       # 实际专注秒数（结束时写入）
    status = db.Column(db.String(10), nullable=False, default='running')  # running/dropped/finished
    started_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    ended_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.CheckConstraint("mode IN ('pomodoro', 'stopwatch')", name='_focus_mode_ck'),
        db.CheckConstraint("status IN ('running', 'dropped', 'finished')", name='_focus_status_ck'),
        db.Index('ix_focus_user_started', 'user_id', 'started_at'),
    )

    user = db.relationship('User', backref=db.backref('focus_sessions', cascade='all, delete-orphan'))
