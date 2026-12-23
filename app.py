# -*- coding: utf-8 -*-
"""app — HTTP 进程入口（v8.3 薄壳，v8.4 Phase D 起只保留 HTTP 侧职责）。

装配本体已搬进 `app_factory/`：`create_app()` 按「build → runtime → blueprints → http」
四步建应用（顺序即契约，详见该包 docstring）；建库/离线基线在 `app_factory.bootstrap`，
后台任务清单与线程拉起口径在 `app_factory.tasks`。本模块只剩三件事：

1. `app = create_app()` —— 保住 `app:app`（flask run / waitress / PyInstaller 入口）与
   40+ 测试文件 `import app` 的既有口径，装配结果零漂移（572 条 URL / 27 个蓝图）；
2. 启动装配（bootstrap）：建库/迁移、离线基线快照、以及调度器 / OJ 评测队列 / 讲义队列 /
   Agent 生成队列四个后台线程的拉起，由 `_boot_done` 幂等门 + `before_request` 钩子兜住任意入口
   （`python app.py`、`flask run`、waitress/gunicorn 都能装配一次）；
3. `__main__` 服务入口：开发走 Werkzeug + Socket.IO，生产走 waitress。

与后台进程的分工：`python worker.py scheduler|oj|material` 走的是同一份任务清单与同一套
间隔口径（都取自 `app_factory.tasks`），但它只装「数据层 + 运行期基础设施」、不挂任何
HTTP 路由——那条边界由门 16 当场实测钉住，不是文档承诺。

刻意不做的事：不在这里转引用工厂内部名。`UPLOAD_FOLDER` 的真实持有者已是
`app_factory.http`——测试做上传目录隔离必须 patch 真实持有者，留一份转引用副本会静默
失效（v8.0 拆包时就为此付过学费）。`FRONTEND_DIST` 则因为本模块 `__main__` 的启动横幅
要用，才从 `app.config` 取（工厂侧 `_register_spa` 已把它写进同一处）。
"""
import os
import threading

from app_factory import create_app
from app_factory.bootstrap import capture_offline_baseline, init_database
from app_factory.tasks import start_background_threads
from config import Config

app = create_app()

# 兼容既有取法：模块级 `socketio`（未装 flask-socketio 时为 None，与 v8.2 前一致）
socketio = app.extensions.get('socketio')
FRONTEND_DIST = app.config.get('FRONTEND_DIST')

# ── 启动装配（幂等）：建库/迁移 + 后台线程 ─────────────────────────────────
# 原仅随 `python app.py`（__main__）执行；若改用 `flask run`、gunicorn/waitress 以
# app:app 方式导入启动，调度器会静默不启动（过期收卷/竞赛结算/悬赏过期全部失效）。
# 现收敛为幂等的 bootstrap_app()，并由 before_request 钩子对任意入口兜底：
# 第一个请求到达时若尚未装配则补装配（多进程部署时每进程各装配一次，
# init_database 与调度任务均已幂等，重复执行安全）。
# 幂等门留在本模块：40+ 测试文件靠 `prod._boot_done.set()` 跳过 bootstrap（不跑迁移、
# 不起调度线程），这是既定的隔离口径，Phase D 也没动它。
_boot_lock = threading.Lock()
_boot_done = threading.Event()


def bootstrap_app():
    """幂等启动装配：init_database + 后台线程；失败不置位，下个请求重试。

    顺序是硬要求，不是排版：镜像事件必须早于任何写操作（含 init_database 自身的补种
    提交），离线基线必须晚于 init_database（否则把启动自身写的行当成「老师侧新增」），
    任务登记必须早于调度线程启动（不然线程每轮空转），整库镜像铺设放最后。
    """
    if _boot_done.is_set():
        return
    with _boot_lock:
        if _boot_done.is_set():
            return
        # v7.4：镜像事件先于任何写操作挂上（init_database 自身也会提交，如机器人账号
        # 与内置模板补种），register_events 幂等且不依赖应用上下文；主库为 SQLite 时
        # mirror_enabled() 直接为 False，整条链路空转，原有部署行为不变。
        from utils import sqlite_mirror
        sqlite_mirror.register_events()
        init_database(app)
        # 基线必须在 init_database 之后抓：启动自身会提交（机器人账号、内置模板），
        # 那些写在 PG 侧早就存在，当成「老师侧新增」归并回去只会撞主键
        capture_offline_baseline(app)
        # 四类常驻线程：调度器（内部先登记 11 个 tick 再起线程）+ OJ 异步评测（v7.0 阶段
        # 3，开关 OJ_ASYNC_GRADING 关闭时空转不处理）+ 批量讲义生成（v7.9）+ Agent 生成
        # 作业队列（v8.17 P1-4，受理即返回的落点）
        start_background_threads(app)
        # 首次启动把 PG 存量数据整库铺进 SQLite 镜像（已齐备则不动，不反复重刷）
        with app.app_context():
            sqlite_mirror.ensure_bootstrap()
        _boot_done.set()


