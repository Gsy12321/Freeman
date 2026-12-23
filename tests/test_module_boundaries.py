# -*- coding: utf-8 -*-
"""v8.0 模块边界门禁：拆完之后防止耦合复发（v8.1 加两道契约门）。

对应《模块化架构调整方案.md》第 2A 章 A3——把「以后对模块单一把控、改动不牵连
整体」翻译成可执行断言，而不是文档承诺：

1. 三个巨文件域（learning 9644 / community 3273 / homework 2975 行）已包化，
   公开面在 `__init__.py`、跨子域共享集中在 `_shared.py`；
2. 包 `__init__.py` 只做「拉子模块触发路由注册 + 声明公开面」，不许夹带任何
   逻辑或路由；
3. 端点数量钉死，防止搬移过程中丢路由或重复注册；
4. 包外 deep import 必须为 0：外部只许用域公开面，子域 rearrange 不该牵连别人；
5. 业务包内单文件行数封顶，防止「拆完又长回 9k 行」。

v8.1 契约收口追加两道（拆包只解决了「文件在哪」，没解决「谁能碰什么」）：

6. 旧 import 路径**零消费者且已物理退役**：全仓（含 tests）都不许再
   `from api.learning_routes` / `api.community_routes` 取名字，两个 shim 已在
   Phase B 整文件删除，本门同时钉住「不得为了省事把旧路径加回来」；
7. 域公开面白名单：外部 `from api.learning import X` 的 X 必须在域 `__init__.py`
   的 `__all__` 里，且该名字得在域内真有个出处——防止 `__all__` 写成空头承诺。
   v8.0 时 `__all__` 一个都没有，公开面只拉子模块触发路由注册，跨域调用全走
   shim 的全量 re-export，等于「包化了但没有任何契约」。

v8.1 A2 消层倒置再加两道：

8. `utils/scheduler` 改任务注册制后零业务 import，调度器不得再认识任何业务域；
9. 层倒置棘轮：底层（utils/database/ai_service）反向 import 业务域的总数只降不升。

v8.2 Phase B 目录域化再加三道：

10. `database/models.py`（2,467 行）已拆成域包，旧单文件不得复活；
11. 聚合面完整：全仓（含 tests）从 `database.models` 取的名字必须在其 `__all__` 里
    ——拿不到名字就是错路径，这道门当场能拦住盘点时抓到的 `PkBattle` 真缺陷；
12. `notebook/` 小域成立（路由 + 执行层同域）并进入公开面契约，旧路径由门 6 钉住退役；
13. 各域出向依赖钉死在白名单（本轮实测快照 = 上限）：新挂一条跨域边必须先过明面决策。

v8.3 Phase C 应用工厂化再加两道（拆文件不等于拆装配：只要 `import app` 还会建整站，
「只起一个数据层 worker」就永远做不到）：

14. 蓝图注册表是唯一装配来源：八张 `BLUEPRINTS` 齐备且合计 27（实测快照），除
    `app_factory/registry.py` 外生产侧不得再自己 `register_blueprint`，`app.py` 必须
    是调 `create_app()` 的薄壳，`create_app` 内四步顺序不得被重排；
15. `import app` 的生产侧消费者归零（v8.2 实测 5 个运维脚本，本版收口到 0）。

v8.4 Phase D 进程边界再加两道（工厂化只解决「能按需装配」，真正吃到红利的是拆出
独立后台进程——而进程边界一旦立起来，最容易烂掉的是「两处各有一份清单」）：

16. `worker.py` 是**无 HTTP 的后台进程入口**：静态只许调 `build_app` + `init_runtime`，
    出现 `create_app` / `register_blueprints` / `register_http` 即红；并且当场装配一次
    实测它的 `url_map` 没有任何 `/api/*`、`blueprints` 为空——「没有 HTTP」是事实不是文案；
17. 后台任务清单**只此一份**（`app_factory/tasks.py::task_sources`）：11 个 tick 的名字
    与顺序钉死，`app.py` 不得再出现 tick 名或自己 `register_task`，`app_factory/` 里除
    `tasks.py` 外不得认识任何 tick 业务域——防的是「Web 侧加了任务、worker 侧漏了」
    这种静默半装配，同时实测 worker 的运维 tick 裁剪口径真能落地。

v8.5 批次② 把最后一个「裸命名空间包」也拉进契约再加一道（ai_service 此前**连
`__init__.py` 都没有**，域外 16 个生产文件 42 处直接 `from ai_service.services import X`，
是全部域里公开面最薄的一个）：

18. 跨域取公开面**只许取名字，不许取子模块对象**：`from ai_service import
    material_queue as mq` 这类写法当场能拿到域内任意私有名（本轮实测那处就点了
    `mq.enqueue/mq.wake/mq.PENDING`），名字级 `__all__` 契约直接被穿透。门 5 只禁
    `from ai_service.<子模块> import`，禁不到这种「从包名拿模块再点」的绕道。

19. 公开面必须是**活转发**：`__init__.py` 里 `from .x import name` 写的是 import 期的
    值副本，而 tests 的 `monkeypatch.setattr(svc, 'name', fake)` 只改子模块——两边
    分家后打桩不当场报错，而是绕开替身真打一次线上 AI（本轮回归实收）。所以
    活转发域不得在包命名空间留值副本，且塞哨兵进子模块后走包属性必须取到哨兵。

    本批同时把 ai_service 纳入既有的门 1/3/5/8/13（`SMALL_DOMAINS`/`_PKG_ROOT`），
    不新设第二套机制。**层倒置那 6 处（services -> api.learning_engine/exam_engine、
    oj.services/queue/adapters）本轮未消**，仍由门 10 的棘轮压住上限。

口径边界（如实说明）：本门只钉**生产侧**（api/homework/competition/bounty/dsci/
oj/ledger/utils/scripts + app.py + worker.py；v8.3 起含装配工厂 app_factory/）；tests/ 可以为了
模属性隔离/挂挂深入子域，因为测试必须能挠到内部才能测细。database/models.py
（2453 行）本轮未拆，属 Phase B 目标，所以巨文件扫描不含它。

基线数字均来自 v8.0 拆包当轮实测（见更新日志 v8.0 条目），改动这些数字必须是
有意决策并在更新日志里说明。

v8.6 批① 把 agent 域纳入门 1(小域面)/2/3/5/8/13/14/18：蓝图 27→28、端点 10、
出向白名单三条。批② context/engine 入域（子模块 3→5、端点 10→12）**零新增
出向边**：上下文只读 database 模型不自造第二套衰减算法，AI 编排只走
ai_service 公开面且必须函数级延迟 import（顶层 import 会冻结活转发快照，
v8.5 事故变体，见 agent/engine.py docstring）。批③ 只在 engine.py 内加生成
编排 + 一条 /agent/generate 端点（端点 12→13，子模块仍 5），出向边不变。
批④ exporters 入域（子模块 5→6、端点 13→17），按预案明面新增**唯一一条
agent→notebook 出向边**：ipynb 导出复用 notebook 域公开面
`notebook_to_ipynb`（v6.9 手写 nbformat 映射），不在本域复刻第二套。
注意 agent 公开面是**静态
re-export** 而非活转发，故不进
`_LIVE_FACE_DOMAINS`：门 14 要求 BLUEPRINTS 元素名在本包 `__init__.py` 有显式
import（必然留值副本），与门 19 对同一域互斥——将来若要转活转发，先给门 14
加「活转发域免显式 import」口径，理由详见 agent/__init__.py docstring。
v8.6 批⑥ 新增门 20「Agent 产物必经暂存区入库」：拍板② 的「先暂存再入库」
此前只靠批③④ 行为用例守产品结果，本门把它升格为结构约束——agent 域内
`StudyMaterial` 的 import 与构造只许住在 `store.py::import_to_material`，
生成侧（engine.py）不得引用入库刀，公开面不得导出资料表名。
"""
import ast
import glob
import io
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 域包 -> 旧 import 路径文件（Phase B 目录域化：两个 shim 已整文件删除；
# homework 的旧文件与包同名，v8.0 已把兼容层并入 __init__.py，故三域统一 None）
DOMAINS = {
    'api/learning': None,
    'api/community': None,
    'homework/routes': None,
}
# v8.2 Phase B 新建小域（2.3 批次①）：路由 + 引擎同域，公开面契约与大域同等生效，
# 但不要求 `_shared.py`（域小、没有跨子域共享层）
# v8.5 批次② 补上 ai_service：它不是「路由+引擎」域而是底层服务域，此前连
# `__init__.py` 都没有（命名空间包），契约等于不存在；现在与大域同口径，
# 四个子模块刚好满足 min_subs=4
SMALL_DOMAINS = {'notebook': 4, 'ai_service': 4, 'agent': 16}
# v8.6 批① 新建 agent 域：models/store/routes 三子模块先入契约；
# 批② context/engine 入域，min_subs 同步 3→5；批④ exporters 入域 5→6；
# 升级批 memory/tools/session 入域 6→9；升级批② fonts/formula 入域 9→11；
# v8.9 关系/共享/同步批：portable/share/sync/quiz 入域 11→15
# v8.1 契约期实测零消费者、Phase B 删除的旧路径，门 6 钉住不得复活
_LEGACY_DEAD = ('api/learning_routes.py', 'api/community_routes.py',
                'api/notebook_routes.py', 'api/lint_routes.py',
                'utils/kernel.py', 'utils/kernel_ipython.py', 'utils/ipynb.py',
                'utils/cell_runner.py', 'utils/_notebook_kernel.py',
                'utils/community_bridge.py')
