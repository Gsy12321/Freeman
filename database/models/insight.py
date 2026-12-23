"""database/models/insight.py — 学习心得与学术文档

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：INSIGHT_SECTION_LABELS、INSIGHT_PERIOD_LABELS、PAPER_SECTION_LABELS、INSIGHT_KIND_LABELS、StudyInsight
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ insight ═══════════════


# 心得三段结构的段名单一来源：前端分区标题、AI 提示词、社区帖正文都取这里，不再各写一套
INSIGHT_SECTION_LABELS = {
    'gains': '学习感悟与收获',
    'summary': '我的心得与总结',
    'reflection': '反思创造',
}
INSIGHT_PERIOD_LABELS = {
    'day': '按日', 'week': '按周', 'month': '按月', 'stage': '阶段', 'custom': '自定义',
}

# v7.26 学习成果双形态：心得（复盘）与论文（研究写作），同一张表按 kind 区分。
# 论文段位固定，与心得三段一样在 API 层做长度校验与白名单。
PAPER_SECTION_LABELS = {
    'abstract': '摘要',
    'keywords': '关键词',
    'intro': '引言',
    'method': '研究方法',
    'result': '结果与分析',
    'conclusion': '讨论与结论',
    'references': '参考文献',
}
INSIGHT_KIND_LABELS = {'insight': '学习心得', 'paper': '学术论文'}


class StudyInsight(db.Model):
    """学习心得：固定三段（感悟与收获 / 心得与总结 / 反思创造）+ 周期归档。

    与 StudyNote 的分工：笔记是随时记的知识碎片，心得是**回望一段周期**的复盘产出，故必须
    带周期字段且三段分开存——分开才能按段统计，也才能在卡片上并列三段。三段都允许留空
    （空段是常态），但至少要有一段有内容，该校验放 API 层而非 DB 层。"""
    __tablename__ = 'study_insight'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    # v7.26 成果形态：insight 心得（三段复盘）/ paper 论文（七段研究结构）
    kind = db.Column(db.String(20), nullable=False, default='insight', server_default='insight')
    gains = db.Column(db.Text, nullable=False, default='')        # 学习感悟与收获
    summary = db.Column(db.Text, nullable=False, default='')      # 我的心得与总结
    reflection = db.Column(db.Text, nullable=False, default='')   # 反思创造
    # 论文七段（摘要/关键词/引言/方法/结果/结论/参考文献），仅 kind='paper' 使用
    paper_json = db.Column(JSONType)
    period_type = db.Column(db.String(10), nullable=False, default='week')
    period_start = db.Column(UTCDateTime)
    period_end = db.Column(UTCDateTime)
    period_note = db.Column(db.String(80))                        # 阶段名/自定义说明
    tags = db.Column(JSONType)                                    # 标签字符串数组
    # v7.24 文档附件：Word/Excel/PPT/PDF/图片/视频/压缩包等，形态与资料附件一致
    # [{name, type, ext, stored_name, size, url?, uploaded_at}]
    attachment_json = db.Column(JSONType)
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / ai_draft AI 初稿改定
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    share_post_id = db.Column(db.Integer)                         # 分享到社区中心生成的帖子 id
    share_moment_id = db.Column(db.Integer)                       # v7.26 发布为微博动态生成的动态 id
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "period_type IN ('day', 'week', 'month', 'stage', 'custom')", name='_insight_period_ck'),
        db.CheckConstraint("source IN ('manual', 'ai_draft')", name='_insight_source_ck'),
        db.CheckConstraint("kind IN ('insight', 'paper')", name='_insight_kind_ck'),
        db.Index('ix_insight_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_insight_public', 'is_public'),
        db.Index('ix_insight_user_kind', 'user_id', 'kind'),
    )

    user = db.relationship('User', backref=db.backref('study_insights', cascade='all, delete-orphan'))
    plan = db.relationship('StudyPlan')
    knowledge_point = db.relationship('KnowledgePoint')
