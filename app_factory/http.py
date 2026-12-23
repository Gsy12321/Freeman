# -*- coding: utf-8 -*-
"""装配第四步：平台级 HTTP 面（健康检查 / 错误处理 / 访问日志 / 静态托管）。

这些是**应用自身**的路由，不属于任何业务域，故不进各域 `BLUEPRINTS`，由本模块直接
注册在 app 上。从 `app.py` 模块级搬来（v8.3 Phase C），函数体逐字未改，只有两处结构性
差异：

1. 视图函数改成嵌套定义（工厂函数里才能用 `@app.route` 装饰器），endpoint 名不变，
   `app.view_functions['healthz']` / `['api_lint.api_lint']` 这类测试取法零影响；
2. `UPLOAD_FOLDER` / `FRONTEND_DIST` 的真实持有者从 `app` 模块变成本模块——
   测试做上传目录隔离时必须 patch 真实持有者（patch 一个转引用的副本无效，这是
   v8.0 拆包时就付过学费的坑），`tests/conftest.py::_UPLOAD_BINDINGS` 与
   `tests/test_upload_isolation_v5_32.py::_MODULE_ATTRS` 已随之改指 `app_factory.http`。
"""
from flask import current_app, jsonify, request, send_from_directory, abort
from sqlalchemy.exc import IntegrityError  # noqa: F401  （500 处理链保留原 import 面）
import html
import os
import sys
import threading

from config import Config
from database import db
from utils.logger import logger, access_logger

# 用户可写资源根目录（frozen = exe 所在目录；dev = 项目根）
# uploads/ 存放用户上传的图片/视频附件；与 instance/ 一样必须落在 APP_DIR 下
# （PyInstaller _MEIPASS 只读且进程退出即清理，绝不能用作上传目录）
UPLOAD_FOLDER = os.path.join(Config.APP_DIR, 'uploads')

# 项目根（= app.py 所在目录），用于解析 frontend/dist：原实现取 app.py 的
# `os.path.dirname(os.path.abspath(__file__))`，本模块在子包里，故上跳一级。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 高频/自激请求不记访问日志：
# - /api/logs* 前端日志上报，写访问日志会形成“上报→记录→再上报”的自激循环
# - /socket.io Socket.IO 轮询/握手，请求频率极高
# - /api/csrf-token 前端高频获取
# - SPA 静态资源（js/css/图片/字体等）
_LOG_SILENT_PREFIXES = ('/healthz', '/api/logs', '/socket.io', '/api/csrf-token', '/assets/')
_LOG_SILENT_SUFFIXES = ('.js', '.css', '.ico', '.png', '.jpg', '.jpeg', '.gif',
                        '.svg', '.woff', '.woff2', '.ttf', '.eot', '.map')

