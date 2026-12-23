"""database/models/enums.py — 全域共用的枚举与口径字典（角色/考试状态/题型/难度/通知类型/社区分类…）

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：RoleEnum、ExamStatusEnum、GradeComponentTypeEnum、GradeAggregateEnum、QuestionTypeEnum、_QUESTION_TYPE_LABELS、QUESTION_TYPE_LABELS、DifficultyEnum、NotificationTypeEnum、PlanCategoryEnum、CommunityCategoryEnum、CommunityLinkTypeEnum、CommunityMomentVisibilityEnum、CommunityRepostTypeEnum
"""

# ═══════════════ enums ═══════════════


class RoleEnum:
    TEACHER = "teacher"
    STUDENT = "student"
    BOT = "bot"  # 系统训练对手（快速 PK 机器人），不可登录、不参与排行/积分入账

class ExamStatusEnum:
    DRAFT = "draft"
    PUBLISHED = "published"
    ENDED = "ended"

class GradeComponentTypeEnum:
    """v5.21 课程成绩册计分组件类型（String 承载、无 DB CHECK）。"""
    HOMEWORK = "homework"
    EXAM = "exam"
    ALL = (HOMEWORK, EXAM)

class GradeAggregateEnum:
    """v5.21 计分组件聚合策略：mean 仅计已完成项 / all 未做按 0 计入分母 / best 取最高得分率。"""
    MEAN = "mean"
    ALL = "all"
    BEST = "best"
    VALUES = (MEAN, ALL, BEST)

class QuestionTypeEnum:
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    FILL_BLANK = "fill_blank"
    TRUE_FALSE = "true_false"
    SHORT_ANSWER = "short_answer"
    PROGRAMMING = "programming"       # 编程题
    APPLICATION = "application"       # 应用题
    CALCULATION = "calculation"       # 计算题

    # 主观题集合：这些题型支持教师人工评分
    SUBJECTIVE_TYPES = {SHORT_ANSWER, PROGRAMMING, APPLICATION, CALCULATION}

    @classmethod
    def is_subjective(cls, q_type: str) -> bool:
        """判断是否为需要人工评分的主观题"""
        return q_type in cls.SUBJECTIVE_TYPES

    @classmethod
    def label(cls, q_type: str) -> str:
        """返回题型的中文名称"""
        return _QUESTION_TYPE_LABELS.get(q_type, q_type)


_QUESTION_TYPE_LABELS = {
    'single_choice':   '单选题',
    'multiple_choice': '多选题',
    'fill_blank':      '填空题',
    'true_false':      '判断题',
    'short_answer':    '问答题',
    'programming':     '编程题',
    'application':     '应用题',
    'calculation':     '计算题',
    'essay':           '论述题',   # 历史题型兜底（与前端 utils/enums.js 对齐）
}
# 公开别名：供导入解析等需要反查（中文→枚举键）的场景复用同一事实源
QUESTION_TYPE_LABELS = _QUESTION_TYPE_LABELS

class DifficultyEnum:
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"

    LABELS = {
        'easy': '简单',
        'medium': '中等',
        'hard': '困难',
    }

    @classmethod
    def label(cls, difficulty: str) -> str:
        """返回难度的中文名称（v4.6.1 枚举收敛：全后端唯一 label 来源）"""
        return cls.LABELS.get(difficulty, difficulty)

class NotificationTypeEnum:
    SUCCESS = "success"
    WARNING = "warning"
    INFO = "info"
    ERROR = "error"


class PlanCategoryEnum:
    """学习架构分类（v7.32）：学段/领域五分类，规划仓按此归档框架模板。"""
    UNIVERSITY = 'university'
    MIDDLE = 'middle'
    PRIMARY = 'primary'
    SOCIAL = 'social'
    EXAM = 'exam'

    ALL = (UNIVERSITY, MIDDLE, PRIMARY, SOCIAL, EXAM)
    LABELS = {
        UNIVERSITY: '大学',
        MIDDLE: '中学',
        PRIMARY: '小学',
        SOCIAL: '社会学科',
        EXAM: '等级考试',
    }

    @classmethod
    def label(cls, category):
        return cls.LABELS.get(category, category)


# ──────────────────────────────────────────────────────────────
# v5.29 社区中心 · Phase 1 论坛 MVP
# ──────────────────────────────────────────────────────────────

class CommunityCategoryEnum:
    """社区帖子分类：String(20) 承载、无 DB CHECK，与项目现有枚举模式一致。"""
    DISCUSSION = 'discussion'     # 错题讨论
    SOLUTION = 'solution'         # 解法分享
    HELP = 'help'                 # 求助答疑
    EXPERIENCE = 'experience'     # 经验交流
    RESOURCE = 'resource'         # 资源下载
    OTHER = 'other'               # 其他

    ALL = (DISCUSSION, SOLUTION, HELP, EXPERIENCE, RESOURCE, OTHER)

    LABELS = {
        DISCUSSION: '错题讨论',
        SOLUTION:   '解法分享',
        HELP:       '求助答疑',
        EXPERIENCE: '经验交流',
        RESOURCE:   '资源下载',
        OTHER:      '其他',
    }

    @classmethod
    def label(cls, value: str) -> str:
        return cls.LABELS.get(value, value)


class CommunityLinkTypeEnum:
    """帖子关联对象类型：题目 / 作业 / 考试，可空表示不关联。"""
    QUESTION = 'question'
    HOMEWORK = 'homework'
    EXAM = 'exam'
    ALL = (QUESTION, HOMEWORK, EXAM)


# ──────────────────────────────────────────────────────────────
# v7.25 社区中心 · 微博化：动态（moment）
# 与 CommunityPost（论坛长帖）并行，语义不互相侵入：
# 动态 = 一句话/短文 + 转发引用 + 话题 + 关注流；论坛帖 = 分类/悬赏/已解决/投票。
# ──────────────────────────────────────────────────────────────

class CommunityMomentVisibilityEnum:
    """动态可见范围：公开 / 仅关注者 / 仅自己。"""
    PUBLIC = 'public'
    FOLLOWERS = 'followers'
    PRIVATE = 'private'
    ALL = (PUBLIC, FOLLOWERS, PRIVATE)

    LABELS = {
        PUBLIC: '公开',
        FOLLOWERS: '仅关注者',
        PRIVATE: '仅自己',
    }

    @classmethod
    def label(cls, value):
        return cls.LABELS.get(value, value)


class CommunityRepostTypeEnum:
    """转发形态：repost=纯转发（只带快照）/ quote=引用转发（可加评论）。"""
    REPOST = 'repost'
    QUOTE = 'quote'
    ALL = (REPOST, QUOTE)
