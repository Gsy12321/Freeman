"""database/models/exam.py — 考试主干：Exam/ExamQuestion/ExamStudent/ExamSession/Answer/Result

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：Exam、ExamQuestion、ExamStudent、ExamSession、Answer、Result
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow
from database.models.enums import ExamStatusEnum

# ═══════════════ exam ═══════════════


class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    start_time = db.Column(UTCDateTime, nullable=False)
    end_time = db.Column(UTCDateTime, nullable=False)
    duration = db.Column(db.Integer, nullable=False)  # 分钟
    status = db.Column(db.String(20), nullable=False, default=ExamStatusEnum.DRAFT)
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=True, index=True)  # v5.21 课程归属（可空，成绩册聚合用）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    invitation_code = db.Column(db.String(20), unique=True)
    invitation_url = db.Column(db.String(500))

    # ── v4.3 考务增强（迁移 0012）──────────────────────────────
    results_published = db.Column(db.Boolean, nullable=False, default=True)   # 成绩发布控制：False 时学生不可见分数
    max_attempts = db.Column(db.Integer, nullable=False, default=1)           # 最多作答次数（1=不允许补考/重考）
    score_strategy = db.Column(db.String(10), nullable=False, default='last') # 多次成绩策略 last/best
    paper_mode = db.Column(db.String(10), nullable=False, default='unified')  # unified 统一卷 / random 逐人抽题
    random_count = db.Column(db.Integer, nullable=False, default=0)           # random 模式每人抽题数（0=全卷）
    shuffle_options = db.Column(db.Boolean, nullable=False, default=False)    # 选择题选项逐人乱序
    multi_score_rule = db.Column(db.String(20), nullable=False, default='all_or_nothing')  # 多选题：all_or_nothing/partial(漏选按比例)
    anonymous_grading = db.Column(db.Boolean, nullable=False, default=False)  # 批改盲评（隐学生名）

    # ── v6.1 竞赛段位加分（迁移 0041，单向：竞赛→考试，只加分不免考）──
    rank_bonus_tier = db.Column(db.String(20), nullable=True)    # 段位门槛（取 `competition.gamification.TIERS` 的段位名，如青铜/黄金/王者），NULL=不启用
    rank_bonus_score = db.Column(db.Float, nullable=False, default=0)  # 达段位学生的加分（0=关闭）
    # ── v8.11 班级标签（迁移 0067）──────────────────────────────
    # 本仓没有班级表（学生归属靠「课程 + 名单」隐式表达），所以这里是自由文本标签
    # 而不是外键：只用于教师自己区分同名卷子/作业，不参与判分、名单、权限任何口径。
    class_name = db.Column(db.String(50), nullable=True)

    creator = db.relationship('User', backref=db.backref('exams', cascade='all, delete-orphan'), lazy=True)
    course = db.relationship('Course', backref='exams')
    # 删除考试时 ORM 级联清理题目配置/受邀学生/会话/成绩（依赖记录无独立存在意义）
    exam_questions = db.relationship('ExamQuestion', backref='exam', lazy=True,
                                     cascade='all, delete-orphan')
    exam_students = db.relationship('ExamStudent', backref='exam', lazy=True,
                                    cascade='all, delete-orphan')
    sessions = db.relationship('ExamSession', backref='exam', lazy=True,
                               cascade='all, delete-orphan')
    results = db.relationship('Result', backref='exam', lazy=True,
                              cascade='all, delete-orphan')

    def generate_invitation_code(self):
        import random
        import string
        # 8 位大写字母+数字（36^8 ≈ 2.82 万亿组合）；设最大重试次数防御性兜底，
        # 避免极端情况下 while 查重无限循环（正常碰撞概率可忽略）
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(10):
            code = ''.join(random.choices(alphabet, k=8))
            if not Exam.query.filter_by(invitation_code=code).first():
                self.invitation_code = code
                return
        raise RuntimeError("邀请码生成连续 10 次碰撞，请重试")

    def generate_invitation_url(self, base_url):
        # Vue3 SPA 承接：学生仪表盘读取 ?join= 邀请码后调 /api/exam/join/<code> 加入
        if self.invitation_code:
            self.invitation_url = f"{base_url}student?join={self.invitation_code}"

class ExamQuestion(db.Model):
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), primary_key=True)
    score = db.Column(db.Float, nullable=False, default=1.0)
    order = db.Column(db.Integer, nullable=False)

    question = db.relationship('Question')

class ExamStudent(db.Model):
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), primary_key=True)
    invited_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    extra_attempts = db.Column(db.Integer, nullable=False, default=0)  # 额外授权次数（补考）v4.3

    student = db.relationship('User')

class ExamSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    start_time = db.Column(UTCDateTime)
    end_time = db.Column(UTCDateTime)
    status = db.Column(db.String(20), nullable=False, default='in_progress')
    switch_count = db.Column(db.Integer, default=0)  # 切屏次数
    # ── v4.3 多次作答与逐人随机卷（迁移 0012）──
    attempt_no = db.Column(db.Integer, nullable=False, default=1)  # 第几次作答
    score = db.Column(db.Float)                                    # 本次得分（成绩单次记录）
    assigned_question_ids = db.Column(JSONType)                    # paper_mode=random 时本次抽到的题 id 列表
    option_map = db.Column(JSONType)                               # 选项乱序映射 {qid: [原索引...]}（仅含被打乱的题）

    student = db.relationship('User', backref=db.backref('exam_sessions', cascade='all, delete-orphan'), lazy=True)
    answers = db.relationship('Answer', backref='session', lazy=True,
                              cascade='all, delete-orphan')

class Answer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('exam_session.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    score = db.Column(db.Float)                  # AI 评分
    manual_score = db.Column(db.Float)           # 教师人工评分（None 表示未人工评分）
    manual_comment = db.Column(db.Text)          # 教师评语
    needs_manual_grade = db.Column(db.Boolean, default=False)  # 是否需要人工评分
    oj_verdict = db.Column(db.String(10))          # OJ 自动评测结果 AC/WA/TLE/RE（仅编程题有用例时写入）
    # v7.0 阶段 3 异步评测队列：pending=排队中 grading=评测中 done=已回填 failed=重放超限
    # （仅交卷链路异步模式写入；同步模式与练习/作业链路保持 NULL，读端按「非 pending/grading 即终态」处理）
    oj_status = db.Column(db.String(10))
    oj_attempts = db.Column(db.Integer, nullable=False, default=0)  # 异步评测已尝试次数（失败重放判据）

    @property
    def effective_score(self):
        """有效得分：有人工评分时取人工，否则取 AI"""
        return self.manual_score if self.manual_score is not None else (self.score or 0)

    @property
    def is_manual_graded(self):
        """是否已人工评分"""
        return self.manual_score is not None

class Result(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    score = db.Column(db.Float, nullable=False)
    total_score = db.Column(db.Float, nullable=False)
    submitted_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    ai_analysis = db.Column(db.Text)
    # ── v4.3 多次作答与成绩复核（迁移 0012）──
    session_id = db.Column(db.Integer)  # 成绩来源会话（普通 Integer 防循环外键；best/last 策略随之更新）
    review_status = db.Column(db.String(20), nullable=False, default='none')  # none/requested/resolved/rejected 成绩申诉
    review_reason = db.Column(db.Text)     # 学生申诉理由
    review_reply = db.Column(db.Text)      # 教师复核回复
    reviewed_at = db.Column(UTCDateTime)   # 复核时间

    # 同一学生同一考试只允许一条成绩记录，防止并发重复提交
    __table_args__ = (
        db.UniqueConstraint('exam_id', 'student_id', name='_result_exam_student_uc'),
    )

    student = db.relationship('User', backref=db.backref('results', cascade='all, delete-orphan'), lazy=True)
