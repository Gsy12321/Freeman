# -*- coding: utf-8 -*-
"""agent 域数据模型：AgentProfile（用户配备的 Agent）与 AgentArtifact（产出暂存区）

v8.6 批① 新建。五张表的定位差别是刻意的：

- `agent_profile` 是**身份**：每个注册用户至少有一个默认 Agent（「注册即配备」由
  `store.ensure_default_agent()` 惰性实现，不塞进注册线，也不在迁移里补种存量——
  跨方言写时间字面量不值当，且惰性路径本来就把新用户一起覆盖了）。
- `agent_artifact` 是**产出**：Agent 生成的建议/文档先进这里（`status='draft'`），
  由用户决定「导出到电脑」还是「存入资料空间」。后者才写 `study_material` 并回填
  `material_id`——这条单向边是需求原话，也是门 20（批⑥）要钉的东西：Agent 产出
  不许绕过暂存区直写资料库。
- `agent_memory_item`（升级批①）是**画像**：一行一条，可去重/可逐条删/可回溯来源。
- `agent_share`（v8.9）是**分享记录**：模板套用与只读链接共用一张表。
- `agent_gen_job`（v8.17 P1-4）是**作业**：异步生成的状态机，产物正文由它回填。

形态码不新造第三套口径：可生成形态取 `ai_service` 公开面的 `MATERIAL_TEMPLATES`
键（真源在 `ai_service/services.py:624`），另加两类 Agent 特有、**不能进资料库**的
`advice`/`report`——资料表的 `kind` 有 CHECK 约束（`database/models/material.py:52`
只认六形态 + manual），所以导入时必须映射，见 `store.import_to_material()`。
"""
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# 默认 Agent 的名字与规模上限（上限是防「一人开 200 个 Agent 把画像表灌满」）
DEFAULT_AGENT_NAME = '学习助手'
MAX_AGENTS_PER_USER = 5
# 暂存区每人 draft 上限：超出按 FIFO 转 discarded（content 是 Text，不设上限迟早涨爆）
MAX_DRAFT_PER_USER = 100
# 正文截断口径与资料库一致（materials.py 手写入库也是 30000），避免同一内容
# 在暂存区能存、进资料库被截成两样
ARTIFACT_CONTENT_LIMIT = 30000

# Agent 产出状态机：draft →(导入) imported / →(用户丢弃或溢出) discarded
DRAFT = 'draft'
IMPORTED = 'imported'
DISCARDED = 'discarded'
ARTIFACT_STATUSES = (DRAFT, IMPORTED, DISCARDED)

# Agent 归属口径：scope 只影响**默认上下文组装**（批② 用它决定读学生数据还是
# 教师名单），不做权限分级——教师学生都有 Agent，这是需求红线。
SCOPE_LEARNING = 'learning'
SCOPE_TEACHING = 'teaching'
SCOPE_CUSTOM = 'custom'
AGENT_SCOPES = (SCOPE_LEARNING, SCOPE_TEACHING, SCOPE_CUSTOM)

# advice/report 是 Agent 独有形态，资料库无对应档（资料表 kind 有 CHECK 白名单），
# 展示名在本域补——不塞进 MATERIAL_KIND_NAMES，那张表被 tests/test_material_batch.py
# 钉成「只含 AI 模板键」，往里加非生成形态会红在别人的契约上。
ARTIFACT_EXTRA_KINDS = ('advice', 'report')
ARTIFACT_KIND_EXTRA_NAMES = {'advice': '学习建议', 'report': '学情报告'}

# 产出来源：chat=对话里顺手生成 / oneshot=点按钮生成 / manual=用户手改过
ARTIFACT_ORIGINS = ('chat', 'oneshot', 'manual')

