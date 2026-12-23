"""database/models/ai.py — AI 会话/用量/额度/提问留痕

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：AiChatConversation、AiChatMessage、AiUsageLog、AiQuota、AiAskRecord
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ ai ═══════════════



# ── v4.4 学习体验升级：AI 会话持久化 / 专注计时 / 自由笔记 / 讲解卡 ────

class AiChatConversation(db.Model):
    """AI 学习助手会话：持久化多轮对话，支持历史回看与续聊"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False, default='新的对话')
    context = db.Column(db.String(60))   # 创建时所在页面模块（learning/today/wrong...）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.Index('ix_ai_conv_user_updated', 'user_id', 'updated_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_conversations', cascade='all, delete-orphan'))
    messages = db.relationship('AiChatMessage', backref='conversation',
                               cascade='all, delete-orphan', lazy=True)


class AiChatMessage(db.Model):
    """AI 学习助手消息：归属某条会话，按创建先后排列"""
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('ai_chat_conversation.id'), nullable=False)
    role = db.Column(db.String(10), nullable=False)   # user / assistant
    content = db.Column(db.Text, nullable=False)
    degraded = db.Column(db.Boolean, nullable=False, default=False)  # AI 不可用时的降级回复标记
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_ai_msg_conv', 'conversation_id', 'id'),
    )


class AiUsageLog(db.Model):
    """AI 调用日志：每次生成类调用记一笔，耗时/结果状态供治理页统计成本"""
    __tablename__ = 'ai_usage_log'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    action = db.Column(db.String(40), nullable=False)   # chat/question/explain/material/analyze/grade...
    status = db.Column(db.String(10), nullable=False, default='success')  # success/degraded/fail
    cost_ms = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('success', 'degraded', 'fail')", name='_ai_log_status_ck'),
        db.Index('ix_ai_log_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_usage_logs', cascade='all, delete-orphan'))


class AiQuota(db.Model):
    """AI 每日生成配额：默认 30 次/天，教师可按用户调整；跨天惰性重置"""
    __tablename__ = 'ai_quota'
    # ondelete='CASCADE' 让 DB 层删 User 时连带删 quota；cascade 让 ORM 层同步（#34）
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    daily_limit = db.Column(db.Integer, nullable=False, default=30)
    used_today = db.Column(db.Integer, nullable=False, default=0)
    reset_date = db.Column(db.Date, nullable=False)

    user = db.relationship('User', backref=db.backref('ai_quotas', cascade='all, delete-orphan', uselist=False))


class AiAskRecord(db.Model):
    """AI 答疑留痕（v7.20）：存「问了什么 + 答了什么」，同一疑问短期内重问直接复用上次的解析。

    为何单开一张表而不往 `ai_usage_log` 加正文字段：那张表是治理统计表，每次调用（含
    fail/degraded）都写一行，成本页要整表扫；把 Text 正文塞进去会让统计查询拖着大字段跑。
    留痕与统计是两种读路径，分家才对。

    为何要复用而不只是存：答疑一次要烧一次额度与十几秒外呼。命中判定用「用户 + 题 +
    疑问 + 作答」四元组指纹，换一道题、换一个问法、改一次作答都会重新生成，不会把旧
    解析硬套到新问题上。

    `question_content` 存题面快照而不是只靠外键：删题路由只守了 ExamQuestion，一道被错题本
    引用过的题随时可能被删；FK 因此取 SET NULL（不阻塞删题），题面快照保证删完仍看得懂当时在问什么。"""
    __tablename__ = 'ai_ask_record'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id', ondelete='SET NULL'))
    question_content = db.Column(db.Text)          # 题面快照（题目被删后仍可读懂）
    doubt = db.Column(db.Text)                     # 学生的疑问原文
    student_answer = db.Column(db.Text)
    analysis = db.Column(db.Text, nullable=False)
    source = db.Column(db.String(10), nullable=False, default='ai')   # ai 真生成 / rule 降级
    fingerprint = db.Column(db.String(40), nullable=False)            # 四元组 sha1，命中复用用
    hit_count = db.Column(db.Integer, nullable=False, default=1)      # 被复用次数（含首次）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    last_hit_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('ai', 'rule')", name='_ai_ask_source_ck'),
        db.Index('ix_ai_ask_user_fp', 'user_id', 'fingerprint'),
        db.Index('ix_ai_ask_created', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_ask_records', cascade='all, delete-orphan'))
    question = db.relationship('Question')