# v8.0 拆包实测端点数（`.route(` 装饰器），源文件与包内逐一对账相等
# notebook 19 = 原 api/notebook_routes.py 18 + 原 api/lint_routes.py 1（v8.2 并域）
# agent 25 = 批①10+批②2+批③1+批④导出4+补丁四 attach/mm 2+升级批 conversations 5
#            + chat/stream 1
# v8.9 关系/共享/同步批：+12（默认 1、导入导出 4、共享 6、同步 1）= 37
# v8.10 治理批：+3（恢复 1、我分享过的 1、撤回 1）= 40
# v8.14 建议闭环批：+2（feedback、adopt）= 42
# v8.15 对话体验批：+1（conversations/<id>/truncate）= 43
# v8.16 记忆治理批：+4（GET/POST memories、PATCH/DELETE memories/<id>）= 47
# v8.17 生成异步化批：+3（generate/jobs 受理、进度、取消）= 50；子模块 +1（queue.py）
# v8.18 学习资料收口：api/learning -4（下线旧 /learning/resources GET/POST + /<id> PUT/DELETE）= 187
ROUTE_PIN = {'api/learning': 187, 'api/community': 68, 'homework/routes': 75,
             'notebook': 19, 'agent': 50}
# 允许 deep import 的位置：包自身目录内部
_ALLOWED = tuple(DOMAINS) + tuple(SMALL_DOMAINS)
# 扫描面：生产侧全部（tests 允许深入子域做属性隔离，不入本门）
# v8.2 Phase B 起补上 database/ai_service/notebook：models 拆包后的行数封顶、聚合面
# 完整性与 ai_service 的契约引用都需要被扫到
# v8.3 Phase C 起补上 app_factory：装配工厂是新的生产侧，同样受本门管辖
# v8.4 Phase D 起补上 worker.py：第二个进程入口，同样不许 deep import / 自己挂蓝图 / import app
_SCAN_DIRS = ('api', 'homework', 'competition', 'bounty', 'dsci', 'oj', 'ledger',
              'utils', 'scripts', 'database', 'ai_service', 'notebook', 'app_factory',
              'agent')
_SCAN_FILES = ('app.py', 'config.py', 'worker.py')
# 域包公开面（进这一层不算 deep import）
# v8.5 批次② 起 ai_service 也在列：之前它没有 `__init__.py`，所以下面这个前缀根本
# 无处可写，现在 `from ai_service import X` 才是唯一合法形式
_PKG_ROOT = ('api.learning', 'api.community', 'homework.routes', 'notebook', 'ai_service',
             'agent')
# v8.0 实测业务包内最大单文件是 homework/services.py 1647 行，留 350 行余量
_FILE_CEILING = 2000
# v8.2 实测层倒置当前 8 处（v8.1 基线 11，scheduler 的 7 处靠注册制消掉）：
#   ai_service/services -> api.learning_engine(×2)/exam_engine、oj.services/queue/adapters（6）
#   utils/notify_socket -> api.notification_routes / competition.realtime（2）
# 前者要消得把出题/判分里的引擎调用从 services 挖回业务侧（行为搬迁，v8.5 批次②
# 只做了公开面收口，没动这 6 处）；后者属 notify 下沉。每消一处就调低这里。
# 历史口径说明：v8.1 这里还统计 `utils/kernel.py`/`utils/cell_runner.py` -> oj 共 3 处，
# v8.2 门 12 把执行层归位成 notebook 域后它们不再是「底层→业务」倒置（变成
# 域→域平级引用）——这是口径变化不是代码变干净，接住它们的是门 13 的出向白名单。
_INVERSION_CEILING = 8


def _read(rel):
    with io.open(os.path.join(ROOT, rel), encoding='utf-8', errors='ignore') as f:
        return f.read()


def _py_files():
    out = list(_SCAN_FILES)
    for d in _SCAN_DIRS:
        for p in glob.glob(os.path.join(ROOT, d, '**', '*.py'), recursive=True):
            if '__pycache__' in p:
                continue
            out.append(os.path.relpath(p, ROOT).replace('\\', '/'))
    return out


def _own_domain(rel):
    """rel 自己住在哪个域包里（返回模块前缀），不在任何域包内返回 None。

    v8.5 批次② 以前的门 5/8/18 直接拿「引用方文件在某个域目录里」当豁免条件，
    等于宣布「域包内的文件想怎么伸进别的域都行」——本轮实测的 42 处 ai_service
    deep import 几乎全住在 api/learning/ 下，就是这么漏网的。正确的豁免只能
    是「同域自引用」：改自己域的内部结构不该被拦，伸进**另一个**域必须被拦。
    """
    for d in _ALLOWED:
        if rel.startswith(d + '/'):
            return d.replace('/', '.')
    return None


def test_domain_packages_are_packed():
    """三个巨文件域都已包化，且公开面/共享层齐备、子域成规模。"""
    for pkg in DOMAINS:
        assert os.path.isfile(os.path.join(ROOT, pkg, '__init__.py')), '%s 缺 __init__' % pkg
        assert os.path.isfile(os.path.join(ROOT, pkg, '_shared.py')), '%s 缺 _shared 共享层' % pkg
        subs = [f for f in glob.glob(os.path.join(ROOT, pkg, '*.py'))
                if os.path.basename(f) not in ('__init__.py', '_shared.py')]
        assert len(subs) >= 5, '%s 子域文件只有 %d 个，拆分未生效' % (pkg, len(subs))