# ── 长期画像（v8.6 升级批①，迁移 0064）────────────────────────────
# 记忆条目四档。此前只有 `agent_profile.memory_json` 一整块 JSON，前端只暴露
# 「目标」一个输入框，所谓「随对话沉淀」没有落点；改按条落表后才能去重、逐条
# 删除、按条追溯来源（哪一轮对话沉淀的）。
MEMORY_GOAL = 'goal'
MEMORY_PREFERENCE = 'preference'
MEMORY_WEAKNESS = 'weakness'
MEMORY_FACT = 'fact'
MEMORY_KINDS = (MEMORY_GOAL, MEMORY_PREFERENCE, MEMORY_WEAKNESS, MEMORY_FACT)
MEMORY_KIND_NAMES = {MEMORY_GOAL: '目标', MEMORY_PREFERENCE: '偏好',
                     MEMORY_WEAKNESS: '薄弱点', MEMORY_FACT: '事实'}
# 单条上限 300：与 String(300) 对齐（UA/MySQL 下 varchar 超长是真截断真报错）
MEMORY_CONTENT_LIMIT = 300
# 每类上限：超出按最旧先删（与暂存区 FIFO 软删不同——记忆条目没有留存价值，
# 留着只会让注入 prompt 的画像越来越长）
MAX_MEMORY_PER_KIND = 20
# v8.9 增 auto：新 Agent 创建时从用户既有数据（活跃学习计划标题、掌握度最低的
# 知识点）同步一次画像，来源既不是手填也不是对话，标成 auto 才说得清它是谁写的
MEMORY_SOURCE_AUTO = 'auto'
MEMORY_SOURCES = ('manual', 'chat', MEMORY_SOURCE_AUTO)
# 旧 memory_json 的键 → 新 kind（惰性导入用）
LEGACY_MEMORY_KEYS = {'goals': MEMORY_GOAL, 'preferences': MEMORY_PREFERENCE,
                      'weaknesses': MEMORY_WEAKNESS}
# 面板/接口用的键 → kind：比 LEGACY 多一档 facts（新表原生支持，旧 JSON 里没有）
MEMORY_PAYLOAD_KEYS = {'goals': MEMORY_GOAL, 'preferences': MEMORY_PREFERENCE,
                       'weaknesses': MEMORY_WEAKNESS, 'facts': MEMORY_FACT}


class AgentProfile(db.Model):
    """用户配备的 Agent：一个名字 + 一段人设 + 一份长期画像"""
    __tablename__ = 'agent_profile'

    id = db.Column(db.Integer, primary_key=True)
    # ON DELETE CASCADE 与迁移 0065 同口径：ORM 的 delete-orphan 只管 session.delete，
    # 原生 SQL 删号时靠库级级联兜住（见迁移头部说明）
    user_id = db.Column(db.Integer,
                        db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    name = db.Column(db.String(30), nullable=False, default=DEFAULT_AGENT_NAME)
    # 人设片段：拼在既有 system 提示词**之后**作追加段，不替换平台底座
    # （底座含「拒绝考试作弊帮助」这类安全约束，被人设覆盖掉是事故）
    persona = db.Column(db.Text, nullable=False, default='')
    scope = db.Column(db.String(16), nullable=False, default=SCOPE_LEARNING)
    # 长期画像的**旧口径**（整块 JSON）：v8.6 升级批① 起真源搬到 `agent_memory_item`
    # 按条存（去重/逐条删/可回溯来源），本列只作存量数据的一次性导入源，不再写入。
    # 保留列而不删，是因为迁移删列在 SQLite 需要整表重建，收益不抵风险。
    memory_json = db.Column(JSONType)
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(12), nullable=False, default='active')  # active/disabled
    # v8.16 P1-3：画像自动抽取开关（默认开）。关掉只停「从对话里学新条目」，
    # 已有条目照常注入、照常可手改——「不想被记」和「把记下的一起删掉」是两回事
    memory_enabled = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        # 名称唯一仍覆盖全部行（含 disabled）。v8.10 评估过收窄成「只对 active 的
        # 部分唯一索引」，但 SQLite 删唯一约束只能整表重建，而本表被
        # `agent_artifact.agent_id` 以 ON DELETE CASCADE 引用——重建时的 DROP 会
        # 连带把产物删光（迁移零 PRAGMA 的硬约束下无法安全关闭外键检查）。
        # 同一诉求改用 `store.restore_profile` 满足：停用的 Agent 可以恢复，
        # 名字不必「腾」。详见迁移 0066 头部说明。
        db.UniqueConstraint('user_id', 'name', name='_agent_name_uc'),
        # 默认位是「部分唯一索引」（迁移 0066）：应用层 set_default/disable 都是
        # 先摘后置，索引只作并发兜底——同一用户同时存在两个默认会让读取路径与
        # 用户眼前看到的「默认」分家。
        db.Index('uq_agent_default_active', 'user_id', unique=True,
                 sqlite_where=db.text("is_default = 1 AND status = 'active'"),
                 postgresql_where=db.text("is_default AND status = 'active'")),
        db.CheckConstraint("scope IN ('learning', 'teaching', 'custom')",
                           name='_agent_scope_ck'),
        db.CheckConstraint("status IN ('active', 'disabled')", name='_agent_status_ck'),
        db.Index('ix_agent_user_status', 'user_id', 'status'),
    )

    user = db.relationship('User',
                           backref=db.backref('agents', cascade='all, delete-orphan'))

    @property
    def memory(self):
        return self.memory_json or {}


