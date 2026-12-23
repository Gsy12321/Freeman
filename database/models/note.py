"""database/models/note.py — 学习笔记：笔记、双向链接、讲解卡、文件夹

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：StudyNote、StudyNoteLink、ExplainCard、StudyFolder
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ note ═══════════════



class StudyNote(db.Model):
    """自由学习笔记：不绑定知识点的个人知识资产，支持分类/标签/置顶，可插入上传图片"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    category = db.Column(db.String(50))            # 分类（如 课堂/错题整理/灵感）
    tags = db.Column(JSONType)                     # 标签字符串数组
    pinned = db.Column(db.Boolean, nullable=False, default=False)
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / explain 讲解卡转存
    attachment_json = db.Column(JSONType)          # 附件（v4.6，迁移 0015）：[{filename, stored_name, size, uploaded_at}]
    # v7.27 公开与社区发布：公开后他人可读；发布到社区后回链帖子/动态 id
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    share_post_id = db.Column(db.Integer)
    share_moment_id = db.Column(db.Integer)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('manual', 'explain')", name='_note_source_ck'),
        db.Index('ix_study_note_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_study_note_public', 'is_public'),
    )

    user = db.relationship('User', backref=db.backref('study_notes', cascade='all, delete-orphan'))


class StudyNoteLink(db.Model):
    """笔记双链边表（v7.29 第三批，迁移 0057）。

    定位是「正文里 [[目标]] 的物化索引」，不是第二份真值：阅读视图与图谱仍以
    正文现算为准（否则改名/编辑就会让索引反过来决定用户看到什么）。边表只用来把
    两件事变成可 SQL 查询：待创建链接（target_title 在库里没有同名笔记）与反查
    「谁引用了我」，避开每开一次图就扫一千篇正文。

    刻意只存 target_title 不存 target_note_id：Obsidian 的 unresolved link 本来就
    是「先链后建」，存 id 会额外背上目标被删/改名后的悬空与陈旧问题。
    """
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    source_note_id = db.Column(db.Integer, db.ForeignKey('study_note.id', ondelete='CASCADE'),
                               nullable=False)
    target_title = db.Column(db.String(200), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('source_note_id', 'target_title', name='uq_note_link_source_target'),
        db.Index('ix_note_link_user_target', 'user_id', 'target_title'),
        db.Index('ix_note_link_source', 'source_note_id'),
    )

    # 两条外键都显式声明 relationship 并带 cascade：历史上 Notebook.user_id 只写 FK
    # 不写 relationship，同事务删 user 时 PG 直接 ForeignKeyViolation（v7.4 踩过）
    user = db.relationship('User', backref=db.backref('study_note_links', cascade='all, delete-orphan'))
    note = db.relationship('StudyNote', backref=db.backref('out_links', cascade='all, delete-orphan'))


class ExplainCard(db.Model):
    """知识点讲解卡：输入任意主题一键 AI 讲解，持久化可回看，可转存为笔记"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    topic = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))  # 命中库内知识点时回填
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_explain_card_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('explain_cards', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint')


# ── v4.5 学习社区升级：个人资料库 / 公开广场 / 关注体系 / AI 治理 ────

class StudyFolder(db.Model):
    """个人资料库文件夹：树形组织自己的学习资料，parent_id 为空即根目录"""
    __tablename__ = 'study_folder'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('study_folder.id'))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_folder_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('study_folders', cascade='all, delete-orphan'))