def test_small_domain_packages_are_packed():
    """v8.2 新建小域（批次①）：包 + 公开面 + 子域成规模，不要求 _shared。"""
    for pkg, min_subs in SMALL_DOMAINS.items():
        assert os.path.isdir(os.path.join(ROOT, pkg)), '%s/ 域包不存在' % pkg
        subs = [f for f in glob.glob(os.path.join(ROOT, pkg, '*.py'))
                if os.path.basename(f) != '__init__.py']
        assert len(subs) >= min_subs, '%s 子模块只 %d 个，域化未生效' % (pkg, len(subs))


def test_package_inits_carry_no_logic():
    """包 `__init__.py` 只剩公开面：顶层不得出现 def/class/路由，逻辑必须在子域里。

    放行的赋值只有 `__all__` 与 `BLUEPRINTS`：前者是公开面声明，后者是 v8.3 蓝图
    注册表（元素全是本文件 import 进来的蓝图对象名），两者都只携带元数据、
    不执行任何行为，恰恰是契约的载体。
    v8.5 批次② 另放行**一个名为 `__getattr__` 的函数**（PEP 562 惰性转发）：公开面
    若写成 `from .x import name` 的静态快照，tests 打桩 `monkeypatch.setattr(svc,
    'name', fake)` 就会与生产侧读的包属性分家、悄悄打空（本轮回归真有一条 AI 用例
    因此绕开替身打了线上接口）。转发函数只做名字查表、不含业务，且必须与
    `__all__` 配套，所以按函数名精确放行而不是放行所有 def。
    """
    for pkg in list(DOMAINS) + list(SMALL_DOMAINS):
        rel = pkg + '/__init__.py'
        tree = ast.parse(_read(rel), filename=rel)
        bad = []
        for nd in tree.body:
            if isinstance(nd, (ast.Import, ast.ImportFrom, ast.Expr)):
                continue
            if isinstance(nd, ast.Assign) and \
                    all(getattr(t, 'id', '') in ('__all__', 'BLUEPRINTS')
                        for t in nd.targets):
                continue                            # 公开面/注册表声明，不算逻辑
            if isinstance(nd, ast.FunctionDef) and nd.name == '__getattr__':
                continue                            # 公开面惰性转发，只查表不做业务
            bad.append(type(nd).__name__)
        assert bad == [], '%s 兼容层里出现了逻辑节点：%s' % (rel, bad)
        assert '.route(' not in _read(rel), '%s 里不该再有路由装饰器' % rel


def test_route_counts_pinned():
    """端点数钉死：搬移不得丢路由，也不得重复挂。"""
    for pkg, pin in ROUTE_PIN.items():
        n = sum(_read(os.path.relpath(f, ROOT).replace('\\', '/')).count('.route(')
                for f in glob.glob(os.path.join(ROOT, pkg, '*.py')))
        assert n == pin, '%s 端点数 %d != 基线 %d，路由搬移有增删' % (pkg, n, pin)


def test_no_deep_import_outside_domain():
    """生产侧只许走域公开面：`from api.learning.<子域> import ...` 一律红。

    子域内部重命名/再分组是域内私事，一旦有外部引用就被钉在原地，
    「单一把控」当场失效——所以这里 0 命中才算合格。
    豁免只两处：真·同域自引用（v8.5 修正，不再是「文件住在某域里就免检」）、
    以及进域公开面的 `from <域包> import X`。
    """
    hits = []
    for rel in _py_files():
        own = _own_domain(rel)
        for i, line in enumerate(_read(rel).splitlines(), 1):
            s = line.strip()
            if not (s.startswith('from ') or s.startswith('import ')):
                continue
            mod = s.split()[1]
            if any(mod == p for p in _PKG_ROOT):
                continue                      # 域公开面，合规
            if any(mod.startswith(p + '.') for p in _PKG_ROOT):
                if own and (mod == own or mod.startswith(own + '.')):
                    continue                  # 同域自引用，域内私事
                hits.append('%s:%d %s' % (rel, i, s[:90]))
    assert hits == [], '生产侧新增跨域 deep import，请改走域公开面：\n' + '\n'.join(hits)


def test_no_monster_files():
    """业务包内不得再出现 2000 行以上的单文件。"""
    monsters = []
    for pkg in _SCAN_DIRS:
        for f in glob.glob(os.path.join(ROOT, pkg, '**', '*.py'), recursive=True):
            if '__pycache__' in f:
                continue
            n = len(io.open(f, encoding='utf-8', errors='ignore').read().splitlines())
            if n > _FILE_CEILING:
                rel = os.path.relpath(f, ROOT).replace('\\', '/')
                if rel not in _ALLOWED:
                    monsters.append('%s(%d 行)' % (rel, n))
    assert monsters == [], '以下文件超过 %d 行上限：%s' % (_FILE_CEILING, monsters)


# ---- v8.1 契约门：公开面才是「单一把控」的抓手 ----

_LEGACY = ('api.learning_routes', 'api.community_routes', 'api.notebook_routes',
           'api.lint_routes',
           'utils.kernel', 'utils.kernel_ipython', 'utils.ipynb', 'utils.cell_runner',
           'utils.community_bridge')


def _all_scan(rel):
    """扫一个文件里的 import 节点（含函数体内的延迟 import）。"""
    return ast.walk(ast.parse(_read(rel), filename=rel))


