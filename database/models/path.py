"""database/models/path.py — 学习路径与证书：路径/节点/报名/进度/资源/结业与第三方证书展示

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：LearningPath、LearningPathNode、UserPathEnrollment、UserNodeProgress、PathCertificate、CERT_CATEGORY_LABELS、CERT_VERIFY_LABELS、UserCertificate、CERT_KIND_LABELS、CertificateDisplay
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ path ═══════════════



class LearningPath(db.Model):
    """专业学习路径：学习者为自己规划的结构化学习路线（个人学习计划：目标+周期+节点）"""
    id = db.Column(db.Integer, primary_key=True)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    learning_goal = db.Column(db.Text)                   # 学习目标：学完后希望达到什么程度
    start_date = db.Column(db.Date)                      # 计划开始日期
    target_end_date = db.Column(db.Date)                 # 计划完成日期
    target_hours = db.Column(db.Integer)                  # 预计总学时
    difficulty = db.Column(db.String(20), default='medium')
    version = db.Column(db.String(20), nullable=False, default='v1')
    status = db.Column(db.String(20), nullable=False, default='draft')  # draft/published/archived
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('major_id', 'title', 'version', name='_path_uc'),
        db.Index('ix_path_major_status', 'major_id', 'status'),
    )

    creator = db.relationship('User')
    major = db.relationship('Major', backref='learning_paths')
    nodes = db.relationship('LearningPathNode', backref='path', lazy=True,
                            cascade='all, delete-orphan', order_by='LearningPathNode.order_num')


class LearningPathNode(db.Model):
    """路径节点：路径中的一个学习步骤。

    学习对象六选一（至少挂一种，v7.21 放宽）：
    知识点 / 章节 / 课程 / 外链 / 富文本 / 附件。外链与富文本是「非结构化素材」的
    落点——规划仓模板里既有结构化条目，也有老师随手放进来的资料链接。
    """
    id = db.Column(db.Integer, primary_key=True)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    node_type = db.Column(db.String(20), nullable=False, default='knowledge_point')  # knowledge_point/chapter/course/link/text/file
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))          # v7.21 整门课程节点
    order_num = db.Column(db.Integer, nullable=False, default=0)
    role = db.Column(db.String(20), nullable=False, default='core')  # core/elective/review
    estimated_minutes = db.Column(db.Integer, default=30)
    notebook_id = db.Column(db.Integer, db.ForeignKey('notebook.id'), nullable=True)  # 配套代码笔记本
    # ── v7.21 非结构化素材 ──────────────────────────────
    title = db.Column(db.String(200))        # 外链/富文本/附件的展示标题
    url = db.Column(db.String(500))          # 外链地址
    content = db.Column(db.Text)             # 富文本 / 学习说明
    file_name = db.Column(db.String(255))    # 附件落盘文件名（uploads/ 下）
    file_size = db.Column(db.Integer)        # 附件字节数

    __table_args__ = (
        # 六类学习对象至少挂一种（v7.21 由「知识点或章节」放宽）
        db.CheckConstraint(
            '(knowledge_point_id IS NOT NULL) OR (chapter_id IS NOT NULL) '
            'OR (course_id IS NOT NULL) OR (url IS NOT NULL) '
            'OR (content IS NOT NULL) OR (file_name IS NOT NULL)',
            name='_node_ref_check'),
        # 同一路径内顺序号唯一（重排序时先置负数临时值再落最终值）
        db.UniqueConstraint('path_id', 'order_num', name='_path_node_order_uc'),
        db.Index('ix_path_node_path', 'path_id'),
    )

    knowledge_point = db.relationship('KnowledgePoint')
    chapter = db.relationship('Chapter')
    course = db.relationship('Course')
    notebook = db.relationship('Notebook', foreign_keys=[notebook_id])


class UserPathEnrollment(db.Model):
    """用户选课：用户加入某条学习路径"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    enrolled_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(20), nullable=False, default='active')  # active/completed/abandoned
    current_node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'))
    completed_count = db.Column(db.Integer, default=0)
    total_count = db.Column(db.Integer, default=0)        # 入学时节点总数快照
    completed_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'path_id', name='_enroll_uc'),
        db.Index('ix_enroll_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('path_enrollments', cascade='all, delete-orphan'))
    path = db.relationship('LearningPath', backref='enrollments')
    current_node = db.relationship('LearningPathNode')


class UserNodeProgress(db.Model):
    """用户节点进度：用户在路径节点上的学习状态（同 user+node 仅一条）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)  # 冗余便于按路径聚合
    node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='not_started')  # not_started/in_progress/mastered/skipped
    started_at = db.Column(UTCDateTime)
    mastered_at = db.Column(UTCDateTime)
    time_spent_sec = db.Column(db.Integer, default=0)
    attempts_count = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'node_id', name='_user_node_uc'),
        db.Index('ix_unp_user_path', 'user_id', 'path_id'),
    )

    node = db.relationship('LearningPathNode', backref='user_progress')


class PathCertificate(db.Model):
    """路径结业证书：完成全部节点 + 终测通过（>=80%）后颁发，幂等"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    serial_no = db.Column(db.String(32), nullable=False, unique=True)
    final_score = db.Column(db.Float, nullable=False, default=0.0)  # 终测得分率 0-1
    summary = db.Column(JSONType)   # 快照：{path_title, major_name, nodes, kps, minutes, earned_date}
    earned_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'path_id', name='_user_path_cert_uc'),
    )

    user = db.relationship('User', backref=db.backref('certificates', cascade='all, delete-orphan'))
    path = db.relationship('LearningPath', backref='certificates')


