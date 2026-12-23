"""database/models/main_data.py — 主数据：用户、院系专业、课程、成绩方案、章节、题目

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：User、Department、Major、Course、CourseGradeScheme、Chapter、Question
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow
from database.models.enums import GradeAggregateEnum, GradeComponentTypeEnum, RoleEnum

# ═══════════════ main_data ═══════════════


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True)  # , nullable=False)
    password_hash = db.Column(db.String(60), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    sanctioned_at = db.Column(UTCDateTime)          # 竞技处罚时间（NULL=正常）
    sanction_reason = db.Column(db.String(200))     # 受限原因公示
    token_valid_at = db.Column(UTCDateTime)         # 令牌吊销水位（v4.6.1）：早于此时刻签发的 JWT 一律失效，NULL=从未吊销
    is_study_report_public = db.Column(db.Boolean, default=False, nullable=False)  # 学习报告是否公开（True=他人可查看）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    @property
    def is_sanctioned(self):
        return self.sanctioned_at is not None

    def set_password(self, password):
        from database import bcrypt
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        from database import bcrypt
        return bcrypt.check_password_hash(self.password_hash, password)

    def is_teacher(self):
        return self.role == RoleEnum.TEACHER

    def is_student(self):
        return self.role == RoleEnum.STUDENT

class Department(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    description = db.Column(db.Text)

    majors = db.relationship('Major', backref='department', lazy=True, cascade='all, delete-orphan')

class Major(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))

    __table_args__ = (
        db.UniqueConstraint('department_id', 'name', name='_dept_major_uc'),
    )

    courses = db.relationship('Course', backref='major', lazy=True, cascade='all, delete-orphan')
    questions = db.relationship('Question', backref='major', lazy=True)

class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    description = db.Column(db.Text)
    credit = db.Column(db.Float)
    semester = db.Column(db.String(20))

    __table_args__ = (
        db.UniqueConstraint('major_id', 'name', name='_major_course_uc'),
    )

    chapters = db.relationship('Chapter', backref='course', lazy=True, cascade='all, delete-orphan')
    questions = db.relationship('Question', backref='course', lazy=True)
    grade_schemes = db.relationship('CourseGradeScheme', backref='course', lazy=True,
                                    cascade='all, delete-orphan')

class CourseGradeScheme(db.Model):
    """v5.21 课程成绩册权重方案：一个教师对一门课的一条计分组件（作业/考试）。

    仅驱动只读加权视图，不改任何判分/total_score/ledger 口径；序列化在 gradebook_routes。"""
    __tablename__ = 'course_grade_scheme'
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)  # 建方案的教师
    component_type = db.Column(db.String(20), nullable=False, default=GradeComponentTypeEnum.HOMEWORK)  # homework/exam
    name = db.Column(db.String(100), nullable=False, default='')
    weight = db.Column(db.Float, nullable=False, default=0.0)   # 0~100，视图按 Σ权重归一，不强制和为 100
    aggregate = db.Column(db.String(10), nullable=False, default=GradeAggregateEnum.MEAN)  # mean/all/best
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    # 同表仅 created_by 一个 user 外键，显式 foreign_keys 规避歧义崩溃历史坑
    author = db.relationship('User', foreign_keys=[created_by])

class Chapter(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    description = db.Column(db.Text)
    order_num = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint('course_id', 'name', name='_course_chapter_uc'),
    )

    questions = db.relationship('Question', backref='chapter', lazy=True, cascade='all, delete-orphan')

class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    options = db.Column(JSONType)  # JSON 选项列表
    answer = db.Column(db.Text, nullable=False)
    analysis = db.Column(db.Text)
    knowledge = db.Column(db.Text)  # 知识点标签，逗号分隔（旧兜底；知识点主数据源见 question_knowledge_point）
    tags = db.Column(JSONType)  # v5.23 题目自由标签：字符串数组，多维组织/检索；与知识点正交，不进掌握度/判分/推荐口径
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    type = db.Column(db.String(20), nullable=False)
    difficulty = db.Column(db.String(20), nullable=False)
    source = db.Column(db.String(20), nullable=False, default='manual')  # manual/ai/past_exam
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'))  # 创建者（历史题目为 NULL）
    is_public = db.Column(db.Boolean, nullable=False, default=False)  # 是否公开到公共题库
    # 材料题（v4.3）：同 material_group 的题目共享一段阅读材料，material 存于组内每题（取首条非空）
    material = db.Column(db.Text)
    material_group = db.Column(db.String(50))
    # OJ 评测用例（v4.7 编程题）：[{input, expected}] stdin/stdout 判分；空=无自动评测，回落 AI/人工评分
    test_cases = db.Column(JSONType)
    # 编程语言（v6.9 OJ 多语言）：python/java/javascript（阶段 2 扩 c/cpp）；仅编程题有意义，默认 python 兼容存量
    language = db.Column(db.String(20), nullable=False, default='python')
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    creator = db.relationship('User', backref='questions', lazy=True)