def _declared_face():
    """{包模块名: __all__ 集合}，并校验每个名字在域内确有出处。"""
    face = {}
    for pkg in list(DOMAINS) + list(SMALL_DOMAINS):
        mod = pkg.replace('/', '.')
        tree = ast.parse(_read(pkg + '/__init__.py'), filename=pkg + '/__init__.py')
        names = None
        for nd in tree.body:
            if isinstance(nd, ast.Assign) and \
                    any(getattr(t, 'id', '') == '__all__' for t in nd.targets):
                names = {e.value for e in nd.value.elts if isinstance(e, ast.Constant)}
        assert names is not None, '%s 没声明 __all__，公开面等于不存在' % pkg
        # 出处校验：名字必须定义在本包某个子模块里（静态可查，不依赖 import）
        provided = set()
        for f in glob.glob(os.path.join(ROOT, pkg, '*.py')):
            r = os.path.relpath(f, ROOT).replace('\\', '/')
            if r.endswith('__init__.py'):
                continue
            for nd in ast.parse(_read(r), filename=r).body:
                if isinstance(nd, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    provided.add(nd.name)
                elif isinstance(nd, ast.ImportFrom):
                    provided.update(a.asname or a.name for a in nd.names if a.name != '*')
                elif isinstance(nd, (ast.Assign, ast.AugAssign)):
                    tg = nd.targets if isinstance(nd, ast.Assign) else [nd.target]
                    provided.update(t.id for t in tg if isinstance(t, ast.Name))
        ghost = sorted(n for n in names if n not in provided
                       # BLUEPRINTS 是 v8.3 注册表名，出处就在 __init__ 自己身上（一组
                       # import 进来的蓝图对象），故单独放行；其余名字仍必须在子模块里有定义
                       and not (n == 'BLUEPRINTS'
                                and any(isinstance(nd, ast.Assign)
                                        and any(getattr(t, 'id', '') == 'BLUEPRINTS'
                                                for t in nd.targets)
                                        for nd in tree.body)))
        assert ghost == [], '%s 的 __all__ 里这些名字域内无出处：%s' % (pkg, ghost)
        face[mod] = names
    return face


def test_legacy_paths_retired_and_unconsumed():
    """旧 import 路径已整文件删除且零消费者：不得有人把后门加回来。"""
    for rel in _LEGACY_DEAD:
        assert not os.path.exists(os.path.join(ROOT, rel)), \
            '%s 已在 v8.1 实测零消费者、Phase B 删除，域公开面才是唯一入口' % rel
    hits = []
    files = list(_py_files())
    files += [os.path.relpath(f, ROOT).replace('\\', '/')
              for f in glob.glob(os.path.join(ROOT, 'tests', '*.py'))]
    for rel in files:
        for nd in _all_scan(rel):
            if isinstance(nd, ast.ImportFrom) and (nd.module or '') in _LEGACY:
                hits.append('%s:%d %s' % (rel, nd.lineno, nd.module))
            elif isinstance(nd, ast.Import):
                for a in nd.names:
                    if a.name in _LEGACY:
                        hits.append('%s:%d import %s' % (rel, nd.lineno, a.name))
    assert hits == [], '旧 import 路径仍被引用，请改走域公开面：\n' + '\n'.join(hits)


def test_outside_only_uses_declared_face():
    """生产侧跨域取名字，只允许命中该域 `__all__` 声明的公开面。"""
    face = _declared_face()
    hits = []
    for rel in _py_files():
        own = _own_domain(rel)
        for nd in _all_scan(rel):
            if not isinstance(nd, ast.ImportFrom) or nd.module not in face:
                continue
            if own and (nd.module == own or nd.module.startswith(own + '.')):
                continue                             # 同域自引用不管（v8.5 修正）
            for a in nd.names:
                if a.name != '*' and a.name not in face[nd.module]:
                    hits.append('%s:%d %s 不在 %s 的 __all__ 里'
                                % (rel, nd.lineno, a.name, nd.module))
    assert hits == [], '跨域引用了未声明为公开面的名字：\n' + '\n'.join(hits)


# ---- v8.1 A2 层倒置门：底层不得知道业务域 ----

# 底层目录（基础设施/数据/AI），它们 import 下面这些业务域就是倒置
_BOTTOM = ('utils/', 'database/', 'ai_service/')
_BUSINESS_ROOT = ('app', 'api', 'competition', 'homework', 'bounty', 'dsci', 'ledger', 'oj')


def _inversions():
    hits = []
    for rel in _py_files():
        if not rel.startswith(_BOTTOM):
            continue
        for nd in _all_scan(rel):
            mods = []
            if isinstance(nd, ast.ImportFrom) and nd.module:
                mods.append(nd.module)
            elif isinstance(nd, ast.Import):
                mods.extend(a.name for a in nd.names)
            for m in mods:
                if m.split('.')[0] in _BUSINESS_ROOT:
                    hits.append('%s:%d -> %s' % (rel, nd.lineno, m))
    return hits


def test_scheduler_is_business_free():
    """调度器已改注册制（A2）：utils/scheduler 不得再 import 任何业务域。

    这条是「单一把控」的前提——底层模块一旦认识上层业务，改个 tick 函数
    就会牵连调度器，也就回不到「只动一个模块」的状态。
    """
    hits = [h for h in _inversions() if h.startswith('utils/scheduler.py')]
    assert hits == [], 'utils/scheduler 重新出现了业务 import，任务应改走 register_task：\n' + '\n'.join(hits)


def test_layer_inversions_do_not_grow():
    """层倒置棘轮：底层反向 import 业务域的总数只许降不许升。

    存量不可能一轮清完，所以这里只钉「不得变多」：每消一处就把
    `_INVERSION_CEILING` 调低，Phase B 引擎归位后应能一路降到 0。
    """
    hits = _inversions()
    assert len(hits) <= _INVERSION_CEILING, \
        '层倒置 %d 处 > 基线 %d 处，当前全量：\n%s' % (
            len(hits), _INVERSION_CEILING, '\n'.join(hits))


# ---- v8.2 Phase B：database/models 域包化 + 聚合公开面 ----

_MODELS_PKG = 'database/models'


def _all_repo_files():
    """生产侧 + tests：数据层聚合面是给全仓用的，不分内外。"""
    files = list(_py_files())
    files += [os.path.relpath(f, ROOT).replace('\\', '/')
              for f in glob.glob(os.path.join(ROOT, 'tests', '*.py'))]
    return files


def test_models_split_into_domain_package():
    """models 已从 2,467 行单文件拆成域包，旧单文件不得复活（包与模块同名不能共存）。"""
    assert not os.path.exists(os.path.join(ROOT, 'database', 'models.py')), \
        'database/models.py 已拆为包，同名模块不得再加回来'
    subs = [f for f in glob.glob(os.path.join(ROOT, _MODELS_PKG, '*.py'))
            if os.path.basename(f) != '__init__.py']
    assert len(subs) >= 10, 'database/models/ 只 %d 个子模块，拆包未生效' % len(subs)


def test_models_aggregate_face_covers_all_imports():
    """全仓从 `database.models` 取的名字，必须都在聚合 `__init__` 的 `__all__` 里。

    数据层是全项目最大的依赖面（实测 289 处 import），拆包后只靠「名字还在」不够，
    这道门把口径定在声明上：拿不到名字就是错路径。v8.2 盘点时就是这条口径抓出
    `competition/socket_events.py` 一直 `from database.models import PkBattle`（真实
    住在 competition/models.py），join_battle 事件每次 emit 都 ImportError。
    """
    tree = ast.parse(_read(_MODELS_PKG + '/__init__.py'), filename=_MODELS_PKG + '/__init__.py')
    declared = set()
    for nd in tree.body:
        if isinstance(nd, ast.Assign) and \
                any(getattr(t, 'id', '') == '__all__' for t in nd.targets):
            declared = {e.value for e in nd.value.elts if isinstance(e, ast.Constant)}
    assert declared, 'database/models/__init__.py 没声明 __all__，聚合面等于不存在'
    used = set()
    for rel in _all_repo_files():
        if rel.startswith(_MODELS_PKG):
            continue                              # 包内子模块互相引用不算跨面
        for nd in _all_scan(rel):
            if isinstance(nd, ast.ImportFrom) and nd.module == 'database.models':
                used.update(a.name for a in nd.names if a.name != '*')
    missing = sorted(used - declared)
    assert missing == [], \
        '这些名字被当作 database.models 的公开面使用但包里根本没有：%s' % missing


# ---- v8.2 Phase B 门 13：域出向依赖白名单 ----

# 项目自有顶层包（app.py 不列入：它是装配根，天生要认识所有域）
_PROJECT_ROOTS = ('agent', 'ai_service', 'api', 'bounty', 'competition', 'config',
                  'database', 'dsci', 'homework', 'ledger', 'migrations', 'notebook',
                  'oj', 'scripts', 'utils')
# {域目录: (自身 import 前缀, 允许出向到的顶层包, 只扫本层文件)}
# 右边三项全是 v8.2 本轮 AST 实测快照，即「现状 = 上限」：新挂一条跨域边就是红，
# 要改就得在更新日志里说清为什么。粒度到顶层包（不是子模块），是为了搬文件
# 不牵连契约；代价是 `api` 这一类包含了考试主干与子域，子域细粒度由门 4 兼顾。
# 注意：api/learning 与 api/community 仍住在 api/ 下（Phase B 批次④），但已按
# 独立域计，`api.exam_engine` 这类引用算跨域（归入 'api' 允许项，待批次⑥ 收敛）。
_DOMAIN_DEPS = {
    'api': ('api', ('ai_service', 'bounty', 'competition', 'config', 'database',
                    'homework', 'oj', 'utils'), True),
    'api/learning': ('api.learning', ('ai_service', 'api', 'competition', 'database',
                                      'homework', 'oj', 'utils'), False),
    'api/community': ('api.community', ('api', 'database', 'homework', 'utils'), False),
    'homework': ('homework', ('ai_service', 'api', 'competition', 'database', 'ledger',
                              'oj', 'utils'), False),
    'homework/routes': ('homework.routes', ('api', 'database', 'homework', 'utils'), False),
    'competition': ('competition', ('api', 'bounty', 'config', 'database', 'dsci',
                                    'ledger', 'utils'), False),
    'bounty': ('bounty', ('api', 'competition', 'database', 'ledger', 'utils'), False),
    'dsci': ('dsci', ('competition', 'database', 'oj', 'utils'), False),
    'oj': ('oj', ('api', 'config', 'database', 'utils'), False),
    'ledger': ('ledger', ('database', 'utils'), False),
    'ai_service': ('ai_service', ('api', 'config', 'database', 'oj', 'utils'), False),
    'utils': ('utils', ('api', 'competition', 'config', 'database'), False),
    'notebook': ('notebook', ('api', 'config', 'database', 'oj', 'utils'), False),
    # v8.6 批① agent 域：出向实测只有三条（ai_service 取形态真源/对话底座，
    # database 取表，utils 取鉴权与限流）。批④ ipynb 导出落地，notebook 边按
    # 预案明面放行：唯一消费者是 exporters.py 的 `from notebook import
    # notebook_to_ipynb`（复用 v6.9 手写 nbformat 映射，不复刻第二套）。
    # 反向必须为 0（ai_service 绝不 import agent）。
    # v8.9 新增两条出向边，都是「Agent 把产出交出去」而不是反向：
    #   api      ← share.py 调 api.community.sync_to_community 发社区帖（v6.1 起的
    #              跨模块发帖唯一入口，agent 不自己写 community_post）；
    #              sync.py 调 api.exam_draft 建题/建考试草稿。
    #   homework ← sync.py 调 homework.create_homework_draft 建作业草稿。
    # 两条都只走对方公开面/草稿口，且方向单一：api 与 homework 都不 import agent
    # （门 13 只钉白名单，方向由本注释与门 18 的公开面校验共同保证）。
    'agent': ('agent', ('ai_service', 'api', 'database', 'homework', 'notebook',
                        'utils'), False),
    # v8.3 Phase C 装配工厂：静态可见的出向只有运行期基础设施与竞赛实时层；
    # 各业务域走 registry 的 BLUEPRINT_PACKAGES 动态 import（本来就是「装配根天生
    # 要认识所有域」的既定口径，同 app.py 不列入 _PROJECT_ROOTS 的理由），由门 14 钉住
    # v8.4 Phase D 起再放行五个 tick 提供域：任务清单搬进 app_factory/tasks.py 之后，
    # 装配段必须认识它们（否则又得回到「import app 才有清单」）。放宽到域级是这张表
    # 的粒度所限，「只有 tasks.py 这一个文件能认识」由门 17 按文件精确钉住。
    # v8.17 P1-4 增 agent 边：tasks.py 要拉起 Agent 生成作业队列（start/stop/process
    # 三个入口，与 ai_service 讲义队列同口径走域公开面）。
    'app_factory': ('app_factory', ('agent', 'ai_service', 'api', 'bounty',
                                    'competition', 'config', 'database',
                                    'homework', 'oj', 'utils'), False),
}


def _domain_files(pkg, top_only):
    pat = os.path.join(ROOT, pkg, '*.py' if top_only else os.path.join('**', '*.py'))
    out = []
    for f in glob.glob(pat, recursive=bool(not top_only)):
        rel = os.path.relpath(f, ROOT).replace('\\', '/')
        if '__pycache__' in rel:
            continue
        out.append(rel)
    return out


def _imported_modules(rel):
    """一个文件里出现的所有绝对 import 模块名（含函数体内延迟 import）。"""
    mods = []
    for nd in _all_scan(rel):
        if isinstance(nd, ast.ImportFrom):
            if nd.level == 0 and nd.module:
                mods.append(nd.module)
        elif isinstance(nd, ast.Import):
            mods.extend(a.name for a in nd.names)
    return mods


def test_domain_outbound_deps_pinned():
    """每个域能碰哪些其他域，钉在实测快照上；越界即红。

    这是「改动不牵连其他」的反向守卫：前面的门防的是「别人伸进我的内部」，
    本门防的是「我今天多认识一个域」。没这层，域化完三个个月后又能织成成环。
    """
    hits = []
    for pkg, (own, allowed, top_only) in _DOMAIN_DEPS.items():
        for rel in _domain_files(pkg, top_only):
            for m in _imported_modules(rel):
                if m == own or m.startswith(own + '.'):
                    continue                        # 域内自引用
                t = m.split('.')[0]
                if t not in _PROJECT_ROOTS:
                    continue                        # 三方库不在本门管辖
                if t == pkg.replace('/', '.').split('.')[0] and t != 'api':
                    continue
                if t == 'api' and pkg.startswith('api/'):
                    continue                        # api 子域互碰属批次⑥，先归入 'api'
                if t not in allowed:
                    hits.append('%s -> %s（%s 白名单外）' % (rel, m, pkg))
    assert hits == [], '新增跨域依赖边，请先评估并在本门白名单里做明面决策：\n' + '\n'.join(sorted(set(hits)))


# ---- v8.3 Phase C：装配根契约（蓝图注册表 + 单一装配入口 + import app 收口）----

# 九张注册表合计 28 个蓝图，v8.6 批① 实测快照（v8.3 基线 27，agent 域 +1；
# 历史：每改这个数都须同步 /healthz 与 URL 对账，不是改个字面量就能过的）。
_BP_TOTAL = 28
_REGISTRY_PKGS = ('api', 'api/learning', 'api/community', 'competition', 'bounty',
                  'dsci', 'homework/routes', 'notebook', 'agent')


def _face_all(rel):
    """读一个文件的 `__all__` 声明（没写就返回空集）。"""
    for nd in ast.parse(_read(rel), filename=rel).body:
        if isinstance(nd, ast.Assign) and \
                any(getattr(t, 'id', '') == '__all__' for t in nd.targets):
            return {e.value for e in nd.value.elts if isinstance(e, ast.Constant)}
    return set()


def test_blueprint_registry_is_the_only_assembly_source():
    """蓝图只从各域 `BLUEPRINTS` 来，且只有工厂会挂它们。

    旧 `app.py` 顶部是 27 行 `from api.xxx import yyy_bp` + 一张手写列表：加一条
    路由要改装配根，而装配根本体又是一个 `import` 就全跑一遍的模块级副作用。
    现在域自己出表、工厂按表动态取，本门钉住四件事：

    1. 八张域表齐备、元素在本文件确有 import、并进了 `__all__`；
    2. 合计数量钉在 27（丢一张表/多一个蓝图当场变红）；
    3. 除 `app_factory/` 外生产侧不得再出现 `register_blueprint(`；
    4. `app.py` 已是薄壳（无路由/无蓝图清单/必须调 create_app），而
       `create_app` 四步顺序就是契约本身，重排即红。
    """
    total = 0
    for pkg in _REGISTRY_PKGS:
        rel = pkg + '/__init__.py'
        assert os.path.isfile(os.path.join(ROOT, rel)), '%s 缺 __init__，无从挂表' % rel
        tree = ast.parse(_read(rel), filename=rel)
        items, visible = [], set()
        for nd in tree.body:
            if isinstance(nd, ast.ImportFrom):
                visible.update(a.asname or a.name for a in nd.names if a.name != '*')
            elif isinstance(nd, ast.Assign) and \
                    any(getattr(t, 'id', '') == 'BLUEPRINTS' for t in nd.targets):
                items = [e.id for e in nd.value.elts if isinstance(e, ast.Name)]
        assert items, '%s 未声明 BLUEPRINTS 注册表' % rel
        stray = [n for n in items if n not in visible]
        assert stray == [], '%s 的 BLUEPRINTS 里这些名字本包没 import：%s' % (rel, stray)
        assert 'BLUEPRINTS' in _face_all(rel), '%s 的 BLUEPRINTS 未进 __all__' % rel
        total += len(items)
    assert total == _BP_TOTAL, '蓝图注册表合计 %d != 基线 %d' % (total, _BP_TOTAL)

    rogue = [rel for rel in _py_files()
             if not rel.startswith('app_factory/') and 'register_blueprint(' in _read(rel)]
    assert rogue == [], '这些文件自己挂蓝图，装配面不再收口：%s' % rogue

    src = _read('app.py')
    assert '@app.route(' not in src and 'api_bps' not in src, \
        'app.py 里又出现了路由/蓝图清单，装配应留在 app_factory'
    assert 'create_app()' in src, 'app.py 未走工厂装配'

    fn = next(n for n in ast.parse(_read('app_factory/__init__.py'),
                                   filename='app_factory/__init__.py').body
              if isinstance(n, ast.FunctionDef) and n.name == 'create_app')
    order = []
    for nd in fn.body:
        call = getattr(nd, 'value', None)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
            order.append(call.func.id)
    assert order == ['build_app', 'init_runtime', 'register_blueprints', 'register_http'], \
        'create_app 装配顺序被重排（%s）：便携 Redis/limiter/SPA 兜底都有时序硬依赖' % order


def test_production_never_imports_app():
    """`import app` 的生产侧消费者必须为 0：业务/脚本不得反向依赖装配根。

    v8.2 前 scripts/ 有 5 个运维脚本靠 `import app` 触发「注册全部模型 + 装好 config」，
    读一个工具脚本等于装配整站——Phase D 要拆单起 worker 进程时这就是硬墙。现在
    它们改成 `create_app()` 按需装配，本门防的是有人图省事又把 `import app` 加回来。
    tests/ 不在扫描面（它就是要拿装配好的真应用做 HTTP E2E），由 `_py_files()` 天然排除。
    """
    hits = []
    for rel in _py_files():
        if rel == 'app.py':
            continue
        for nd in _all_scan(rel):
            if isinstance(nd, ast.Import) and any(a.name == 'app' for a in nd.names):
                hits.append('%s:%d import app' % (rel, nd.lineno))
            elif isinstance(nd, ast.ImportFrom) and nd.module == 'app':
                hits.append('%s:%d from app import' % (rel, nd.lineno))
    assert hits == [], '生产侧又出现 import app（装配根不该被反向依赖）：\n' + '\n'.join(hits)


# ---- v8.4 Phase D：进程边界（worker 无 HTTP）与任务清单单一来源 ----

# worker 只能拿四步装配的前两步；出现后两步就说明它又变回「另一个整站进程」
_WORKER_HTTP_CALLS = ('create_app', 'register_blueprints', 'register_http')
# 11 项周期任务：v8.4 本轮从 app.py 原样搬入 app_factory/tasks.py 后的实测快照。
# 顺序就是每轮执行顺序（先收过期考试再算依赖成绩），加一项/删一项/调序均为明面决策
_TASK_SNAPSHOT = ('auto_end_expired_exams', 'settle_pending_competitions', 'ensure_seasons',
                  'send_competition_reminders', 'learning_daily_tick', 'bounty_expiry_tick',
                  'homework_expiry_tick', 'homework_series_tick', 'peer_review_deadline_tick',
                  'database_backup_tick', 'sqlite_mirror_tick')
# 运维型 tick（worker 默认裁掉）：整库重刷/备份不可并发，v8.4 多进程实测取证（见更新日志 R6）
_OPS_TICKS = ('database_backup_tick', 'sqlite_mirror_tick')
# worker 装配后的全部 URL：v8.4 实测只剩一条 `/api/csrf-token`，它不是业务路由，而是
# `init_runtime` 里 `init_security` 顺手挂上的 CSRF 取 token 端点（worker docstring 已写明：
# 保留完整运行期不能拆，拆了 bcrypt/limiter/ORM 事件都没了）。本门把它钉成快照：
# 多一条就是有人把 HTTP 侧装配泄进了装配段；worker 进程本身也从不调 WSGI 服务器。
_WORKER_RULES = ('/api/csrf-token',)
# tick 函数的业务出处：app_factory/ 里只许 tasks.py 认识它们（competition 不列入：
# runtime.py 为了 Socket.IO 事件早就认识它，那条边由门 13 钉着）
_TASK_DOMAINS = ('ai_service', 'api', 'bounty', 'homework', 'oj')


def _func_calls(rel):
    """一个文件里出现的全局函数调用名 + 从 app_factory 导入的名字（静态）。"""
    called, imported = set(), set()
    for nd in ast.walk(ast.parse(_read(rel), filename=rel)):
        if isinstance(nd, ast.Call):
            name = getattr(nd.func, 'id', None) or getattr(nd.func, 'attr', None)
            if name:
                called.add(name)
        elif isinstance(nd, ast.ImportFrom) and (nd.module or '').startswith('app_factory'):
            imported.update(a.name for a in nd.names if a.name != '*')
    return called, imported


def test_worker_entry_has_no_http():
    """worker 是「数据层 + 运行期」的后台进程，拿不出任何 HTTP 路由。

    Phase D 的全部价值就在这一条：同一套工厂，一个进程对外服务、一个进程只跑任务。
    光看代码不算验收，所以本门先静态卡住「只装前两步」，再当场 `build_worker_app()`
    实测 `url_map` 里没有 `/api/*`、也没有 healthz/SPA 兜底，`blueprints` 为空。
    """
    rel = 'worker.py'
    assert os.path.isfile(os.path.join(ROOT, rel)), '缺 worker.py，Phase D 进程入口未落地'
    called, imported = _func_calls(rel)
    for name in _WORKER_HTTP_CALLS:
        assert name not in called and name not in imported, \
            'worker.py 用到了 %s：那等于又起一个整站进程，进程边界白拆' % name
    assert 'build_app' in called and 'init_runtime' in called, \
            'worker.py 未走 build_app + init_runtime，装配口径已从 tasks 里漏出'

    import worker
    from app_factory.tasks import QUEUE_KINDS
    assert worker.KIND_CHOICES == QUEUE_KINDS + ('all',), \
        'worker 可接受的进程种类与 tasks.QUEUE_KINDS 已不再同一口径'
    assert tuple(worker.OPS_TICKS) == _OPS_TICKS, \
        'worker 默认裁的运维 tick 与本门快照不一致（多进程行为已变）'

    app = worker.build_worker_app()
    rules = tuple(sorted({r.rule for r in app.url_map.iter_rules()}))
    assert rules == _WORKER_RULES, \
        'worker 进程出现了预期外的 URL：%s（业务路由/healthz/SPA 兜底均属 register_http）' % (rules,)
    assert app.blueprints == {}, 'worker 进程挂了蓝图：%s' % sorted(app.blueprints)
    # 静态兜底：不得起服务器（挂不挂路由是次要的，根本不监听端口才是「无 HTTP」的真定义）
    for no_serve in ('socketio.run(', 'app.run(', 'serve(app'):
        assert no_serve not in _read(rel), \
            'worker.py 出现了 %s：后台进程不该监听端口' % no_serve
    # 但数据层必须在：否则「只装两步」会装出一个连库都连不上的空壳
    assert app.config.get('SQLALCHEMY_DATABASE_URI'), 'worker 装配丢了数据库配置'


def test_background_task_list_has_single_source():
    """「哪些任务在跑」全仓只有一份清单，两个进程入口共用它。

    v8.3 之前这份清单写在 app.py 顶部，想单跑调度器就得 import 整站；Phase D 把它搬
    进 `app_factory/tasks.py` 后，风险换成了「有人在 app.py 或 worker.py 里又列一份」——
    那份不一致不会报错，只会让某个进程静默少跑几个 tick。本门钉四件事并当场跑一次：

    1. 清单快照：11 个 tick 的名字与顺序钉死；
    2. 生产侧 `register_task(` 只出现在 tasks.py（scheduler 侧是定义方）；
    3. app.py 不再出现任何 tick 名，只能调 `start_background_threads(app)`；
    4. app_factory/ 里除 tasks.py 外不得认识 tick 业务域（门 13 只到域级，这里补到文件级）。
    """
    rel = 'app_factory/tasks.py'
    tree = ast.parse(_read(rel), filename=rel)
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'task_sources'),
              None)
    assert fn, 'app_factory/tasks.py 里没有 task_sources，任务清单没有唯一出处'
    names = []
    for nd in fn.body:
        if isinstance(nd, ast.Return) and isinstance(nd.value, ast.Tuple):
            for e in nd.value.elts:
                if isinstance(e, ast.Tuple) and e.elts and isinstance(e.elts[0], ast.Constant):
                    names.append(e.elts[0].value)
    assert tuple(names) == _TASK_SNAPSHOT, \
        '任务清单与本门快照不一致（现在是 %s）：加/删/调序都要在更新日志里说清' % names

    rogue = [r for r in _py_files()
             if r not in (rel, 'utils/scheduler.py') and 'register_task(' in _read(r)]
    assert rogue == [], '这些地方自己往调度器投任务，清单不再单一来源：%s' % rogue

    src = _read('app.py')
    stray = [n for n in _TASK_SNAPSHOT if n in src]
    assert stray == [], 'app.py 里又出现了 tick 名（清单已搬进 app_factory/tasks）：%s' % stray
    assert 'start_background_threads(app)' in src, \
        'app.py 未走 tasks.start_background_threads，后台线程拉起口径已绕过清单'

    for r in ('app.py', 'worker.py') + tuple(
            os.path.relpath(f, ROOT).replace('\\', '/')
            for f in glob.glob(os.path.join(ROOT, 'app_factory', '*.py'))):
        if r == rel:
            continue
        roots = {m.split('.')[0] for m in _imported_modules(r)}
        bad = sorted(roots & set(_TASK_DOMAINS))
        assert bad == [], '%s 直接认识了 tick 业务域 %s，任务应只由 tasks.task_sources 投递' % (r, bad)

    # 运行期同构：裁掉两个运维 tick 后，调度器里真的只剩 9 项且顺序不变；
    # 同时确认「名字拼错」会当场报错而不是静默少跑一个 tick
    import app_factory.tasks as task_mod
    from utils import scheduler
    snapshot = list(scheduler._tasks)
    try:
        scheduler._tasks[:] = []
        task_mod.register_background_tasks(exclude=_OPS_TICKS)
        got = tuple(scheduler.registered_tasks())
        assert got == tuple(t for t in _TASK_SNAPSHOT if t not in _OPS_TICKS), \
            'worker 的运维 tick 裁剪口径与实际登记不一致：%s' % (got,)
        with pytest.raises(ValueError):
            task_mod.register_background_tasks(exclude=('no_such_tick',))
    finally:
        scheduler._tasks[:] = snapshot