# ── 证书中心：社会/第三方证书（用户上传 + 教师核验）─────────────

# 类别/核验状态标签单一来源：后端与前端均以此为准，新增类别须同步补 label
CERT_CATEGORY_LABELS = {
    'language': '外语等级', 'it': '计算机等级', 'practice': '职业资格',
    'academic': '学历学位', 'award': '竞赛获奖', 'other': '其他',
}
CERT_VERIFY_LABELS = {'pending': '待核验', 'verified': '已核验', 'rejected': '已驳回'}


class UserCertificate(db.Model):
    """社会/第三方证书：用户登记现实获得的证书（四六级/计算机等级/一建二建/毕业学位等），
    上传佐证附件，教师核验后方在证书墙标记「已核验」；核验状态不阻止展示，仅影响角标。"""
    __tablename__ = 'user_certificate'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category = db.Column(db.String(20), nullable=False, default='other')
    title = db.Column(db.String(200), nullable=False)          # 证书名称，如「全国大学英语六级证书」
    issuer = db.Column(db.String(120))                         # 发证机构
    cert_no = db.Column(db.String(80))                         # 现实证书编号（可空）
    serial_no = db.Column(db.String(32), nullable=False, unique=True)  # 系统编号 ZHX-
    grade = db.Column(db.String(60))                           # 成绩/等级，如「425 分」「合格」
    earned_date = db.Column(UTCDateTime)                       # 获证日期
    note = db.Column(db.Text)                                  # 用户备注
    file_name = db.Column(db.String(120))                      # 佐证附件落盘名（uploads/）
    file_orig = db.Column(db.String(200))                      # 原始文件名
    file_size = db.Column(db.Integer)                          # 附件字节
    verify_status = db.Column(db.String(12), nullable=False, default='pending')
    verify_note = db.Column(db.String(200))                    # 教师核验意见
    verified_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    verified_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "category IN ('language', 'it', 'practice', 'academic', 'award', 'other')",
            name='_usercert_category_ck'),
        db.CheckConstraint(
            "verify_status IN ('pending', 'verified', 'rejected')",
            name='_usercert_verify_ck'),
        db.Index('ix_usercert_user', 'user_id'),
        db.Index('ix_usercert_status', 'verify_status'),
    )

    owner = db.relationship('User', foreign_keys=[user_id], backref=db.backref('social_certificates', cascade='all, delete-orphan'))
    verifier = db.relationship('User', foreign_keys=[verified_by])


# ── v7.19 证书公开分享 / 学习心得 ────────────────────────────────

# 三源证书的类型标识与中文名：证书墙/证书广场/分享文案共用，与 learning_routes 的 kind 分发同源
CERT_KIND_LABELS = {'system': '系统结业', 'module': '跨模块', 'social': '社会第三方'}


class CertificateDisplay(db.Model):
    """证书展示态旁表（v7.19）：公开开关 / 浏览数 / 已分享的社区帖。

    刻意不动三张证书原表：系统结业与赛季证书是平台颁发的只读资产，社会证书已有自己的
    核验字段，再往上叠「怎么展示」会把证书本体和展示意图混在一起。按 (cert_kind, cert_id)
    唯一，一份证书最多一行，没设置过就没有行（读侧按缺省私有处理），对既有证书零侵入。"""
    __tablename__ = 'certificate_display'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    cert_kind = db.Column(db.String(10), nullable=False)     # system / module / social
    cert_id = db.Column(db.Integer, nullable=False)          # 对应证书表主键（不加 FK，三表共享一列）
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    share_post_id = db.Column(db.Integer)                    # 分享到社区中心生成的帖子 id
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "cert_kind IN ('system', 'module', 'social')", name='_cert_display_kind_ck'),
        db.UniqueConstraint('cert_kind', 'cert_id', name='uq_cert_display_kind_cert'),
        db.Index('ix_cert_display_user', 'user_id'),
        db.Index('ix_cert_display_public', 'is_public'),
    )

    user = db.relationship('User', backref=db.backref('certificate_displays', cascade='all, delete-orphan'))
