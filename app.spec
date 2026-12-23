import sys
import os

sys.setrecursionlimit(5000)

block_cipher = None

# ── 公共三方/域包清单（v8.4 Phase D 起两个入口共用）──
_HIDDEN = [
    # ── Flask 生态 ──
    'flask', 'flask_sqlalchemy', 'flask_migrate', 'flask_bcrypt',
    'flask_cors', 'flask_wtf', 'flask_socketio', 'flask_limiter',
    'sqlalchemy', 'alembic',
    'wtforms', 'email_validator',
    'bcrypt', 'jwt',
    # 上面几个是 v8.5 frozen 实测改的：旧清单里 `pyjwt`/`python_socketio`/
    # `python_dotenv`/`python_docx`/`pillow` 五个名字根本不存在——那是
    # **发行包名**而不是**模块名**，PyInstaller 只能报 `Hidden import ... not
    # found`（不致命但说明这份清单从未被验证过）。已换成真模块名。
    'socketio', 'dotenv', 'docx', 'PIL',
    # ── Werkzeug 栈 ──
    'werkzeug.security', 'werkzeug.serving', 'werkzeug.routing',
    'werkzeug.exceptions', 'werkzeug.middleware',
    'markupsafe', 'jinja2', 'itsdangerous', 'click', 'blinker',
    # ── 网络 & 缓存 ──
    'requests', 'simple_websocket', 'engineio',
    'engineio.async_drivers.threading',
    # 上面那行是 v8.5 frozen 实测补的：engineio 的异步驱动是
    # `importlib.import_module('engineio.async_drivers.' + mode)` 动态取的，
    # 字节码里没有静态边，contrib 也没有 hook-socketio / hook-engineio。不手列
    # 的后果：两个 exe 都起不来，报 `ValueError: Invalid async_mode specified`
    # （engineio/base_server.py 把 ImportError 吞了、只说 mode 不合法），
    # 看堆栈完全猜不到是漏收。
    'redis', 'dotenv',
    # ── 文档 & 多媒体 ──
    'openpyxl', 'docx',
    'pandas', 'numpy',
    'qrcode', 'PIL',
    # v8.6 批④ 导出四格式新增：exporters.py 里 fpdf2 是函数体内延迟 import
    # （PDF 缺字体要如实 500），静态分析扫不到模块名；不手列的后果同 v8.5
    # engineio 驱动那行——exe 里一点导出就炸 ImportError，堆栈还落在请求线程
    # 里。ipynb 侧不收 nbformat：实测全仓零 import，notebook 域是手工拼
    # dict（`nbformat: 4` 只是字段值），列了反而会报 Hidden import not found。
    'fpdf',
    # ── 生产 WSGI ──
    'waitress',
    # ── 业务域包（v8.3 Phase C 起必须手列）──
    # 装配根 app_factory/registry.py 改成 `importlib.import_module(变量)` 遍历
    # 各域 BLUEPRINTS，静态分析看不出要 import 谁（v8.2 前 app.py 是 27 行
    # `from api.xxx import ...`，PyInstaller 能自己顺着拖进来）。漏了它们，
    # exe 启动会在 collect_blueprints() 抛 RuntimeError。
    'api', 'api.learning', 'api.community', 'competition', 'bounty', 'dsci',
    'homework.routes', 'notebook',
    # v8.6 批① agent 域：同靠 registry 动态 import，静态分析看不见；子模块
    # 逐个列名作保险（store 对 ai_service 是函数内延迟 import，Analysis 能
    # 顺着 AST 扫到，但 v8.5 的教训是 frozen 只验一次、不验等于没装）。
    'agent', 'agent.models', 'agent.store', 'agent.routes',
    'agent.context', 'agent.engine', 'agent.exporters',
    # v8.6 升级批：画像 / 只读工具 / 多步循环三个新子模块同样靠函数内延迟
    # import 或动态取用，静态分析不可靠，逐个列名
    'agent.memory', 'agent.tools', 'agent.session',
    # 升级批②：字体两条链与公式落字（导出时才 import，同样显式列名）
    'agent.fonts', 'agent.formula',
    # ai_service 单独列名：v8.5 批次② 的公开面是 PEP 562 `__getattr__` 惰性
    # 转发（名字不在包命名空间里留副本），子模块靠 `__init__.py` 顶层那四条
    # 静态 import 拖进来；手列一层是给打包器留保险，不赌它对 `__getattr__`
    # 里 `sub.__dict__[name]` 这类取值的推断。
    'ai_service', 'ai_service.client', 'ai_service.gate', 'ai_service.services',
    'ai_service.material_queue',
]

# ── 中文字体随包（v8.6 升级批）──
# PDF 导出的字体以前只在系统目录里找（Windows 黑体 / Linux 文泉驿），精简镜像
# 里一个都没有就直接 500。仓库放了 `assets/fonts/` 时随包打进去，运行期由
# `exporters._font_candidates()` 优先从 `sys._MEIPASS/assets/fonts` 取。
# 目录不存在就跳过（PyInstaller 对缺失的 datas 源会直接报错退出）。
_FONT_DIR = os.path.join('assets', 'fonts')
_FONT_DATAS = [(_FONT_DIR, os.path.join('assets', 'fonts'))] \
    if os.path.isdir(_FONT_DIR) else []

a = Analysis(
    ['app.py'],
    pathex=[os.path.abspath('.')],
    binaries=[],
    datas=[
        # Vue3 SPA 构建产物（Flask 生产模式直接托管）
        ('frontend/dist', 'frontend/dist'),
        # Alembic 迁移目录：运行时 flask_migrate.upgrade() 会扫描
        # migrations/versions/ 下的所有 .py，必须打包进去
        ('migrations', 'migrations'),
    ] + _FONT_DATAS,
    hiddenimports=_HIDDEN,
    hookspath=['scripts/pyinstaller_hooks'],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# ── 第二个进程入口：无 HTTP 的后台 worker（v8.4 Phase D 交付）──
# 独立 Analysis 而不是把 worker.py 塞进上面那份的 scripts：PyInstaller 一个
# Analysis 只出一个 EXE，两个入口必须两份。worker 不托管 SPA、不跑迁移，故
# datas 只留 migrations（万一运维在 worker 里手敲 upgrade 也不至于裸奔），
# hiddenimports 里那批蓝图域包对它无害（build_app 之后 init_runtime 会拉起
# 通知/镜像等 infra，这些包本来就在依赖链上）。
aw = Analysis(
    ['worker.py'],
    pathex=[os.path.abspath('.')],
    binaries=[],
    datas=[
        ('migrations', 'migrations'),
    ],
    hiddenimports=_HIDDEN,
    hookspath=['scripts/pyinstaller_hooks'],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
pzw = PYZ(aw.pure, aw.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='exam_system',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# worker 产物：`exam_worker.exe [kind] [--with-ops-ticks]`，与 Web 进程共用
# instance/ 与镜像库；不监听任何端口
exew = EXE(
    pzw,
    aw.scripts,
    aw.binaries,
    aw.zipfiles,
    aw.datas,
    [],
    name='exam_worker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)