# ---- v8.5 批次② 门 18：公开面不得让人拿子模块对象后门进域 ----

def test_cross_domain_face_never_yields_module_objects():
    """跨域 `from <域包> import X` 里的 X 必须是公开面名字，不能是子模块文件。

    拿模块对象等于把域内私有面整包带走：`from ai_service import material_queue as mq`
    之后 `mq.enqueue / mq.wake / mq.PENDING` 想点什么点什么，门 5 只禁
    `from ai_service.material_queue import ...`，对这种「从包名拿模块再点」看不见。
    v8.5 批次② 把当时全仓唯一一处（api/learning/plans.py）改成逐个名字后钉住本门，
    防它换个域再长回来。
    """
    hits = []
    for rel in _py_files():
        own = _own_domain(rel)
        for nd in _all_scan(rel):
            if not isinstance(nd, ast.ImportFrom) or nd.module not in _PKG_ROOT:
                continue
            if own and (nd.module == own or nd.module.startswith(own + '.')):
                continue                              # 真·同域自引用不管
            for a in nd.names:
                if a.name == '*':
                    continue
                sub = os.path.join(ROOT, *nd.module.split('.'), a.name)
                if os.path.isfile(sub + '.py') or os.path.isfile(os.path.join(sub, '__init__.py')):
                    hits.append('%s:%d %s.%s 是子模块对象，不是公开面名字'
                                % (rel, nd.lineno, nd.module, a.name))
    assert hits == [], ('跨域从包公开面取走了子模块对象，请改为逐个取公开面名字：'
                        + chr(10).join(sorted(set(hits))))


