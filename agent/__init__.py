# -*- coding: utf-8 -*-
"""agent 域包：全民 Agent（v8.6）的对外契约面。

需求：每个注册用户（不分教师/学生）配备 Agent，可给建议、生成资料文档；
产出先进暂存区（`agent_artifact`），由用户决定「导出到电脑」或「存入资料空间」。

目录职责（批① 落前三件，批② 落 context/engine，批④ 落 exporters，
v8.6 升级批 落 memory/tools/session）：
- `models.py`  AgentProfile / AgentArtifact / AgentMemoryItem / AgentShare /
               AgentSuggestFeedback 五表与域内常量
- `store.py`   域内唯一直接写库处：配备、暂存区读写、导入资料空间（幂等）、
               会话历史的读改删
- `routes.py`  蓝图 `api_agent_bp`（50 端点，前缀 /api/agent；批② +suggestions/chat、
  批③ +generate、批④ +export.md/docx/pdf/ipynb 四条、补丁四 +attach/export.mm，
  升级批 +conversations 五条历史端点与 +chat/stream 流式端点，v8.9 +12，
  v8.10 +restore/shares 三条，v8.14 +suggestions/feedback|adopt 两条，
  v8.15 +conversations/<id>/truncate，v8.16 +profiles/<id>/memories 四条，
  v8.17 +generate/jobs 三条（受理/进度/取消））
- `context.py` （批②）画像与教师名单上下文组装（只读 database，不自造衰减算法）
- `engine.py`  （批②③）建议/对话/生成编排，只调 ai_service 公开面且函数级延迟 import
- `exporters.py`（批④）md / docx / ipynb / pdf 四格式序列化（块树单一真源；
  ipynb 复用 notebook 域公开面 `notebook_to_ipynb`，是本域 notebook 出向边的唯一消费者）
- `memory.py`  （升级批①）长期画像按条沉淀：规则抽取、去重、上限、旧 JSON 惰性导入
- `tools.py`   （升级批②）十个**只读**工具（画像/错题/待复习/掌握度/计划/资料/笔记/
               代码笔记本/题库/教师考试）
- `session.py` （升级批②）有界多步循环（≤3 步）+ JSON 动作协议 + 单轮流式事件
- `fonts.py`   （升级批③）字体两条链：中文字体 + 数学符号 fallback（哈希清单 + cmap 探针）
- `formula.py` （升级批③）导出层公式落字：LaTeX 记号压成 Unicode（汉字字体都认）
- `portable.py`（v8.9）配置包/产物包导入导出（schema 版本化，导入是「加一份」不是覆盖）
- `share.py`   （v8.9）模板分享到社区 / 他人套用 / 产物只读链接（发帖走 api.community 公开面）
- `quiz.py`    （v8.9）产物里的练习题解析（只认 ai_service quiz 模板那套固定纯文本格式）
- `sync.py`    （v8.9）产物 → 考试/作业**草稿**（只建 DRAFT 不发布，仅教师可用）
- `queue.py`   （v8.17）生成作业队列：受理即返回、后台线程回填占位产物（长文档
               180 秒不再顶着前端超时），抢占/重试/额度留队与 material_queue 同构

批②③④ 未扩本面：context/engine/exporters 的消费者全在域内（routes），公开面按
「逐项对应实测跨域消费点」口径不变；批④ 只新增 agent→notebook 出向边（方向是
本域读它），域外消费者仍为零。升级批另把会话历史五函数与 AgentMemoryItem 加入
本面（同属域内消费，tests 经本面断言），`__all__` 由 18 名增至 24 名。

公开面口径：本包是**静态 re-export**，不是 v8.5 式的 PEP 562 活转发，因此
**不进 `_LIVE_FACE_DOMAINS`**——门 14 要求 `BLUEPRINTS` 元素名必须在本文件有
显式 import（AST 可见性校验），这与门 19「活转发域不得在包命名空间留值副本」
对同一域互斥。agent 跨域消费者只有装配根（取蓝图）与 tests（经本面打桩），
AI 侧打桩走已活转发的 `ai_service`，本域暂无打桩分家的实坑；将来若 tests 需要
monkeypatch 本域函数，必须先给门 14 加「活转发域免显式 import」口径再切换。

外部只允许 `from agent import <本面>`；子模块是域内私事，由
`tests/test_module_boundaries.py` 门 2/5/8/13/14/18 钉住。
"""
from agent.models import AgentArtifact, AgentMemoryItem, AgentProfile
from agent.queue import (process_agent_jobs, start_agent_queue,
                         stop_agent_queue)
from agent.routes import api_agent_bp
from agent.store import (artifact_kind_name, artifact_to_dict, create_conversation,
                         create_profile, delete_conversation, disable_profile,
                         discard_artifact, ensure_default_agent, get_artifact,
                         get_conversation, import_to_material, list_artifacts,
                         list_conversations, list_profiles, profile_to_dict,
                         rename_conversation, save_artifact, update_artifact,
                         update_profile)

# v8.6 蓝图注册表：装配根（app_factory/registry）只遍历本表。
BLUEPRINTS = [api_agent_bp]

__all__ = [
    'api_agent_bp',
    'BLUEPRINTS',
    'AgentProfile',
    'AgentArtifact',
    'AgentMemoryItem',
    'ensure_default_agent',
    'list_profiles',
    'create_profile',
    'update_profile',
    'disable_profile',
    'list_artifacts',
    'get_artifact',
    'save_artifact',
    'update_artifact',
    'discard_artifact',
    'import_to_material',
    'artifact_kind_name',
    'profile_to_dict',
    'artifact_to_dict',
    'list_conversations',
    'create_conversation',
    'get_conversation',
    'rename_conversation',
    'delete_conversation',
    # v8.17：装配根（app_factory/tasks.py）只认域公开面，队列三个入口同口径
    'start_agent_queue',
    'stop_agent_queue',
    'process_agent_jobs',
]
