"""database.models — 全部 ORM 模型的聚合公开面（v8.2 Phase B 起为包）。

原先这里是 2,467 行单文件、85+ 个类挤在一起，改任一域的表都要在整文件里翻;
现按域拆成 15 个子模块，本文件把名字逐个 re-export 回来，因此：
- 全项目 `from database.models import X`（实测 289 处）与 `import database.models`
  （32 处，靠 import 期把全部模型注册进 db.metadata 才建得出跨包外键）一字不改;
- Alembic env.py 走 current_app.extensions["migrate"].db，同样不受影响;
- 新域加表：在对应子模块定义，再在这里补一行导入。
"""

from database.models.enums import (  # noqa: F401
    CommunityCategoryEnum,
    CommunityLinkTypeEnum,
    CommunityMomentVisibilityEnum,
    CommunityRepostTypeEnum,
    DifficultyEnum,
    ExamStatusEnum,
    GradeAggregateEnum,
    GradeComponentTypeEnum,
    NotificationTypeEnum,
    PlanCategoryEnum,
    QUESTION_TYPE_LABELS,
    QuestionTypeEnum,
    RoleEnum,
    _QUESTION_TYPE_LABELS
)
from database.models.main_data import (  # noqa: F401
    Chapter,
    Course,
    CourseGradeScheme,
    Department,
    Major,
    Question,
    User
)
from database.models.exam import (  # noqa: F401
    Answer,
    Exam,
    ExamQuestion,
    ExamSession,
    ExamStudent,
    Result
)
from database.models.notification import Notification  # noqa: F401
from database.models.learning import (  # noqa: F401
    FocusSession,
    KnowledgeEdge,
    KnowledgeMastery,
    KnowledgePoint,
    PracticeAnswer,
    PracticeSession,
    QuizAttempt,
    QuizAttemptAnswer,
    ReviewItem,
    StudyLog,
    UserKpNote,
    WrongAnswerRecord,
    question_knowledge_point
)
from database.models.plan import (  # noqa: F401
    DailyTask,
    PlanSubject,
    PlanTemplate,
    PlanTemplateItem,
    StudyCheckin,
    StudyPlan,
    StudyPlanTask
)
from database.models.path import (  # noqa: F401
    CERT_CATEGORY_LABELS,
    CERT_KIND_LABELS,
    CERT_VERIFY_LABELS,
    CertificateDisplay,
    LearningPath,
    LearningPathNode,
    PathCertificate,
    UserCertificate,
    UserNodeProgress,
    UserPathEnrollment
)
from database.models.note import (  # noqa: F401
    ExplainCard,
    StudyFolder,
    StudyNote,
    StudyNoteLink
)
from database.models.insight import (  # noqa: F401
    INSIGHT_KIND_LABELS,
    INSIGHT_PERIOD_LABELS,
    INSIGHT_SECTION_LABELS,
    PAPER_SECTION_LABELS,
    StudyInsight
)
from database.models.ai import (  # noqa: F401
    AiAskRecord,
    AiChatConversation,
    AiChatMessage,
    AiQuota,
    AiUsageLog
)
from database.models.material import (  # noqa: F401
    MaterialFavorite,
    MaterialGenJob,
    MaterialReport,
    StudyMaterial
)
from database.models.social import UserFollow  # noqa: F401
from database.models.community import (  # noqa: F401
    CommunityComment,
    CommunityDmAccessLog,
    CommunityDmConversation,
    CommunityDmMessage,
    CommunityFavorite,
    CommunityLike,
    CommunityMoment,
    CommunityMomentComment,
    CommunityMomentFavorite,
    CommunityMomentTopic,
    CommunityNotification,
    CommunityPointLog,
    CommunityPollOption,
    CommunityPollVote,
    CommunityPost,
    CommunityReport,
    CommunityTopic,
    CommunityUserBlock,
    CommunityUserStat
)
from database.models.notebook import (  # noqa: F401
    CELL_TYPE_LABELS,
    NOTEBOOK_CTX_LABELS,
    NOTEBOOK_VISIBILITY_LABELS,
    Notebook,
    NotebookCell
)
from database.models.sysconfig import SysConfig  # noqa: F401

__all__ = [
    'AiAskRecord',
    'AiChatConversation',
    'AiChatMessage',
    'AiQuota',
    'AiUsageLog',
    'Answer',
    'CELL_TYPE_LABELS',
    'CERT_CATEGORY_LABELS',
    'CERT_KIND_LABELS',
    'CERT_VERIFY_LABELS',
    'CertificateDisplay',
    'Chapter',
    'CommunityCategoryEnum',
    'CommunityComment',
    'CommunityDmAccessLog',
    'CommunityDmConversation',
    'CommunityDmMessage',
    'CommunityFavorite',
    'CommunityLike',
    'CommunityLinkTypeEnum',
    'CommunityMoment',
    'CommunityMomentComment',
    'CommunityMomentFavorite',
    'CommunityMomentTopic',
    'CommunityMomentVisibilityEnum',
    'CommunityNotification',
    'CommunityPointLog',
    'CommunityPollOption',
    'CommunityPollVote',
    'CommunityPost',
    'CommunityReport',
    'CommunityRepostTypeEnum',
    'CommunityTopic',
    'CommunityUserBlock',
    'CommunityUserStat',
    'Course',
    'CourseGradeScheme',
    'DailyTask',
    'Department',
    'DifficultyEnum',
    'Exam',
    'ExamQuestion',
    'ExamSession',
    'ExamStatusEnum',
    'ExamStudent',
    'ExplainCard',
    'FocusSession',
    'GradeAggregateEnum',
    'GradeComponentTypeEnum',
    'INSIGHT_KIND_LABELS',
    'INSIGHT_PERIOD_LABELS',
    'INSIGHT_SECTION_LABELS',
    'KnowledgeEdge',
    'KnowledgeMastery',
    'KnowledgePoint',
    'LearningPath',
    'LearningPathNode',
    'Major',
    'MaterialFavorite',
    'MaterialGenJob',
    'MaterialReport',
    'NOTEBOOK_CTX_LABELS',
    'NOTEBOOK_VISIBILITY_LABELS',
    'Notebook',
    'NotebookCell',
    'Notification',
    'NotificationTypeEnum',
    'PAPER_SECTION_LABELS',
    'PathCertificate',
    'PlanCategoryEnum',
    'PlanSubject',
    'PlanTemplate',
    'PlanTemplateItem',
    'PracticeAnswer',
    'PracticeSession',
    'QUESTION_TYPE_LABELS',
    'Question',
    'QuestionTypeEnum',
    'QuizAttempt',
    'QuizAttemptAnswer',
    'Result',
    'ReviewItem',
    'RoleEnum',
    'StudyCheckin',
    'StudyFolder',
    'StudyInsight',
    'StudyLog',
    'StudyMaterial',
    'StudyNote',
    'StudyNoteLink',
    'StudyPlan',
    'StudyPlanTask',
    'SysConfig',
    'User',
    'UserCertificate',
    'UserFollow',
    'UserKpNote',
    'UserNodeProgress',
    'UserPathEnrollment',
    'WrongAnswerRecord',
    '_QUESTION_TYPE_LABELS',
    'question_knowledge_point',
]