# 公开面已改为「活转发」的域：名字不得在包命名空间里留值副本。
# 批次① 的 notebook 等域仍是静态快照（本轮回归时它们没坑到人，因为 tests
# 打的是对象属性而不是顶层名字），后续批次把那些域逐个加进这张表。
_LIVE_FACE_DOMAINS = ('ai_service',)


def _face_source_map(pkg):
    """{公开面名字: 域内子模块名}，按子模块顶层定义反查出处（与门 8 同源口径）。"""
    out = {}
    for f in glob.glob(os.path.join(ROOT, pkg, '*.py')):
        sub = os.path.splitext(os.path.basename(f))[0]
        if sub == '__init__':
            continue
        for nd in ast.parse(_read(os.path.relpath(f, ROOT).replace('\\', '/')), filename=f).body:
            got = []
            if isinstance(nd, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                got = [nd.name]
            elif isinstance(nd, (ast.Import, ast.ImportFrom)):
                got = [a.asname or a.name.split('.')[0] for a in nd.names if a.name != '*']
            elif isinstance(nd, ast.Assign):
                got = [t.id for t in nd.targets if isinstance(t, ast.Name)]
            for n in got:
                out.setdefault(n, sub)
    return out


def test_live_face_domains_forward_instead_of_copying():
    """活转发域的公开面名字必须实时解析到子模块，不得是 import 期的值副本。

    本轮实测踩到的坑：`ai_service/__init__.py` 初版写成 `from ai_service.services
    import ai_generate_material` 的静态快照，于是 tests 里
    `monkeypatch.setattr(svc, 'ai_generate_material', fake)` 打子模块、生产侧
    `from ai_service import ai_generate_material` 读包快照，两边分家——打桩当场落空，
    不报 ImportError 而是**绕开替身真打一次线上 AI 接口**。这类退步不会自己响，
    所以把语义钉成门：把子模块顶层名字换成哨兵对象，走包属性取到的必须是哨兵。
    """
    import importlib
    face = _declared_face()
    for pkg in _LIVE_FACE_DOMAINS:
        mod = importlib.import_module(pkg)
        smap = _face_source_map(pkg)
        stale, dead = [], []
        for name in sorted(face[pkg.replace('/', '.')]):
            if name not in smap:
                continue                              # 出处由门 8 负责，这里不重复
            if name in mod.__dict__:
                stale.append(name)                    # 值副本已落在包命名空间
            src = importlib.import_module('%s.%s' % (pkg, smap[name]))
            sentinel = object()
            orig = getattr(src, name, sentinel)
            setattr(src, name, sentinel)
            try:
                if getattr(mod, name, None) is not sentinel:
                    dead.append('%s（%s.%s）' % (name, pkg, smap[name]))
            finally:
                setattr(src, name, orig)
        assert stale == [], ('%s 公开面又退回静态快照（包命名空间里留了值副本）：%s'
                             % (pkg, stale))
        assert dead == [], ('%s 公开面这些名字取不到子模块当前值，tests 打桩会悄悄打空：%s'
                            % (pkg, dead))


# ---- v8.6 批⑥ 门 20：Agent 产物必经暂存区入库（拍板② 的结构化钉）----

def _iter_ast(src):
    tree = ast.parse(src) if isinstance(src, str) else src
    yield from ast.walk(tree)


def _calls_of(node, name):
    """AST 里对 `name(...)` 的调用节点（Name 直调与 Attribute 尾名均算）。"""
    out = []
    for n in _iter_ast(node):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id == name:
            out.append(n)
        elif isinstance(f, ast.Attribute) and f.attr == name:
            out.append(n)
    return out


def _names_in(node, name):
    return any(isinstance(n, ast.Name) and n.id == name for n in _iter_ast(node))


def test_agent_artifacts_must_pass_staging():
    """agent 域写 `study_material` 只许 `store.import_to_material` 这一刀。

    拍板②：AI 产出先进暂存区，由用户点「存入资料空间」才入库。批③④ 的行为
    用例验的是「产品当前没有直写」（生成后 StudyMaterial 计数不变），本门验的
    是「结构上绕不过去」：
    1. 域内顶层 import StudyMaterial 只许 store.py（models.py 注释里提它是
       口径说明不是依赖，AST 不看注释）；
    2. 公开面 __all__ 不得导出 StudyMaterial——域外拿不到表名就伸不进写笔；
    3. store.py 内 StudyMaterial 构造与 db.session.add(m) 全在
       import_to_material 函数体内；
    4. routes.py 唯一引用 import_to_material 的函数是导入端点；
    5. engine.py（批③ 生成编排）既不 import StudyMaterial 也不引用
       import_to_material——「生成时顺手入库」这条最像捷径的路被 AST 钉死。
    """
    files = sorted(glob.glob(os.path.join(ROOT, 'agent', '*.py')))
    hits, importers = [], []
    for p in files:
        rel = os.path.relpath(p, ROOT).replace('\\', '/')
        tree = ast.parse(io.open(p, encoding='utf-8').read())
        aliased = False
        for node in tree.body:                       # 只看模块顶层 import
            if isinstance(node, ast.ImportFrom) and (node.module or '') == 'database.models':
                aliased = any(a.name == 'StudyMaterial' for a in node.names)
            elif isinstance(node, ast.Import):
                aliased = any('StudyMaterial' in (a.asname or a.name) for a in node.names)
        if aliased or _names_in(tree, 'StudyMaterial'):
            hits.append(rel)
        if aliased:
            importers.append(rel)
    assert hits == ['agent/store.py'], ('StudyMaterial 只许住在 store.py，越界文件：%s' % hits)
    assert importers == ['agent/store.py'], ('顶层 import StudyMaterial 只许 store.py：%s' % importers)

    init_src = _read('agent/__init__.py')
    init_tree = ast.parse(init_src)
    face = []
    for node in init_tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == '__all__' for t in node.targets):
            face = [e.value for e in node.value.elts]
    assert 'StudyMaterial' not in face, '公开面不得导出资料表名（域外拿不到写笔）'
    assert 'import_to_material' in face, '入库唯一刀的公开出口不得被删'

    store_tree = ast.parse(_read('agent/store.py'))
    carriers = [n for n in store_tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and _calls_of(n, 'StudyMaterial')]
    assert [n.name for n in carriers] == ['import_to_material'], \
        ('store.py 里构造 StudyMaterial 的函数只许 import_to_material，'
         '实为：%s' % [n.name for n in carriers])

    routes_tree = ast.parse(_read('agent/routes.py'))
    callers = [n.name for n in routes_tree.body
               if isinstance(n, ast.FunctionDef) and _calls_of(n, 'import_to_material')]
    assert callers == ['api_agent_artifact_import'], \
        ('routes.py 里能调入库刀的只许导入端点，实为：%s' % callers)

    eng_tree = ast.parse(_read('agent/engine.py'))
    assert not _names_in(eng_tree, 'StudyMaterial'), '生成侧不得认识资料表'
    assert not _calls_of(eng_tree, 'import_to_material'), \
        '生成侧不得引用入库刀——「生成时顺手入库」是最像捷径的绕道'