class AgentArtifact(db.Model):
    """Agent 产出暂存区：生成即落 draft，导出/入库都不改动正文本身"""
    __tablename__ = 'agent_artifact'

    id = db.Column(db.Integer, primary_key=True)
    agent_id = db.Column(db.Integer,
                         db.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                         nullable=False)
    # 归属冗余一份 user_id：权限判定只看它（与 StudyMaterial.user_id 同口径），
    # 不靠 agent→user 二跳，省一次 join 也少一处级联依赖
    user_id = db.Column(db.Integer,
                        db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default='advice')
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')      # Markdown
    # 产出来源：chat=对话里顺手生成 / oneshot=点按钮生成 / manual=用户手改过
    origin = db.Column(db.String(12), nullable=False, default='oneshot')
    # SET NULL（v8.10 迁移 0066）：会话被原生 SQL/DBA 删掉时把指针解绑，而不是
    # 让删除撞上外键冲突。`store.delete_conversation` 的显式解绑仍然保留——两条
    # 路径都要能走通，行为一致（见该函数 docstring）。
    conversation_id = db.Column(db.Integer,
                                db.ForeignKey('ai_chat_conversation.id',
                                              ondelete='SET NULL'))
    # 非空即「已存入资料空间」：重复导入直接返这一行，不再造第二份资料
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'))
    status = db.Column(db.String(12), nullable=False, default=DRAFT)
    error = db.Column(db.String(200))                              # 降级/失败原因
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False,
                           default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('draft', 'imported', 'discarded')",
                           name='_artifact_status_ck'),
        db.CheckConstraint("origin IN ('chat', 'oneshot', 'manual')",
                           name='_artifact_origin_ck'),
        db.Index('ix_artifact_user_status', 'user_id', 'status'),
        db.Index('ix_artifact_agent', 'agent_id'),
    )

    agent = db.relationship('AgentProfile',
                            backref=db.backref('artifacts',
                                               cascade='all, delete-orphan'))
    user = db.relationship('User',
                           backref=db.backref('agent_artifacts',
                                               cascade='all, delete-orphan'))


