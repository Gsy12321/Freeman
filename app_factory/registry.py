# -*- coding: utf-8 -*-
"""装配第三步：按域注册表挂路由（v8.3 Phase C 蓝图注册表化）。

原 `app.py` 用 27 行 `from api.xxx_routes import api_xxx_bp` + 一个 27 元素硬编码
列表装配——装配根因此 deep import 了每个域包的内部文件，域内改名/再分组就会牵连
装配根，Phase D 想「worker 进程不挂 HTTP 路由」也无从下手。

现在装配根只认识**域包公开面**：每个域在自己的 `__init__.py` 里导出 `BLUEPRINTS`，
本模块遍历这些包逐个注册。新增/下线一个域只动 `BLUEPRINT_PACKAGES` 一行。
"""
import importlib

# 域包 -> 该域导出的 BLUEPRINTS 列表。顺序即注册顺序（Flask 路由匹配与注册顺序无关，
# 但保持与 v8.2 前的硬编码顺序一致，便于 URL 表逐行对账）。
BLUEPRINT_PACKAGES = (
    'api',               # 15：考试主干 + 无宿主域可并的 stats/config（批次⑥前留守）
    'api.learning',      #  1：自主学习（191 端点）
    'competition',       #  5：赛事/对战/积分/战队
    'bounty',            #  1：征集悬赏
    'dsci',              #  1：数据科学赛道
    'homework.routes',   #  1：作业练习（75 端点）
    'api.community',     #  1：社区中心（68 端点）
    'notebook',          #  2：代码笔记本 + 报错标红
    'agent',             #  1：全民 Agent（v8.6，暂存区/配备）
)


def collect_blueprints():
    """读各域公开面，返回 (蓝图对象列表, {域名: 数量})。

    任何域包没导出 BLUEPRINTS 都在这里当场炸——比「路由静默少一个域」好得多。

    一个只有打包时才会撞上的代价：`importlib.import_module(变量)` 静态分析看不出
    要 import 谁，而 v8.2 前的 `app.py` 是真真切切 27 行 `from api.xxx import ...`，
    PyInstaller 能顺着拖进全部业务域。所以 frozen 产物必须同时在 `app.spec` 的
    `hiddenimports` 里列全这张表（否则 exe 起来后这里报 ModuleNotFoundError），
    下面把异常重写成能一眼看出怎么修的文案。
    """
    bps, counts = [], {}
    for pkg in BLUEPRINT_PACKAGES:
        try:
            mod = importlib.import_module(pkg)
        except ImportError as e:
            raise RuntimeError(
                '%s 装配时 import 失败：%s。开发环境通常是域内真断了依赖；'
                'frozen 产物则是 app.spec 的 hiddenimports 漏了这张域包清单'
                % (pkg, e))
        items = getattr(mod, 'BLUEPRINTS', None)
        if items is None:
            raise RuntimeError('%s 未导出 BLUEPRINTS：装配根只认域公开面' % pkg)
        counts[pkg] = len(items)
        bps.extend(items)
    return bps, counts


def register_blueprints(app):
    """把全部域蓝图挂到 /api（CSRF 由 security._smart_csrf_check 统一处理：
    Bearer token 请求自动豁免，其余强制校验）。返回注册的蓝图数。"""
    bps, _ = collect_blueprints()
    for bp in bps:
        app.register_blueprint(bp, url_prefix='/api')
    return len(bps)
