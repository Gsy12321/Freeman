"""作业中心 域包（v8.0 Phase A 由 homework/routes.py 拆出，v8.1 契约收口）。

子域模块 answers, attachments, grading, manage, showcase, social, templates（_misc 装
未被子域引用的历史 helper）；跨子域共享见 _shared。路由在各子域模块被 import 时注册到
homework_bp 这个 Blueprint 上，故本 __init__ 显式拉全子模块。

v8.0 时本文件还兼作 homework/routes.py 的兼容层，把拆前 2,975 行的**全部顶层名**
re-export 出去（117 行）——那等于没有公开面：域内私有 helper 与蓝图同等可见，
改一个 `_apply_groups` 的签名就可能撞翻域外调用点。v8.1 把它收窄为下面的
`__all__`：域外只许 `from homework.routes import homework_bp`，原本走本层的
tests 消费点已改为直引用真实子域模块。
"""
from homework.routes import _misc  # noqa: F401  触发路由注册
from homework.routes import answers  # noqa: F401  触发路由注册
from homework.routes import attachments  # noqa: F401  触发路由注册
from homework.routes import grading  # noqa: F401  触发路由注册
from homework.routes import manage  # noqa: F401  触发路由注册
from homework.routes import showcase  # noqa: F401  触发路由注册
from homework.routes import social  # noqa: F401  触发路由注册
from homework.routes import templates  # noqa: F401  触发路由注册

# ---- 公开面：实测域外消费点只有装配期要的那个蓝图（门禁门 7 钉死）----
from homework.routes._shared import homework_bp

BLUEPRINTS = [homework_bp]    # v8.3 Phase C 蓝图注册表（装配根遍历本表）

__all__ = [
    'homework_bp',    # app.py 装配期注册蓝图
    'BLUEPRINTS',     # v8.3 注册表化：本域路由清单
]
