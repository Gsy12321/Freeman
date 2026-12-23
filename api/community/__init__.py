"""社区中心 域包（v8.0 Phase A 由 api/community_routes.py 拆出）。

子域模块 admin, discovery, dm, moments, notifications, posts, users；跨子域共享见 _shared。路由在各子域模块被 import 时注册到
api_community_bp 这个 Blueprint 上，故本 __init__ 显式拉全子模块。

v8.1 契约收口：跨域只允许 `from api.community import <公开面>`，即下方 `__all__`
列出的名字；名单外一律域内私有。tests 允许 deep import 具体子域模块抓内部逻辑。
"""
from api.community import admin  # noqa: F401  触发路由注册
from api.community import bridge  # noqa: F401  跨模块内容同步入口（非路由）
from api.community import discovery  # noqa: F401  触发路由注册
from api.community import dm  # noqa: F401  触发路由注册
from api.community import moments  # noqa: F401  触发路由注册
from api.community import notifications  # noqa: F401  触发路由注册
from api.community import posts  # noqa: F401  触发路由注册
from api.community import users  # noqa: F401  触发路由注册

# ---- 公开面：逐项对应实测跨域消费点（门禁门 7 钉死）----
from api.community._shared import api_community_bp
from api.community.bridge import retract_community_post, sync_to_community
from api.community.users import LEVEL_THRESHOLDS

BLUEPRINTS = [api_community_bp]    # v8.3 Phase C 蓝图注册表（装配根遍历本表）

__all__ = [
    'api_community_bp',     # app.py 装配期注册蓝图
    'BLUEPRINTS',           # v8.3 注册表化：本域路由清单，增减路由只动上面一行
    'LEVEL_THRESHOLDS',     # competition/gamification_routes 等级阀值同源
    'sync_to_community',    # v6.1 跨模块→社区发帖唯一入口（原 utils/community_bridge.py，
                            #  v8.2 归位本域：它只写 CommunityPost，属社区域自己的事）
    'retract_community_post',  # v8.10 撤回同步出去的帖子（只删自己发的，软删）
]
