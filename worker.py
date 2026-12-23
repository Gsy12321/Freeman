# -*- coding: utf-8 -*-
"""worker — 后台进程入口（v8.4 Phase D）。

`python worker.py [kind]`，只装配「数据层 + 运行期基础设施」，**不挂任何 HTTP 路由**：
走的是 `app_factory` 四步里的前两步（`build_app` + `init_runtime`），跳过
`register_blueprints` / `register_http`，所以这个进程没有 `/api/*`、没有 `/healthz`、
也没有 SPA 兜底（门 16 直接实测装配结果：`app.blueprints` 为空，`url_map` 只剩
`init_security` 顺手挂的那条 `/api/csrf-token`；静态侧还禁了三种起服务写法（`app.run` /
`socketio.run` / WSGI `serve`）——本进程根本不监听端口，不是看文档）。

## 为什么现在能拆出来

v8.2 之前想单起一个后台进程必须先 `import app`，而 `app.py` 是模块级单例脚本——
import 它就在建整站。Phase C 工厂化 + Phase D 把「任务清单」（`app_factory.tasks`）与
「建库/离线基线」（`app_factory.bootstrap`）搬出 `app.py` 之后，本文件和 `app.py`
共用同一份清单与同一套间隔口径，不会再出现「Web 侧加了 tick、worker 侧漏了」。

## 用法

    python worker.py                  # 四类全起：调度器 + OJ 评测 + 讲义队列 + Agent 生成队列（常驻）
    python worker.py scheduler        # 只跑周期任务 tick（默认 9 项，--with-ops-ticks 则全 11 项）
    python worker.py oj               # 只跑 OJ 异步评测队列（受 OJ_ASYNC_GRADING 开关）
    python worker.py material         # 只跑批量讲义生成队列
    python worker.py agent            # 只跑 Agent 生成作业队列（v8.17 异步生成）
    python worker.py scheduler --once # 每类各跑一轮就退出（cron / 冒烟验证 / 排障）
    python worker.py --status         # 只报当前任务与镜像状态，不起线程
    python worker.py all --init-db    # 允许本进程建库/迁移（默认不跑，见下）
    python worker.py scheduler --interval 10
    python worker.py scheduler --exclude learning_daily_tick
    python worker.py all --with-ops-ticks   # 把备份/镜像对账两个运维 tick 也担上

## 两条与多进程直接相关的默认值（均来自 v8.4 本轮实测，不是拍脑袋）

1. **默认不跑建库/迁移**：两个进程同时 `alembic upgrade` 会并发放同一批 DDL
   （`migrations/` 没有跨进程锁），而 Web 进程本来就跑；只有「这台机器只跑后台」时才
   带 `--init-db`。
2. **默认裁掉两个运维型 tick**（`database_backup_tick` / `sqlite_mirror_tick`），要带回来用
   `--with-ops-ticks`。依据是本轮取证：同一份镜像文件的**增量写**并发是安
   全的（双进程各 150 行 → 300 行全落盘、0 locked、无 -wal，代价是延迟约 2 倍），
   但 `sqlite_mirror_tick` 里的**整库重刷/对账**（`resync_all`）不可并发：两个进程同时
   铺设时后起的那个直接在 DDL 上报 `table already exists` 而崩掉（实测复现）；
   `database_backup_tick` 同理会做双份备份。业务型 tick（收卷/结算/过期）都是按 DB
   状态列原子抢占的，重复跑不会双算。

镜像事件在本进程也会注册（`sqlite_mirror.register_events()`）：worker 直接写 PG 的
那些行（收卷成绩、结算通知）必须同步进 SQLite 镜像，否则镜像静默漂移——这是 v7.4 就
定下的红线，多进程不例外。启动时的 `ensure_bootstrap()` 同样是必要的：实测发现
**镜像表结构缺失时，首笔并发写会撞 CREATE TABLE 竞态**（那一笔镜像写直接失败并置 degraded），
先把结构追平就不会撞上；但反过来不要**同时首启**两个进程（那会两路 `resync_all`）。
"""
import argparse
import os
import sys
import time

from app_factory import build_app, init_runtime
from app_factory.bootstrap import capture_offline_baseline, init_database
from app_factory.tasks import (QUEUE_KINDS, register_background_tasks,
                               run_tasks_once, start_background_threads,
                               stop_background_threads, task_sources)

KIND_CHOICES = QUEUE_KINDS + ('all',)
# 运维型 tick：默认不由 worker 跑（理由见顶部「两条默认值」，取证数字在《更新日志》v8.4）
OPS_TICKS = ('database_backup_tick', 'sqlite_mirror_tick')


def build_worker_app(config_overrides=None):
    """装配一个「能连库、能推通知、没有任何 HTTP 路由」的 app。

    `init_runtime` 是整段留下的（便携 Redis → init_redis → init_security → bcrypt →
    Socket.IO → ORM 事件）：tick 里要用缓存、要用 bcrypt（补种账号）、发通知要经
    `utils.notify_socket` 的 ORM 监听，砍掉其中任何一步都是改行为而不是改进程边界。
    多出来的代价只是本进程不对外提供 HTTP，`emit` 没有连接方即静默丢弃。
    """
    app = build_app(config_overrides)
    init_runtime(app)
    # 镜像事件必须先于任何写操作（v7.4 红线），且不依赖应用上下文；幂等，重复调只挂一次
    from utils import sqlite_mirror
    sqlite_mirror.register_events()
    return app


