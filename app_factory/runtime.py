# -*- coding: utf-8 -*-
"""装配第二步：运行期基础设施（缓存/限流/加密/实时推送/ORM 事件）。

必须在业务路由之前跑完：各域路由文件在 import 期的装饰器就要全局 `limiter`
（`utils.security.init_security(app)` 把它从 None 变成真对象），顺序反了就是
`AttributeError: 'NoneType' object has no attribute 'limit'`。这条时序原本是
app.py 靠代码物理顺序隐式保证的，现在写成显式的一步（`init_runtime`）。
"""
from config import Config
from database import bcrypt
from utils.logger import logger
from utils.redis_cache import init_redis
from utils.security import init_security


def init_runtime(app):
    """按原有顺序装缓存/限流/加密/实时推送，返回 socketio（未安装则 None）。"""
    # v7.6 便携 Redis：这台机器没装 Redis/Memurai 时，用项目内 tools/redis/ 的 redis-server 顶上
    # （像 tools/mingw64 那样随项目拷走）。必须跑在 init_redis() 之前：它可能改掉生效的
    # host/port，而 redis_cache 与 init_security 读的都是 Config 类属性，顺序反了就连旧端口。
    # 整段包在 try 里：这一层永远不许成为服务起不来的理由——找不到二进制/端口被占/进程秒退
    # 都只记一条日志，后续按原有 auto 链降级 fakeredis 或 DB 穿透（与 PG 的拒起策略刻意相反）。
    try:
        from utils.redis_portable import apply_runtime
        apply_runtime(app)
    except Exception as _e:
        logger.warning(f'便携 Redis 探测异常（忽略，按原配置降级）: {_e}')

    init_redis()
    try:
        init_security(app)
    except Exception as _e:
        logger.warning(f"init_security 初始化失败: {_e}，继续启动")

    bcrypt.init_app(app)

    socketio = _init_socketio(app)
    _register_events(app)
    return socketio


def _init_socketio(app):
    """Socket.IO（可选加载：未安装 flask-socketio 时自动降级为前端轮询）。"""
    try:
        from flask_socketio import SocketIO
        from competition.socket_events import register_socket_events
        from competition.realtime import init_realtime
    except ImportError:
        print('[SocketIO] 未安装 flask-socketio，实时推送降级为前端轮询')
        return None
    socketio = SocketIO(app, cors_allowed_origins=Config.CORS_ORIGINS,
                        async_mode='threading')
    register_socket_events(socketio)
    init_realtime(socketio)
    print('[SocketIO] 实时推送已启用')
    return socketio


def _register_events(app):
    """把「import 即生效」的隐式副作用显式化到装配期（v8.3 Phase C）。

    `utils.notify_socket` 原先靠 app.py 一行 `import utils.notify_socket` 注册
    Notification 的 ORM 监听（commit 后自动推送到个人房间，覆盖五大模块所有通知
    产生点；无 Socket.IO 时 notify_user 静默降级为轮询）。这种「读代码看不出注册了
    什么」的写法在工厂化后必须收进明面，否则换个入口起服务就会静默丢掉全局通知推送。

    刻意**不放**在这里的：`sqlite_mirror.register_events()`——它属于启动装配
    （`bootstrap_app`），受 `_boot_done` 幂等门控制，而测试正是靠「import app 但不
    bootstrap」来跳过镜像链路，挪进来等于改了 40+ 个测试文件的隔离口径。
    """
    import utils.notify_socket  # noqa: F401  （模块内完成 @event.listens_for 注册）
    app.config.setdefault('NOTIFY_SOCKET_REGISTERED', True)
