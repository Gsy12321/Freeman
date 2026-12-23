# -*- coding: utf-8 -*-
"""app_factory — 应用装配工厂（v8.3 Phase C）。

原 `app.py` 是 795 行的**模块级单例脚本**：`import app` 就在建 Flask、连库、探便携
Redis、挂 27 个蓝图、注册错误页与 SPA 兜底。这带来三个说不清的问题：

1. 「装配」没有边界——想只拿数据层起个 worker 进程（Phase D）就必须 import 全站路由；
2. 顺序靠代码物理位置隐式保证（便携 Redis → init_redis → init_security → 业务路由
   import 期要全局 `limiter`），谁在后面插一行就能把服务弄不起来；
3. `import app` 的隐式副作用被 5 个运维脚本和 40+ 测试文件依赖，却没有任何地方写明
   「import 它到底发生了什么」。

现在装配显式成四步，顺序即契约：

| 步骤 | 函数 | 干什么 | 为什么不能换序 |
|---|---|---|---|
| 1 | `build.build_app` | Flask 实例 + 配置 + 双后端派生项 + db/migrate + WAL | 后面三步都要一个已 init_app 的 app |
| 2 | `runtime.init_runtime` | 便携 Redis → init_redis → init_security → bcrypt → Socket.IO → ORM 事件 | 路由 import 期要全局 `limiter`，必须在第 3 步之前 |
| 3 | `registry.register_blueprints` | 遍历各域 `BLUEPRINTS` 挂 `/api` | 依赖第 2 步的 limiter |
| 4 | `http.register_http` | healthz / 错误处理 / 访问日志 / uploads / SPA 兜底 | SPA catch-all 必须最后注册，保证 `/api/*` 语义优先 |

`app.py` 退化成薄壳：`app = create_app()` + 启动装配（bootstrap）+ 周期任务登记 +
`__main__` 服务入口。模块级 `app` / `socketio` 名字保留，`waitress`/`flask run` 的
`app:app` 用法与 40+ 测试文件零改动。

v8.4 Phase D 再补两个**不在**上面四步里的装配段，它们与 HTTP 无关、可被别的进程入口
单独复用（清单与顺序由门 17 钉死）：

- `bootstrap.init_database` / `bootstrap.capture_offline_baseline`：建库迁移与离线基线；
- `tasks.register_background_tasks` / `tasks.start_background_threads`：11 个周期任务的
  清单唯一来源 + 三类后台线程（调度器 / OJ 评测 / 讲义生成）的拉起口径。

于是 `worker.py` 只取「第 1、2 步 + 这两个段」就能起一个没有任何 HTTP 路由的后台进程，
而不再需要 `import app`（该边界由门 16 实测钉住：worker 装配出的 `url_map` 只剩
`init_security` 顺手挂的那条 `/api/csrf-token`，蓝图数为 0，且静态禁起 WSGI 服务器）。
"""
from app_factory.bootstrap import capture_offline_baseline, init_database
from app_factory.build import build_app
from app_factory.http import register_http
from app_factory.registry import (BLUEPRINT_PACKAGES, collect_blueprints,
                                  register_blueprints)
from app_factory.runtime import init_runtime
from app_factory.tasks import (QUEUE_KINDS, auto_end_expired_exams,
                               register_background_tasks, run_tasks_once,
                               start_background_threads, stop_background_threads,
                               task_sources)


def create_app(config_overrides=None):
    """装配一个完整可用的 Flask 应用，返回 app（Socket.IO 实例在 app.extensions['socketio']）。

    `config_overrides` 本版所有调用方都不传（配置仍以 `Config` 类属性 + 环境变量为准，
    这是 v7.1 双后端护栏的既定口径）；留这个形参是为了「工厂」名副其实，也让后续
    多实例/测试场景有明确注入口，而不是再去改 `Config` 类属性。
    """
    app = build_app(config_overrides)
    socketio = init_runtime(app)
    register_blueprints(app)
    register_http(app, socketio)
    return app


__all__ = ['create_app', 'build_app', 'init_runtime', 'register_blueprints',
           'register_http', 'collect_blueprints', 'BLUEPRINT_PACKAGES',
           'init_database', 'capture_offline_baseline',
           'QUEUE_KINDS', 'auto_end_expired_exams', 'task_sources',
           'register_background_tasks', 'start_background_threads',
           'stop_background_threads', 'run_tasks_once']