@app.before_request
def _bootstrap_once():
    if not _boot_done.is_set():
        bootstrap_app()


if __name__ == '__main__':
    # 启动即装配（提前暴露建库/迁移错误，不等首请求）；before_request 钩子后续为无操作
    bootstrap_app()
    host = app.config['HOST']
    port = app.config['PORT']

    # ── SPA 托管状态打印 ──
    if Config.ENABLE_SPA_HOSTING:
        if FRONTEND_DIST and os.path.isfile(os.path.join(FRONTEND_DIST, 'index.html')):
            print(f'[SPA] Vue3 构建产物托管于: {FRONTEND_DIST}')
        else:
            dist_info = FRONTEND_DIST or '(未配置)'
            print(f'[SPA] 托管已启用但未发现前端构建产物 ({dist_info})：'
                  f'开发请用 Vite(5173)，生产请先在 frontend 目录执行 npm run build；'
                  f'若前端已独立部署，可在 .env 中设 ENABLE_SPA_HOSTING=false')
    else:
        print('[SPA] 前端托管已关闭（ENABLE_SPA_HOSTING=false），请确保前端从 Nginx/CDN 独立提供')

    if app.config['DEBUG']:
        # 开发模式：Werkzeug 开发服务器（threading 模式下 Socket.IO 经 simple-websocket 支持 WebSocket）
        if socketio:
            socketio.run(app, host=host, port=port, debug=True,
                         use_reloader=False, allow_unsafe_werkzeug=True)
        else:
            app.run(host=host, port=port, debug=True, use_reloader=False)
    else:
        # 生产模式：waitress 生产级 WSGI 服务器（纯 Python，Windows/Linux 通用）。
        # Flask-SocketIO 已在 init_app 时将 Socket.IO 中间件挂入 app.wsgi_app，
        # 直接 serve(app) 即可；Socket.IO 以 HTTP 长轮询工作（waitress 不支持
        # WebSocket 升级，客户端自动回退轮询；如需原生 WebSocket 请在 Linux 上
        # 用 gunicorn + eventlet/gevent worker）。
        try:
            from waitress import serve
        except ImportError:
            raise RuntimeError('生产模式需要 waitress，请先执行: pip install waitress')
        # 空闲超时配置化（v7.16）：它比 AI 出题的出站超时更容易被忽略——
        # 后端在算、前端在等，waitress 却在第 120 秒把整条连接掐掉，
        # 用户拿到的是「网络错误」而不是可读的超时文案。
        chan_timeout = int(app.config.get('WAITRESS_CHANNEL_TIMEOUT',
                                         getattr(Config, 'WAITRESS_CHANNEL_TIMEOUT', 120)))
        print(f'[生产] waitress WSGI 服务器启动: http://{host}:{port}'
              f'（Socket.IO 长轮询模式；调试器已关闭；channel_timeout={chan_timeout}s）')
        # 与出题读超时同屏比对，防两层天花板被分开调到自相矛盾
        # （开发模式走 Werkzeug 不会命中这里，只能靠这条日志在部署时提醒）。
        exam_ceiling = (int(getattr(Config, 'AI_EXAM_TIMEOUT', 180))
                        + 15 * int(getattr(Config, 'AI_EXAM_EXTRA_PER_Q', 12)))
        if chan_timeout < exam_ceiling:
            print(f'[生产][警告] channel_timeout={chan_timeout}s < AI 出题 20 道的出站超时 {exam_ceiling}s，'
                  f'请设 WAITRESS_CHANNEL_TIMEOUT={exam_ceiling + 240} '
                  f'并同步放宽 Nginx proxy_read_timeout')
        serve(app, host=host, port=port, threads=16, channel_timeout=chan_timeout)