def worker_report(app, kinds, started=()):
    """把「这个进程到底在干什么」打成一行行可核对的事实（而不是让人去读代码）。"""
    from utils import sqlite_mirror
    from utils.scheduler import registered_tasks
    lines = [
        f'[worker] PID={os.getpid()} 种类={",".join(kinds)} '
        f'后端={app.config.get("DB_ACTIVE_BACKEND")}',
        f'[worker] 已登记周期任务 {len(registered_tasks())} 项'
        f'（清单口径 {len(task_sources())}）',
    ]
    if started:
        lines.append(f'[worker] 线程已起：{",".join(started)}')
    try:
        # mirror_status() 走 current_app 取配置（与 healthz 同一个口径），
        # 不包上下文会直接拿到「无应用上下文」而谎报成“镜像未启用”
        with app.app_context():
            st = sqlite_mirror.mirror_status()
        if st.get('enabled'):
            lines.append(f"[worker] PG→SQLite 镜像：file={st.get('file')} "
                         f"journal={st.get('journal') or '本进程未开镜像连接'} "
                         f"mtime={st.get('mtime')} degraded={st.get('degraded')}")
        else:
            lines.append(f"[worker] 镜像未启用（{st.get('reason')}）")
    except Exception as e:          # 状态打印绝不能成为进程起不来的理由
        lines.append(f'[worker] 镜像状态读取失败: {e}')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='worker.py',
        description='后台进程入口（无 HTTP 路由）：调度器 / OJ 评测队列 / 讲义生成队列',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='默认已裁掉备份/镜像对账两个运维 tick（多进程重刷会互相撞 DDL），'
               '要担回来加 --with-ops-ticks')
    parser.add_argument('kind', nargs='?', default='all', choices=KIND_CHOICES,
                        help='要跑的后台种类（默认 all）')
    parser.add_argument('--once', action='store_true',
                        help='每类各跑一轮就退出，不起常驻线程（cron / 冒烟验证）')
    parser.add_argument('--status', action='store_true',
                        help='只打印任务清单与镜像状态，不执行任何任务')
    parser.add_argument('--init-db', action='store_true',
                        help='本进程跑建库/Alembic 迁移与离线基线（默认不跑，避免与 Web 进程抢 DDL）')
    parser.add_argument('--interval', type=int, default=None, metavar='秒',
                        help='覆盖调度器轮询间隔（默认 60；不影响 OJ/讲义队列的 Config 口径）')
    parser.add_argument('--exclude', default='', metavar='名字[,名字]',
                        help='从任务清单里再裁掉的 tick 名（默认已裁备份/镜像对账两个运维 tick）')
    parser.add_argument('--with-ops-ticks', action='store_true',
                        help='不裁运维型 tick（database_backup_tick / sqlite_mirror_tick）：'
                             '只在「这台机器只有 worker 在跑」时用，否则与 Web 进程互为双份备份/并发重刷')
    args = parser.parse_args(argv)

    kinds = QUEUE_KINDS if args.kind == 'all' else (args.kind,)
    exclude = [x.strip() for x in args.exclude.split(',') if x.strip()]
    if not args.with_ops_ticks:
        exclude += [t for t in OPS_TICKS if t not in exclude]
    app = build_worker_app()

    if args.status:
        register_background_tasks(exclude=exclude)
        print(worker_report(app, kinds))
        return 0

    if args.init_db:
        init_database(app)
        capture_offline_baseline(app)

    # 镜像铺设：新进程第一次跑时把 PG 存量铺进 SQLite 镜像（已齐备则只查不刷）。
    # 与 app.bootstrap_app 同一段，缺了它 worker 的首笔增量写会落在缺表的镜像上。
    # 注意 ensure_bootstrap() 的返回值不是「有没有重刷」（它只要跑完就返 True），
    # 所以这里不拿它印日志，真实状态交给下面 worker_report 里的镜像 mtime。
    with app.app_context():
        from utils import sqlite_mirror
        sqlite_mirror.ensure_bootstrap()

    if args.once:
        ran = run_tasks_once(app, kinds=kinds, exclude=exclude)
        print(f'[worker] 单轮已执行：{",".join(ran)}')
        print(worker_report(app, kinds))
        return 0

    started = start_background_threads(app, kinds=kinds, exclude=exclude,
                                       scheduler_interval=args.interval)
    print(worker_report(app, kinds, started))
    if exclude:
        print(f'[worker] 已裁任务：{",".join(sorted(exclude))}（要全部带上就加 --with-ops-ticks）')
    print('[worker] 常驻中，Ctrl+C 退出')
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print('\n[worker] 收到中断，正在停止后台线程')
        stop_background_threads(app, kinds=kinds)
        return 0


if __name__ == '__main__':
    sys.exit(main())
