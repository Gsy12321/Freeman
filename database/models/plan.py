"""database/models/plan.py — 学习规划：计划/任务、学科目录、模板、打卡、每日任务

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：StudyPlan、StudyPlanTask、PlanSubject、PlanTemplate、PlanTemplateItem、StudyCheckin、DailyTask
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ plan ═══════════════



class StudyPlan(db.Model):
    """学习计划：由多个具体任务条目组成（学知识点/看资源/刷题/自定义），勾选打卡推进"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    target_count = db.Column(db.Integer, nullable=False, default=50)  # 旧题量式字段，保留兼容（任务清单式下不再使用）
    completed_count = db.Column(db.Integer, nullable=False, default=0)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default='active')  # active / completed / paused
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    user = db.relationship('User', backref=db.backref('study_plans', cascade='all, delete-orphan'), lazy=True)
    tasks = db.relationship('StudyPlanTask', backref='plan', lazy=True,
                            cascade='all, delete-orphan', order_by='StudyPlanTask.order_num, StudyPlanTask.id')


class StudyPlanTask(db.Model):
    """学习计划任务条目：计划的最小执行单元，可勾选打卡"""
    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    task_type = db.Column(db.String(20), nullable=False, default='custom')
    # knowledge_point=学知识点 / resource=看资料 / practice=刷题 / custom=自定义
    # 注：resource 型自 v8.18 起只是「看资料」的清单项（原 learning_resource 外链已下线），
    # 阅读对象改由同计划任务关联的 StudyMaterial（plan_id/task_id）承载。
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    question_count = db.Column(db.Integer)               # 建议刷题数（practice 型）
    progress_count = db.Column(db.Integer, nullable=False, default=0)  # 已刷题数（practice 型自动核销累计）
    estimated_minutes = db.Column(db.Integer)            # 预计时长
    due_date = db.Column(db.Date)                        # 截止日（可空；逾期前端标红）
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/done
    done_at = db.Column(UTCDateTime)
    auto_done = db.Column(db.Boolean, nullable=False, default=False)  # 是否由系统自动核销（区别于手动打卡）
    order_num = db.Column(db.Integer, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_plan_task_plan', 'plan_id'),
    )

    knowledge_point = db.relationship('KnowledgePoint')


class PlanSubject(db.Model):
    """规划仓的学科/专业目录（v7.32）：按分类归档，内置若干，用户可自行添加。

    owner_id 为空表示系统内置（所有人可见）；非空表示用户自建（仅本人可见/可删）。
    模板通过 subject_id 归属到某个学科，同一分类下名称唯一，避免重复造目录。
    """
    __tablename__ = 'plan_subject'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    category = db.Column(db.String(20), nullable=False, default='university')
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    is_builtin = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # v7.47 主数据映射：规划仓的「学科」与教学侧的「专业」是两套目录（前者按学段/领域、
    # 后者是行政专业），不强行合并；同名时通过这一列关联，让规划仓能显示并跳到对应专业。
    # 可空：内置学科与不对应任何专业的学科保持无映射。
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('category', 'name', name='_plan_subject_uc'),
        db.Index('ix_plan_subject_category', 'category'),
    )

    owner = db.relationship('User')
    major = db.relationship('Major', foreign_keys=[major_id])