# ---- v8.6 升级批② 门 21：Agent 工具只读（能查数不等于能改数）----

def test_agent_tools_are_read_only():
    """`agent/tools.py` 只许查，不许写。

    升级批把「查数」交给模型驱动（工具调用），边界必须同步钉死：一旦工具能写库，
    「Agent 自己改了用户的资料/错题」就成了不可审计的行为。本门断言四件事：
    1. 文件里没有任何写库调用（add/add_all/commit/delete/flush/bulk update）；
    2. 不认识产出表 `AgentArtifact`（写产物只有 store.save_artifact 一条路，且要
       用户点「生成」）；
    3. 不认识资料表 `StudyMaterial`（门 20 已钉，这里再钉一次是防止有人把工具
       写成第二个资料入口）；
    4. 注册表与函数一一对应，且每个工具函数都在本文件顶层定义。
    """
    src = _read('agent/tools.py')
    tree = ast.parse(src)
    writes = []
    for name in ('add', 'add_all', 'commit', 'delete', 'flush', 'merge', 'bulk_save_objects'):
        writes += ['%s:%d' % ('tools.py', n.lineno) for n in _calls_of(tree, name)]
    assert writes == [], '工具层出现写库调用：%s' % writes
    assert not _names_in(tree, 'AgentArtifact'), '工具层不得认识产出表'
    assert not _names_in(tree, 'StudyMaterial'), '工具层不得认识资料表'

    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    tools = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'TOOLS' for t in node.targets):
            for k, v in zip(node.value.keys, node.value.values):
                tools[k.value] = v.elts[0].id
    assert len(tools) == 10, '只读工具应为 10 个（实测 %d）' % len(tools)
    missing = sorted(fn for fn in tools.values() if fn not in defined)
    assert missing == [], '注册表指向了不存在的函数：%s' % missing