# 纯静态错误页（占位符字符串替换，不经过模板引擎）
_ERROR_PAGE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>__CODE__ - 为学空间</title>
    <style>
        body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
               background: #f3f4f6; min-height: 100vh; margin: 0;
               display: flex; align-items: center; justify-content: center; }
        .error-card { background: #fff; border-radius: 16px; padding: 3rem 4rem;
                      box-shadow: 0 10px 40px rgba(0,0,0,0.08); text-align: center; }
        .error-code { font-size: 4rem; font-weight: 700; color: #667eea; margin: 0; }
        .error-title { font-size: 1.25rem; color: #1f2937; margin: 0.5rem 0 1rem; }
        .error-msg { color: #6b7280; margin: 0 0 2rem; }
        .error-btn { display: inline-block; padding: 0.6rem 1.6rem; border-radius: 8px;
                     background: #667eea; color: #fff; text-decoration: none; }
        .error-btn:hover { background: #5a6fd6; }
    </style>
</head>
<body>
    <div class="error-card">
        <p class="error-code">__CODE__</p>
        <p class="error-title">__TITLE__</p>
        <p class="error-msg">__MESSAGE__</p>
        <a class="error-btn" href="/">返回首页</a>
    </div>
</body>
</html>"""

_SPA_MISSING_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><title>前端未构建</title>
<style>body{font-family:"Microsoft YaHei",sans-serif;background:#f3f4f6;display:flex;
min-height:100vh;align-items:center;justify-content:center;margin:0}
.card{background:#fff;border-radius:16px;padding:3rem 4rem;text-align:center;
box-shadow:0 10px 40px rgba(0,0,0,.08)}code{background:#f3f4f6;padding:2px 6px;border-radius:4px}</style>
</head>
<body><div class="card"><h2>前端页面尚未构建</h2>
<p>开发模式请运行 <code>npm run dev</code> 访问 Vite 开发服务器（默认 5173 端口）；</p>
<p>生产部署请在 <code>frontend</code> 目录执行 <code>npm run build</code> 生成 dist 后重启服务。</p>
<p>若前端已独立部署（CDN/Nginx），请在 .env 中设 <code>ENABLE_SPA_HOSTING=false</code>。</p>
</div></body></html>"""

# SPA 入口提供者：托管开启时由 _register_spa 赋成真函数，关闭时保持 None。
# 404 处理器必须判空（旧实现直接调用，托管关闭 + 浏览器路径会 NameError 退化成 500，
# 属搬移中发现的既有隐患，本版顺手收口并在更新日志登记）。
_spa_index_response = None


def _wants_json():
    """API 路径或纯 JSON 协商请求返回 JSON 错误；其余（浏览器页面）返回错误页"""
    if request.path.startswith('/api/'):
        return True
    accept = request.headers.get('Accept', '')
    return 'application/json' in accept and 'text/html' not in accept


def _static_error_page(code, title, message):
    return _ERROR_PAGE_HTML \
        .replace('__CODE__', html.escape(str(code))) \
        .replace('__TITLE__', html.escape(str(title))) \
        .replace('__MESSAGE__', html.escape(str(message))), code


def _error_response(code, title, message):
    if _wants_json():
        return jsonify({"message": message}), code
    return _static_error_page(code, title, message)


def _is_browser_route(path):
    """浏览器前端路由：GET 且最后一段无文件后缀，且不属于后端保留前缀"""
    if request.method != 'GET':
        return False
    if path.startswith(('/api/', '/socket.io', '/uploads/')):
        return False
    return '.' not in path.rsplit('/', 1)[-1]


def _request_user_label():
    """访问审计用户标识：从 Bearer JWT 读取 user_id（仅验签解码，不查库）；
    无 token 或非法 token 记为 Anonymous / invalid-token"""
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        try:
            import jwt
            payload = jwt.decode(auth_header.split(' ', 1)[1],
                                 current_app.config['SECRET_KEY'], algorithms=['HS256'])
            return f"user:{payload.get('user_id')}"
        except Exception:
            return 'invalid-token'
    return 'Anonymous'


def register_http(app, socketio=None):
    """注册平台级 HTTP 面（顺序：健康检查 → 错误处理 → 访问日志 → 静态托管）。"""
    _register_healthz(app, socketio)
    _register_error_handlers(app)
    _register_access_log(app)
    _register_uploads(app)
    _register_spa(app)


def _register_healthz(app, socketio):
    @app.route('/healthz', methods=['GET'])
    def healthz():
        """轻量健康检查端点（K8s / 负载均衡 / 运维探针通用）。

        仅返回关键依赖的可达性状态，不查库（数据库 ping 由更深层探针处理）：
        - ok          : 服务整体健康，可接受流量
        - db_ok       : SQLAlchemy engine 能执行 SELECT 1
        - db_backend  : 实际生效的数据库方言（sqlite/postgresql）
        - db_url      : 去密码的连接串（判断到底连的哪个库，不含密码）
        - db_error    : db_ok=false 时的可读原因（服务端 GBK 消息已解码）
        - redis       : 缓存层连接状态（None=未配置，True=可达，False=不可达）
        - redis_runtime : v7.6 便携 Redis 本轮做了什么（reused/spawned/none + 生效端口）
        - socketio    : 实时推送是否已启用
        - scheduler   : 后台调度线程是否存活
        - scheduler_tasks : 已登记的周期任务数（v8.1 注册制，0 表示装配漏了任务登记）
        - spa_hosting : 前端托管开关
        - app_dir     : 应用根目录（方便 frozen/开发模式对比）
        """
        # DB 轻量探针：SELECT 1，不触发 ORM session 初始化
        db_ok = True
        db_error = None
        try:
            with db.engine.connect() as conn:
                conn.execute(db.text('SELECT 1'))
        except Exception as e:
            db_ok = False
            # 中文 Windows 上 PG 服务端消息可能以 GBK 下发并抛 UnicodeDecodeError，
            # 直接 str(e) 会把真实原因吞掉，故走同一个解码口径
            from config import _decode_server_message
            db_error = _decode_server_message(e)

        # 缓存后端类型（None=完全未启用，'real'=真实 Redis 服务，'fake'=Fakeredis）
        # 不再只给布尔值，生产部署时能一眼看出是哪种后端
        try:
            from utils.redis_cache import current_backend
            redis_status = current_backend()   # None / 'real' / 'fake'
        except Exception:
            redis_status = None

        # scheduler 线程
        try:
            from utils.scheduler import _thread as _sched_thread
            scheduler_alive = bool(_sched_thread and _sched_thread.is_alive())
        except Exception:
            scheduler_alive = False
        # v8.1 A2：任务改注册制后，光看线程活着不够——没登记任务一样每轮空转，
        # 所以把任务数一并报出来（0 就说明装配期的 register_background_tasks 没跑到）
        try:
            from utils.scheduler import registered_tasks
            scheduler_tasks = len(registered_tasks())
        except Exception:
            scheduler_tasks = 0

        # Socket.IO
        socketio_alive = socketio is not None

        payload = {
            'ok': db_ok,                       # 以 DB 可达性为准的核心健康
            'db_ok': db_ok,
            'db_backend': current_app.config.get('DB_ACTIVE_BACKEND', Config.DB_ACTIVE_BACKEND),
            'db_url': current_app.config.get('DB_URL_SAFE', Config.DB_URL_SAFE),  # 去密码展示串
            'redis': redis_status,             # None=未配置
            # v7.6：这台机器上的 Redis 是复用的还是项目内自己拉起来的、生效在哪个端口。
            # 换设备排查时第一眼要能看出这个（不含密码）。
            'redis_runtime': current_app.config.get('REDIS_RUNTIME'),
            'socketio': socketio_alive,
            'scheduler': scheduler_alive,
            'scheduler_tasks': scheduler_tasks,
            'spa_hosting': Config.ENABLE_SPA_HOSTING,
            'app_dir': Config.APP_DIR,
            'frozen': getattr(sys, 'frozen', False),
        }
        # v7.4：PG→SQLite 镜像实时同步状态（主库为 SQLite 时只报 enabled=false+原因）
        from utils.sqlite_mirror import mirror_status
        payload['sqlite_mirror'] = mirror_status()
        # v7.5：离线交付模式与基线快照状态。只报文件存在性（healthz 要廉价，不跑 diff）
        if current_app.config.get('DB_OFFLINE_MODE'):
            from utils.offline_patch import baseline_path
            bp = baseline_path(current_app.config['OFFLINE_PATCH_DIR'])
            payload['offline'] = {
                'mode': True,
                'reason': current_app.config.get('DB_OFFLINE_REASON', ''),
                'baseline': os.path.basename(bp) if os.path.isfile(bp) else None,
                'baseline_size': os.path.getsize(bp) if os.path.isfile(bp) else None,
                'hint': '写出变更后用 python scripts/offline_merge.py --export 打补丁，'
                        '拷回有 PG 的机器后 --apply 归并',
            }
        if db_error:
            payload['db_error'] = db_error
        status_code = 200 if db_ok else 503
        return jsonify(payload), status_code


def _register_error_handlers(app):
    @app.errorhandler(400)
    def bad_request(error):
        logger.warning(f"400 Bad Request: {request.url} - {request.data}")
        return _error_response(400, "请求参数错误", "请求参数有误，请检查后重试")

    @app.errorhandler(401)
    def unauthorized(error):
        logger.warning(f"401 Unauthorized: {request.url} - IP: {request.remote_addr}")
        return _error_response(401, "未授权访问", "请先登录后再访问该页面")

    @app.errorhandler(403)
    def forbidden(error):
        logger.warning(f"403 Forbidden: {request.url} - User: {_request_user_label()}")
        return _error_response(403, "禁止访问", "您没有权限访问该资源")

    @app.errorhandler(404)
    def not_found(error):
        logger.warning(f"404 Not Found: {request.url}")
        if _wants_json():
            return jsonify({"message": "资源不存在"}), 404
        # 深层前端路由被刷新/直接访问：回退 index.html，由 vue-router 接管
        # （前端独立部署即 ENABLE_SPA_HOSTING=false 时没有 index 可回退，给规范 404 页
        #  而不是 NameError 退化成的 500——v8.3 搬移中发现的既有隐患，已收口）
        if _is_browser_route(request.path) and _spa_index_response is not None:
            return _spa_index_response()
        return _static_error_page(404, "页面不存在", "您访问的资源不存在或已被移除")

    @app.errorhandler(405)
    def method_not_allowed(error):
        logger.warning(f"405 Method Not Allowed: {request.method} {request.url}")
        return _error_response(405, "方法不允许", "请求方法有误")

    @app.errorhandler(500)
    def internal_error(error):
        logger.error(f"500 Internal Error: {request.url}", exc_info=True)
        db.session.rollback()
        return _error_response(500, "服务器内部错误", "服务器开小差了，请稍后重试")


def _register_access_log(app):
    @app.before_request
    def log_request_info():
        path = request.path or ''
        if path.startswith(_LOG_SILENT_PREFIXES):
            return
        if path.rsplit('.', 1)[-1].lower() in _LOG_SILENT_SUFFIXES:
            return
        access_logger.info(f"{request.method} {request.url} - IP: {request.remote_addr} - User: {_request_user_label()}")


def _register_uploads(app):
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)

    @app.route('/uploads/<path:filename>')
    def uploaded_file(filename):
        # 文件名均为服务端生成的 UUID（不可枚举），且扩展白名单仅限图片/视频；
        # 加 nosniff 防止浏览器将文件嗅探为可执行/HTML 内容
        resp = send_from_directory(UPLOAD_FOLDER, filename)
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        return resp


def _resolve_frontend_dist():
    """dist 目录解析顺序（与原 app.py 一致）：
    1. Config.FRONTEND_DIST 显式覆盖（环境变量）
    2. frozen 模式：_MEIPASS/frontend/dist 或 APP_DIR/frontend/dist
    3. 开发模式：项目根的 frontend/dist
    """
    if Config.FRONTEND_DIST:
        # 环境变量显式指定了 dist 路径
        return Config.FRONTEND_DIST
    if getattr(sys, 'frozen', False):
        _bundle_candidates = [
            os.path.join(getattr(sys, '_MEIPASS', ''), 'frontend', 'dist'),
            os.path.join(Config.APP_DIR, 'frontend', 'dist'),
        ]
        # 找到第一个含 index.html 的候选；都没有就用 _MEIPASS 里的那个（会走到"前端未构建"占位）
        return next((p for p in _bundle_candidates if os.path.isfile(os.path.join(p, 'index.html'))),
                    _bundle_candidates[0])
    return os.path.join(_ROOT, 'frontend', 'dist')


def _register_spa(app):
    """Vue3 SPA 托管（frontend/dist 构建产物）。

    开发时页面由 Vite(5173) 提供并代理 /api 到本服务；生产/单文件部署时 Flask 直接
    托管 dist：/assets/* 为带哈希的长缓存资源，其余 GET 浏览器路径统一回退
    index.html，由 vue-router 接管（支持深层路由刷新/分享链接直达）。
    启用条件：Config.ENABLE_SPA_HOSTING = true（默认），前端独立部署到 CDN/Nginx 时设为 false。
    """
    global _spa_index_response
    if not Config.ENABLE_SPA_HOSTING:
        _spa_index_response = None
        return

    frontend_dist = _resolve_frontend_dist()
    app.config['FRONTEND_DIST'] = frontend_dist

    def _spa_index():
        index_path = os.path.join(frontend_dist, 'index.html')
        if os.path.isfile(index_path):
            resp = send_from_directory(frontend_dist, 'index.html')
            # 入口文档禁止长缓存，确保发版后立即拿到最新哈希资源引用
            resp.headers['Cache-Control'] = 'no-cache'
            return resp
        return _SPA_MISSING_HTML, 200, {'Content-Type': 'text/html; charset=utf-8'}

    _spa_index_response = _spa_index

    @app.route('/assets/<path:filename>')
    def spa_assets(filename):
        resp = send_from_directory(os.path.join(frontend_dist, 'assets'), filename)
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return resp

    # SPA 兜底同时注册 GET 和所有不安全方法（POST/PUT/PATCH/DELETE），
    # 这样对 /api/* 等后端前缀的"不存在路径 + 写方法"请求才能进入 spa_entry 内部，
    # 由路径前缀判断 abort(404)；否则 Werkzeug 会在 catch-all 处因为方法不匹配先抛 405，
    # 让真实的 404 语义被遮盖。v7.24.2 起修正。
    _SPA_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

    @app.route('/', defaults={'path': ''}, methods=_SPA_METHODS)
    @app.route('/<path:path>', methods=_SPA_METHODS)
    def spa_entry(path):
        # 后端保留前缀未被各自路由匹配时，不做 SPA 回退
        if path.startswith(('api/', 'socket.io', 'uploads/')):
            abort(404)
        # 带文件后缀的路径不属于前端路由（如 favicon.ico），不回退
        if '.' in path.rsplit('/', 1)[-1]:
            abort(404)
        return _spa_index()


# 保留原 app.py 里的这两个 import 面（部分测试用 IntegrityError 判定收卷竞态口径）
__all__ = ['register_http', 'UPLOAD_FOLDER']

_threading = threading  # noqa: F401  （healthz 原实现顶部即 import threading，保留兼容面）