class PlanTemplate(db.Model):
    """学习规划仓模板（v7.21，v7.32 升级为学习架构）：可复用的学习路线模板。

    template_type：structured 结构化（条目挂课程/章节/知识点）
                   unstructured 非结构化（条目为外链/富文本/附件）
    visibility：private 仅自己可见 / public 公开到模板市场
    category/subject_id：按学段分类 + 学科专业归档（v7.32）
    is_framework：学习架构模板——条目只写阶段/模块框架，不含具体讲义与知识点（v7.32）
    is_builtin：系统内置框架（v7.32）；v7.45 起教师可直接编辑，编辑即本地化
                   （置 False + 归该教师），学生仍只能「复制成我的」
    seed_key：出厂内置框架锚点，启动补种按它判重（v7.45）
    """
    __tablename__ = 'plan_template'
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))          # 可空：跨专业通用模板
    subject_id = db.Column(db.Integer, db.ForeignKey('plan_subject.id'))
    category = db.Column(db.String(20), nullable=False, default='university',
                         server_default='university')
    is_framework = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    is_builtin = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    template_type = db.Column(db.String(20), nullable=False, default='structured')
    visibility = db.Column(db.String(10), nullable=False, default='private')
    difficulty = db.Column(db.String(20), default='medium')
    target_hours = db.Column(db.Integer)
    use_count = db.Column(db.Integer, nullable=False, default=0)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)
    # v7.45 出厂内置框架锚点：`database.init_data.PLAN_FRAMEWORK_SEEDS` 每条算一个
    # 稳定哈希，启动补种按它判重（不再按标题）。教师编辑后置 is_builtin=False
    # 但 seed_key 保留，既是「已本地化」的标记，也是「恢复内置」的还原锚点。
    seed_key = db.Column(db.String(64))

    __table_args__ = (
        db.Index('ix_plan_tpl_visibility', 'visibility'),
        db.Index('ix_plan_tpl_major', 'major_id'),
        db.Index('ix_plan_tpl_category', 'category'),
        db.Index('ix_plan_tpl_subject', 'subject_id'),
        # 一个出厂种子最多对应一现行（NULL 不参与唯一冲突，用户自建模板不受影响）
        db.Index('ux_plan_tpl_seed_key', 'seed_key', unique=True),
    )

    owner = db.relationship('User')
    major = db.relationship('Major')
    subject = db.relationship('PlanSubject')
    items = db.relationship('PlanTemplateItem', backref='template', lazy=True,
                            cascade='all, delete-orphan',
                            order_by='PlanTemplateItem.order_num')


class PlanTemplateItem(db.Model):
    """模板条目：模板中的一个有序学习步骤，指向某类学习对象。"""
    __tablename__ = 'plan_template_item'
    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey('plan_template.id'), nullable=False)
    item_type = db.Column(db.String(20), nullable=False, default='course')  # course/chapter/knowledge_point/link/text/file/module
    title = db.Column(db.String(200))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    url = db.Column(db.String(500))
    content = db.Column(db.Text)
    file_name = db.Column(db.String(255))
    file_size = db.Column(db.Integer)
    required = db.Column(db.Boolean, nullable=False, default=True)
    estimated_minutes = db.Column(db.Integer, default=60)
    order_num = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('template_id', 'order_num', name='_plan_tpl_item_order_uc'),
        db.Index('ix_plan_tpl_item_tpl', 'template_id'),
        # 条目必须挂一种学习对象
        db.CheckConstraint(
            '(course_id IS NOT NULL) OR (chapter_id IS NOT NULL) '
            'OR (knowledge_point_id IS NOT NULL) OR (url IS NOT NULL) '
            'OR (content IS NOT NULL) OR (file_name IS NOT NULL)',
            name='_plan_tpl_item_ref_check'),
    )

    course = db.relationship('Course')
    chapter = db.relationship('Chapter')
    knowledge_point = db.relationship('KnowledgePoint')


class StudyCheckin(db.Model):
    """学习打卡：有效学习行为（交练/核销/小测/复习）自动写入当日记录，驱动连击天数"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    day = db.Column(db.Date, nullable=False)
    minutes = db.Column(db.Integer, nullable=False, default=0)   # 当日累计学习分钟数
    tasks_done = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    # v4.4 打卡心情日志：心情（happy/calm/tired/frustrated）与当日总结
    mood = db.Column(db.String(16))
    content = db.Column(db.Text)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'day', name='_user_day_checkin_uc'),
        db.Index('ix_checkin_user_day', 'user_id', 'day'),
    )

    user = db.relationship('User', backref=db.backref('checkins', cascade='all, delete-orphan'))


class DailyTask(db.Model):
    """每日学习任务：用户自己创建或采纳 AI 学习建议生成，按天归属展示在今日学习页"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    day = db.Column(db.Date, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    # manual=自建 ai=AI建议 peer_review=互评任务（v5.9）
    source = db.Column(db.String(20), nullable=False, default='manual')
    status = db.Column(db.String(10), nullable=False, default='pending')  # pending/done
    done_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('manual', 'ai', 'peer_review')",
                           name='_daily_source_ck'),
        db.CheckConstraint("status IN ('pending', 'done')", name='_daily_status_ck'),
        db.Index('ix_daily_task_user_day', 'user_id', 'day'),
    )

    user = db.relationship('User', backref=db.backref('daily_tasks', cascade='all, delete-orphan'))