# ── 生成作业队列（v8.17 P1-4，迁移 0071）────────────────────────
# 生成是唯一「动辄 180 秒」的 AI 路径（`config.AI_DOC_TIMEOUT`），同步跑必然撞
# 前端/网关超时：前端报失败、服务端照常落稿，用户看到「凭空多出来的草稿」。
# 仓库里已有一张同构的 `material_gen_job`（ai_service 侧），但那张表由 ai_service
# 自己消费、写的是 `study_material`；agent 域的产物写在 `agent_artifact`，让
# ai_service 反向 import agent 会把「底层 → 业务」的倒挂再挂一条（门 13 的红线）。
# 故本域自建一张更贴形态的作业表，抢占/重试/额度留队三段逻辑照抄 material_queue。
GEN_PENDING = 'pending'
GEN_RUNNING = 'running'
GEN_DONE = 'done'
GEN_FAILED = 'failed'
GEN_CANCELLED = 'cancelled'
GEN_STATUSES = (GEN_PENDING, GEN_RUNNING, GEN_DONE, GEN_FAILED, GEN_CANCELLED)
# 在飞两档：占位产物带 `generating` 标记、暂存区不得当成品看待
GEN_ACTIVE = (GEN_PENDING, GEN_RUNNING)
# 单份作业最多生成次数：AI 调用异常回炉，超限置 failed 终态（与 material_queue 同值）
GEN_MAX_ATTEMPTS = 3


class AgentGenJob(db.Model):
    """一次异步生成作业：占位产物 + 状态机，是「生成中」的唯一事实源。

    为什么不复用一个 `agent_artifact.status='generating'`：那张表的 CHECK 白名单
    被 `_trim_drafts`、暂存区页签、导入幂等一起引用，加一档要动约束与统计口径，
    且「作业失败/取消」在产物上无法表达（产物还是那份产物）。作业单独一张表后，
    产物永远只有 draft/imported/discarded 三态，作业自己走 pending→running→
    done/failed/cancelled，两边都不必为对方改约束。
    """
    __tablename__ = 'agent_gen_job'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer,
                        db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    agent_id = db.Column(db.Integer,
                         db.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                         nullable=False)
    # 占位产物：受理时就落，正文由队列回填。SET NULL 是 PG 上的兜底——产物行若被
    # 运维直接删掉，作业行不该跟着 500（与 agent_artifact.conversation_id 同口径）
    artifact_id = db.Column(db.Integer,
                            db.ForeignKey('agent_artifact.id', ondelete='SET NULL'))
    kind = db.Column(db.String(20), nullable=False, default='advice')
    topic = db.Column(db.String(500), nullable=False, default='')
    subject = db.Column(db.String(50))
    difficulty = db.Column(db.String(20))
    # 归因会话同上：会话被删只解绑，不连带删作业（半截作业也会在暂存区留痕）
    conversation_id = db.Column(db.Integer,
                                db.ForeignKey('ai_chat_conversation.id',
                                              ondelete='SET NULL'))
    status = db.Column(db.String(12), nullable=False, default=GEN_PENDING)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    error = db.Column(db.String(200))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow,
                           onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'running', 'done', 'failed', "
                           "'cancelled')", name='_agent_gen_job_status_ck'),
        db.Index('ix_agent_gen_job_user_status', 'user_id', 'status'),
        db.Index('ix_agent_gen_job_status', 'status'),
    )

    user = db.relationship('User')
    agent = db.relationship('AgentProfile')
    artifact = db.relationship('AgentArtifact')


