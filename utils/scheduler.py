# -*- coding: utf-8 -*-
"""后台定时调度线程：把过期考试自动结束、竞赛结算、赛季归档从请求路径剥离。

原方案在 before_request 中每请求触发，存在两个问题：
1. 每个请求都查 DB，性能差；
2. 多请求并发触发同一结算，竞态多（虽有幂等标记，但浪费资源）。

现改为单后台 daemon 线程，固定间隔（默认 60s）执行一次，请求路径完全不做结算。

v8.1（《模块化架构调整方案.md》A2）改成**任务注册制**：此前本模块在 `_run` 里反向
import 了六个业务域（app / competition×3 / api.learning_engine / bounty / homework）
来取 tick 函数，是实测 26 处层倒置里最重的一条——utils 属底层，本不该知道任何业务域
的存在，结果「改一个 tick 的签名/归属」会直接牵连调度器，模块也就谈不上单一把控。
现在调度器只维护 `(名字, 函数)` 列表，任务由装配根 `app.register_background_tasks()`
在启动装配期投递：

    scheduler.register_task('auto_end_expired_exams', auto_end_expired_exams)

调度器自身零业务 import，增删任务不必再动本文件；`registered_tasks()` 让「这轮到底
跑了哪些任务」变成可查询的事实，而不是读代码猜。
"""
import threading

_INTERVAL = 60  # 秒
_stop_event = threading.Event()
_thread = None
_tasks = []  # [(name, fn)]，注册顺序即每轮执行顺序


def register_task(name, fn):
    """登记一个周期任务（幂等：同名重复登记只替换函数，不会重复执行）"""
    for i, (n, _) in enumerate(_tasks):
        if n == name:
            _tasks[i] = (name, fn)
            return
    _tasks.append((name, fn))


def registered_tasks():
    """已登记任务名，按每轮执行顺序（健康检查与测试据此核对装配是否完整）"""
    return [n for n, _ in _tasks]


def run_cycle(app=None):
    """执行一轮全部已登记任务：各任务独立 try/except，单点失败不阻塞其余任务"""
    for name, task in list(_tasks):
        try:
            task()
        except Exception as e:
            if app is not None:
                app.logger.error(f'[scheduler] {name} 异常: {e}', exc_info=True)
            else:
                print(f'[scheduler] {name} 异常: {e}')
            # 任务自带事务，失败可能留下脏 session；回滚干净再跑下一个，
            # 否则同线程后续任务会一路报 PendingRollbackError
            try:
                from database import db
                db.session.rollback()
            except Exception:
                pass


def _run(app):
    with app.app_context():
        while not _stop_event.is_set():
            run_cycle(app)
            _stop_event.wait(_INTERVAL)


def start_scheduler(app, interval: int = _INTERVAL):
    """启动后台调度线程（幂等：重复调用不重复启动）"""
    global _thread, _INTERVAL
    if _thread is not None and _thread.is_alive():
        return
    if not _tasks:
        # 注册制下的典型失误是「忘了调 register_background_tasks」：线程照起，
        # 但每轮空转，过期考试再也不会自动收卷，所以这里明确喊出来
        app.logger.warning('[scheduler] 没有任何已登记任务，调度线程将空转，请检查任务注册')
    _INTERVAL = interval
    _stop_event.clear()
    _thread = threading.Thread(target=_run, args=(app,), daemon=True, name='bg-scheduler')
    _thread.start()
    print(f'[scheduler] 后台调度线程已启动（间隔 {interval}s，任务 {len(_tasks)} 项）')


def stop_scheduler():
    """停止后台调度线程（用于测试或优雅退出）"""
    _stop_event.set()
