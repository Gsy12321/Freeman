# -*- coding: utf-8 -*-
"""装配第一步：造 Flask 实例并装载配置与数据层扩展（不含路由）。

从 `app.py` 模块级抽出来（v8.3 Phase C）。顺序契约见 `app_factory.__init__`：
本模块必须在 `runtime` 之前跑完——`init_security()` 要在 `db.init_app()` 之后才拿得到
app，而各域路由在 import 期就要全局 `limiter`，所以「build → runtime → blueprints」
这条顺序一步都不能换（原 app.py 是靠代码从上到下的物理顺序保证的，现在改成显式调用）。
"""
from flask import Flask
from flask_cors import CORS
from flask_migrate import Migrate
from sqlalchemy import event as _sa_event
import os

from config import Config, resolve_engine_options, backend_of, redact_url
from database import db
from utils.logger import logger

# 项目根（= app.py 所在目录）。必须明写：原 `Flask(__name__)` 在 app.py 里
# 能推出项目根，搬进子包后按 `__file__` 推就会变成 app_factory/，而
# `app.instance_path`（数据库备份写 instance/backups）与 root_path 直接挂钩。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_app(config_overrides=None):
    """建实例 + 装配置 + db/migrate 初始化，返回 app（此时还没有任何业务路由）。

    `config_overrides` 是给 Phase C 之后的测试/多实例留的口：本版本一律不传，
    配置仍以 `Config` 类属性 + 环境变量为准（传了也只是覆盖 app.config，不会回写
    Config——下游大量模块直接读 `Config.X`，这点必须清楚）。
    """
    # 全面接入 Vue3 SPA：禁用 Flask 静态目录与模板目录
    app = Flask('app', root_path=_ROOT, static_folder=None, template_folder=None)
    app.config.from_object(Config)
    app.url_map.strict_slashes = False
    if config_overrides:
        app.config.update(config_overrides)

    # 双后端一致性护栏（v7.1）：引擎选项与后端标识必须跟「实际生效 URI」对齐，而不是直接
    # 沿用 Config 类体里探活后定死的值。因为外部（tests/conftest.py、脚本注入环境变量、
    # dotenv 回读覆盖）完全可能只改 SQLALCHEMY_DATABASE_URI 而不重写派生项：
    #   - 把 PG 的 client_encoding 传给 sqlite3 会直接 TypeError；
    #   - healthz / 启动横幅会谎报一个与实际库不符的后端。
    # 故在此统一按已装入 app.config 的真实 URI 重算三个派生项。
    _uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = resolve_engine_options(_uri)
    app.config['DB_ACTIVE_BACKEND'] = backend_of(_uri)
    app.config['DB_URL_SAFE'] = redact_url(_uri)
    # 全局请求体上限：Flask 在解析前拦截超大上传/请求（413），防止磁盘/内存被灌满
    app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024
    # CORS 白名单与 Socket.IO 统一来自 Config.CORS_ORIGINS（环境变量/开发预置/生产空）
    CORS(app, supports_credentials=True, origins=Config.CORS_ORIGINS)

    db.init_app(app)
    Migrate(app, db)

    _tune_sqlite_wal(app)
    _announce_backend(app)
    return app


def _tune_sqlite_wal(app):
    """SQLite 并发优化（v4.0）：开启 WAL 日志模式——读不再阻塞单写者。

    缓解后台调度线程/请求线程/SocketIO 线程三方并发时的 database is locked；
    配合 connect_args timeout=30（busy_timeout）序列化写者竞争；
    synchronous=NORMAL 是 WAL 官方推荐搭配（崩溃不损库，仅断电极端情况可能丢最后一事务）。
    WAL/PRAGMA 为 SQLite 专属，PG 下执行会报错，故仅在 sqlite 方言下注册该 connect 监听；
    双后端（DB_BACKEND=auto/postgres/sqlite）下 PG 分支不注册，保持 SQLite 路径原样。
    """
    with app.app_context():
        if db.engine.dialect.name == 'sqlite':
            @_sa_event.listens_for(db.engine, "connect")
            def _sqlite_wal_pragma(dbapi_conn, _record):
                _cur = dbapi_conn.cursor()
                try:
                    _cur.execute("PRAGMA journal_mode=WAL")
                    _cur.execute("PRAGMA synchronous=NORMAL")
                finally:
                    _cur.close()


def _announce_backend(app):
    """启动即声明实际生效的数据库后端（v7.1）与离线交付模式（v7.5）。

    auto 档下 PG 探活失败会静默回落 SQLite，光看 .env 无法判断真连的是哪个库，
    故把去密码 URI 打进日志（密码永不出现在日志/响应）。
    取 app.config 而非 Config：上游可能只改了已装入的 URI，这里才是真实生效值。
    """
    with app.app_context():
        logger.info(f"[db] 生效后端={app.config['DB_ACTIVE_BACKEND']} "
                    f"url={app.config['DB_URL_SAFE']} "
                    f"(DB_BACKEND={app.config.get('DB_BACKEND')})")
        # 离线交付模式（v7.5）：这台机器没 PG，拿项目内镜像当主库在跑。
        # 必须说在明处：否则老师以为自己在用主库，写了一个星期才知道要归并。
        if app.config.get('DB_OFFLINE_MODE'):
            logger.warning(f"[db] 离线交付模式：{app.config.get('DB_OFFLINE_REASON')}；"
                           f"当前写入落在本地 SQLite，回有 PG 的机器后用 "
                           f"python scripts/offline_merge.py --export / --apply 归并")