class AgentMemoryItem(db.Model):
    """Agent 长期画像的一条：目标 / 偏好 / 薄弱点 / 事实。

    为什么要从 `agent_profile.memory_json` 拆出来：整块 JSON 无法去重（同一句
    「想考研」聊十轮就叠十次）、无法逐条删（用户想删掉一条错判只能清空全部）、
    也无法回溯来源（哪一轮对话沉淀的）。拆成行之后这三件事都变成一条 SQL。

    归属只挂 `agent_id`：记忆是 Agent 的私有物，权限判定统一走「Agent 是不是
    本人的」（store.get_profile 已收口 active + user_id），不再冗余 user_id——
    多一列就多一处可以和 agent 主人不一致的脏数据。
    """
    __tablename__ = 'agent_memory_item'

    id = db.Column(db.Integer, primary_key=True)
    agent_id = db.Column(db.Integer,
                         db.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                         nullable=False)
    kind = db.Column(db.String(12), nullable=False)
    content = db.Column(db.String(300), nullable=False)
    # manual=用户在记忆面板手填 / chat=对话里由规则抽取沉淀 / auto=建 Agent 时
    # 从既有学习数据同步（v8.9 起，见 memory.sync_from_records）
    source = db.Column(db.String(8), nullable=False, default='manual')
    # 来源会话：会话被删时置空（不级联删记忆——那句话沉淀下来的东西仍然有效）
    # v8.12：库级补上 ON DELETE SET NULL（迁移 0068）。此前只有这句注释，FK 是普通
    # 约束——PG 上删一个沉淀过记忆的会话会直接外键冲突 500，注释与 DDL 各说一套。
    source_conversation_id = db.Column(db.Integer,
                                       db.ForeignKey('ai_chat_conversation.id',
                                                     ondelete='SET NULL'))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False,
                           default=utcnow, onupdate=utcnow)

    __table_args__ = (
        # 同一 Agent 下同类同文只留一条：规则抽取没有去重就会把同一句话叠成十行
        db.UniqueConstraint('agent_id', 'kind', 'content', name='_agent_memory_uc'),
        db.CheckConstraint("kind IN ('goal', 'preference', 'weakness', 'fact')",
                           name='_agent_memory_kind_ck'),
        db.CheckConstraint("source IN ('manual', 'chat', 'auto')",
                           name='_agent_memory_source_ck'),
        db.Index('ix_agent_memory_agent_kind', 'agent_id', 'kind'),
    )

    agent = db.relationship('AgentProfile',
                            backref=db.backref('memories',
                                               cascade='all, delete-orphan'))


# ── 共享（v8.9，迁移 0065）─────────────────────────────────────────
# 一张表承载两种分享：Agent 模板（他人可套用）与产物（可生成只读链接）。
# 为什么不拆两张：两者的差别只有 kind 与 target_id，拆开就是两套几乎同形的
# 建表/过期/失效逻辑；而 post_id / token 互斥（模板分享必有帖、链接必有 token），
# 一张表反而把「分享过什么」收在同一处。
SHARE_PROFILE = 'profile'
SHARE_ARTIFACT = 'artifact'
SHARE_KINDS = (SHARE_PROFILE, SHARE_ARTIFACT)
# 只读链接默认 72 小时、最长 30 天：产物正文可能含教师自编题，不该永久公开
SHARE_LINK_TTL_HOURS = 72
SHARE_LINK_MAX_HOURS = 720
# 模板快照里带的人设上限（与 profile.persona 的 2000 对齐）
SHARE_PAYLOAD_PERSONA_LIMIT = 2000
# 同一目标 24 小时内重复「分享到社区」不再发新帖，复用上一篇（v8.10）：手抖连点
# 两次不该在社区刷出两篇一模一样的帖子，「分享」这个动作本身是幂等的。
SHARE_REUSE_HOURS = 24
# 过期只读链接的留存期（v8.10）：过期 7 天后惰性清理。留一段缓冲是为了区分
# 「已过期」与「不存在」——当场删掉会让用户手上的链接从前者变成后者。
SHARE_EXPIRE_RETENTION_DAYS = 7


# ── 建议反馈（v8.14 P1-1，迁移 0069）────────────────────────────
# 建议条目从裸字符串升级为对象（text/why/action/estimate_min/kp_id）之后，「哪条
# 有用」需要一个落点：负反馈在下次生成时作排除项，采纳记录让「建议 → 行动」可审计。
SUGGEST_FEEDBACK_USEFUL = 'useful'
SUGGEST_FEEDBACK_USELESS = 'useless'
SUGGEST_FEEDBACK_ADOPTED = 'adopted'
SUGGEST_VERDICTS = (SUGGEST_FEEDBACK_USEFUL, SUGGEST_FEEDBACK_USELESS,
                    SUGGEST_FEEDBACK_ADOPTED)