# ---- v8.6 升级批① 门 22：删会话必须先解绑产物再删 ----

def test_agent_conversation_delete_unbinds_artifacts():
    """删会话的顺序必须是「先解绑产物，再删会话」。

    `agent_artifact.conversation_id` 是指向 `ai_chat_conversation.id` 的外键。
    PG 上先删会话会直接外键冲突 500（SQLite 默认不校验，本地测不出来）。本仓
    刻意不改外键为 ON DELETE SET NULL——SQLite 改约束要整表重建、PG 要 drop+add，
    跨方言风险高；改为删除端点里显式解绑，本门钉住这个顺序不会被人重排。
    """
    tree = ast.parse(_read('agent/store.py'))
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name == 'delete_conversation'), None)
    assert fn is not None, 'store.delete_conversation 不存在（删会话没走 store？）'

    def _lines(attr):
        return [n.func.lineno for n in ast.walk(fn)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == attr]

    unbind = _lines('update')
    delete = _lines('delete')
    assert unbind and delete, '删会话里缺「解绑产物」或「删会话」'
    assert min(unbind) < min(delete), '必须先解绑产物再删会话（顺序反了 PG 会外键冲突）'

    # 解绑的必须是 AgentArtifact.conversation_id → None（而不是别的 update）
    assert any('conversation_id' in ast.dump(n) and 'None' in ast.dump(n)
               for n in ast.walk(fn) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Attribute) and n.func.attr == 'update'), \
        '解绑动作应把 conversation_id 置 None'

    routes = _read('agent/routes.py')
    assert "'/agent/conversations/<int:cid>', methods=['DELETE']" in routes
    assert 'delete_conversation' in routes

