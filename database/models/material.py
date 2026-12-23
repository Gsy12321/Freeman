"""database/models/material.py — 资料库：学习资料、批量生成任务、收藏、报告

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：StudyMaterial、MaterialGenJob、MaterialFavorite、MaterialReport
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ material ═══════════════



class StudyMaterial(db.Model):
    """个人学习资料：AI 生成的多形态资料或手写沉淀，可公开到广场供他人收藏学习"""
    __tablename__ = 'study_material'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    folder_id = db.Column(db.Integer, db.ForeignKey('study_folder.id'))
    kind = db.Column(db.String(20), nullable=False, default='manual')
    # video_script 视频脚本包 / mindmap 讲义+思维导图 / lecture 结构化讲义 / summary 高浓度摘要 / quiz 练习题集 /
    # lesson_plan 教案（v7.14）/ manual 手写
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')   # Markdown（mindmap 含 mermaid 代码块）
    subject = db.Column(db.String(50))
    difficulty = db.Column(db.String(20))                       # entry/normal/exam 与题库难度语义对齐
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))  # 命中库内知识点时回填
    # v7.9 批量讲义：来源学习计划/任务的可空关联。只靠 knowledge_point_id 反查会
    # 漏掉 practice/custom 型任务（它们没有 KP），且跨计划同 KP 会串，故显式建列。
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'))
    task_id = db.Column(db.Integer, db.ForeignKey('study_plan_task.id'))
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / ai 生成
    # v7.18 资料附件：用户自行添加的文档/表格/PPT/PDF/链接/视频/图片/思维导图文件。
    # 结构 [{name,type,ext,stored_name|url,size,uploaded_at}]，与 StudyNote.attachment_json
    # 同构。用 JSON 列而不建新表：附件只是资料的附属展示物，没有独立查询/权限/统计
    # 需求，建表要多背一套镜像对账与级联清理。
    attachment_json = db.Column(JSONType)
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    # v7.66 主文件标记：同一知识点/文件夹一组资料里，被指定为「主文件」的那份排首要
    # 位置（一般是完整讲义），习题/其它文档随其后成组展示。默认按形态判定（lecture
    # 视为潜在主文件），此列供用户手动覆盖；互斥在写端点里保证，不建库级约束。
    is_primary = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(10), nullable=False, default='active')  # active/removed（举报下架）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("kind IN ('video_script', 'mindmap', 'lecture', 'summary', 'quiz', "
                           "'lesson_plan', 'manual')",
                           name='_material_kind_ck'),
        db.CheckConstraint("source IN ('manual', 'ai')", name='_material_source_ck'),
        db.CheckConstraint("status IN ('active', 'removed')", name='_material_status_ck'),
        db.Index('ix_material_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_material_public', 'is_public', 'status'),
        db.Index('ix_material_plan', 'plan_id'),
    )

    user = db.relationship('User', backref=db.backref('study_materials', cascade='all, delete-orphan'))
    folder = db.relationship('StudyFolder', backref='materials')
    knowledge_point = db.relationship('KnowledgePoint')


class MaterialGenJob(db.Model):
    """批量讲义生成队列行（v7.9）：一条学习计划任务对应一行，后台线程逐份消费。

    为什么不复用 StudyMaterial 的状态列做队列：资料行只在内容生成成功后才建，
    否则半成品会直接污染资料库/公开广场/收藏与举报链路（那些查询都没想过要过滤
    “生成中”）。队列与成品分两张表，失败原因、重试次数也有地方存。

    状态机以 DB 列为唯一事实源（对齐 oj/queue.py，不引外部 MQ）：
    pending→running→done/failed；抢占靠条件 UPDATE，重复投递/多 worker 不双生成。
    """
    __tablename__ = 'material_gen_job'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    batch_id = db.Column(db.String(32), nullable=False)      # 同一次批量受理共用，进整批完成判定
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey('study_plan_task.id'), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default='mindmap')
    title = db.Column(db.String(200), nullable=False)        # 成品资料标题（取任务标题）
    prompt = db.Column(db.String(500), nullable=False)       # 喂 AI 的知识点主题
    subject = db.Column(db.String(50))
    difficulty = db.Column(db.String(20))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    status = db.Column(db.String(12), nullable=False, default='pending')  # pending/running/done/failed
    attempts = db.Column(db.Integer, nullable=False, default=0)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'))
    error = db.Column(db.String(200))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'running', 'done', 'failed')",
                           name='_material_job_status_ck'),
        db.Index('ix_material_job_status', 'status'),
        db.Index('ix_material_job_batch', 'batch_id'),
        db.Index('ix_material_job_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User')
    plan = db.relationship('StudyPlan')
    task = db.relationship('StudyPlanTask')
    material = db.relationship('StudyMaterial')


class MaterialFavorite(db.Model):
    """资料收藏：一人一份，收藏出现在我的收藏列表"""
    __tablename__ = 'material_favorite'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'material_id', name='_user_material_fav_uc'),
    )

    user = db.relationship('User', backref=db.backref('material_favorites', cascade='all, delete-orphan'))
    material = db.relationship('StudyMaterial', backref='favorites')


class MaterialReport(db.Model):
    """资料举报：任何用户可举报公开资料，教师核实后下架或驳回"""
    __tablename__ = 'material_report'
    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'), nullable=False)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reason = db.Column(db.String(200), nullable=False, default='')
    status = db.Column(db.String(10), nullable=False, default='pending')  # pending/removed/rejected
    handler_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    note = db.Column(db.String(200))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    handled_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'removed', 'rejected')", name='_report_status_ck'),
        db.Index('ix_report_status', 'status', 'created_at'),
    )

    material = db.relationship('StudyMaterial', backref='reports')
    reporter = db.relationship('User', foreign_keys=[reporter_id], backref=db.backref('material_reports', cascade='all, delete-orphan'))
    handler = db.relationship('User', foreign_keys=[handler_id])