# 建议动作四档：practice/review 可一键落成今日任务，generate 走生成，ask 填进对话框
SUGGEST_PRACTICE = 'practice'
SUGGEST_REVIEW = 'review'
SUGGEST_GENERATE = 'generate'
SUGGEST_ASK = 'ask'
SUGGEST_ACTIONS = (SUGGEST_PRACTICE, SUGGEST_REVIEW, SUGGEST_GENERATE, SUGGEST_ASK)
# 可一键采纳落库的两档（另两档是前端动作，不进后端写库路径）
SUGGEST_ADOPTABLE = (SUGGEST_PRACTICE, SUGGEST_REVIEW)
SUGGEST_SIGNATURE_LIMIT = 40
# 建议标题上限与 `agent_artifact.title` 对齐
SUGGEST_TITLE_LIMIT = 200
# 负反馈排除窗口：最近这么多条「不感兴趣」的标题不再出现在模型建议里
SUGGEST_EXCLUDE_LIMIT = 20


class AgentSuggestFeedback(db.Model):
    """一条建议的一次反馈（有用 / 不感兴趣 / 已采纳）。

    按 `(agent_id, signature)` 唯一：同一条建议重复点只覆盖 verdict，不刷出一堆行。
    `signature` 是标题归一后的哈希（不含快照指纹）——**这是刻意的**：若把快照
    算进签名，明天数据一变签名就变，「不感兴趣」只管今天，用户每天都要重复点
    一次。代价是「同文案不同上下文」被视作同一条，这比每天重设更符合直觉。
    """
    __tablename__ = 'agent_suggest_feedback'

    id = db.Column(db.Integer, primary_key=True)
    agent_id = db.Column(db.Integer,
                         db.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                         nullable=False)
    # 归属冗余一份 user_id：治理/清理按用户聚合时不必二跳 agent
    user_id = db.Column(db.Integer,
                        db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    signature = db.Column(db.String(SUGGEST_SIGNATURE_LIMIT), nullable=False)
    # 标题冗余一份：负反馈当排除项时要能读出「用户不想看的是哪条」，建议本身不落表
    title = db.Column(db.String(SUGGEST_TITLE_LIMIT), nullable=False, default='')
    verdict = db.Column(db.String(12), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow,
                           onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('agent_id', 'signature', name='_agent_suggest_fb_uc'),
        db.CheckConstraint("verdict IN ('useful', 'useless', 'adopted')",
                           name='_agent_suggest_verdict_ck'),
        db.Index('ix_agent_suggest_fb_agent_verdict', 'agent_id', 'verdict'),
    )

    agent = db.relationship('AgentProfile',
                            backref=db.backref('suggest_feedback',
                                               cascade='all, delete-orphan'))


class AgentShare(db.Model):
    """Agent 模板 / 产物的一次分享记录（社区帖 + 只读链接共用）。

    `target_id` 故意**不设外键**：Agent 停用、产物被丢弃后，已经发出去的社区帖
    仍要能打开——正文读的是 `payload` 快照，不是实时行。带外键反而会让「停用一个
    Agent」变成「帖子 500」。
    """
    __tablename__ = 'agent_share'

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer,
                         db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(12), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    # 分享到社区中心时的帖子 id（模板套用靠它反查 payload）
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'))
    # 只读链接令牌（产物分享），与 post_id 互斥
    token = db.Column(db.String(64), unique=True)
    payload = db.Column(JSONType)
    fork_count = db.Column(db.Integer, nullable=False, default=0)
    expires_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("kind IN ('profile', 'artifact')",
                           name='_agent_share_kind_ck'),
        db.Index('ix_agent_share_kind_post', 'kind', 'post_id'),
        db.Index('ix_agent_share_owner', 'owner_id'),
    )

    owner = db.relationship('User')
