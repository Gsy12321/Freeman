"""自我学习模块 域包（v8.0 Phase A 由 api/learning_routes.py 拆出）。

子域模块 ai_chat, attachments, certificates, governance, insights, knowledge, materials, notes, paths, plan_templates, plans, practice, quizzes, reports, social, today, wrong；跨子域共享见 _shared（_misc 装未被子域引用的历史 helper）。路由在各子域模块被 import 时注册到
api_learning_bp 这个 Blueprint 上，故本 __init__ 显式拉全子模块。

v8.1 契约收口：跨域只允许 `from api.learning import <公开面>`，公开面即下方
`__all__` 逐个列出的名字；名单外一律域内私有，改名/合并/删除都不该牵连域外。
tests 为挠到内部逻辑允许 deep import 具体子域模块（门禁口径见该测试 docstring）。
"""
from api.learning import _misc  # noqa: F401  触发路由注册
from api.learning import ai_chat  # noqa: F401  触发路由注册
from api.learning import attachments  # noqa: F401  触发路由注册
from api.learning import certificates  # noqa: F401  触发路由注册
from api.learning import governance  # noqa: F401  触发路由注册
from api.learning import insights  # noqa: F401  触发路由注册
from api.learning import knowledge  # noqa: F401  触发路由注册
from api.learning import materials  # noqa: F401  触发路由注册
from api.learning import notes  # noqa: F401  触发路由注册
from api.learning import paths  # noqa: F401  触发路由注册
from api.learning import plan_templates  # noqa: F401  触发路由注册
from api.learning import plans  # noqa: F401  触发路由注册
from api.learning import practice  # noqa: F401  触发路由注册
from api.learning import quizzes  # noqa: F401  触发路由注册
from api.learning import reports  # noqa: F401  触发路由注册
from api.learning import social  # noqa: F401  触发路由注册
from api.learning import today  # noqa: F401  触发路由注册
from api.learning import wrong  # noqa: F401  触发路由注册

# ---- 公开面：逐项对应实测跨域消费点（门禁门 7 钉死，多一个少一个都红）----
from api.learning._shared import api_learning_bp, sync_wrong_from_answers
from api.learning._misc import (rebuild_note_links, resync_wrong_after_regrade,
                                sync_wrong_from_exam)

# v8.3 Phase C 蓝图注册表：装配根遍历本表而不是 `from api.learning import api_learning_bp`，
# 本域路由增减只动这里一处（本域虽只有一个蓝图，也走同一口径为 Phase D 裁剪铺路）。
BLUEPRINTS = [api_learning_bp]

__all__ = [
    'api_learning_bp',             # app.py 装配期注册蓝图
    'BLUEPRINTS',                  # v8.3 注册表化：装配根只读这张表，不再 deep import 子域
    'sync_wrong_from_answers',     # competition/pk_routes、competition/play_routes、homework/services
    'sync_wrong_from_exam',        # api/execution_routes、oj/queue
    'resync_wrong_after_regrade',  # api/result_routes 改判后重算错题
    'rebuild_note_links',          # scripts/rebuild_note_links 离线重建笔记链接
]
