# -*- coding: utf-8 -*-
"""app_factory.tasks — 后台任务清单与线程拉起（v8.4 Phase D）。

**这里才是「哪些任务在跑」的唯一来源。** 此前这份清单写在 `app.py` 里：想单独跑调度
器就必须 `import app`，也就是把整站（Flask 实例 + 便携 Redis + 27 个蓝图 + SPA 兜底）
装配一遍才能拿到 11 个 tick。Phase C 把装配拆成四步之后，本模块把最后那段「装配根才
认识全部业务域」的清单也从 `app.py` 里搬出来，于是：

- `app.py`（HTTP 进程）与 `worker.py`（无 HTTP 的后台进程）共用同一份任务清单和同一套
  间隔口径，不会再出现「Web 侧加了 tick、worker 侧漏了」这种静默半装配；
- 清单本身可被门禁静态读出并钉死（门 17），加一个任务就是一次明面决策。

刻意保留的写法：tick 函数用的是**函数体内的真 import**，不是 `importlib.import_module(
字符串)`。`app_factory/registry.py` 那侧不得不动态取域包、代价是 PyInstaller 静态分析
失效（R5 已命中，靠 `app.spec` 的 hiddenimports 兜），本模块没有那个约束——字节码里的
IMPORT 指令能被打包器拖出来，所以宁可行多几行也不走字符串反射。
"""
from config import Config
from database import db
from utils.logger import logger
from utils.timeutil import utcnow

# 三类后台线程的稳定标识（`app.py` 全起，`worker.py` 按命令行选起）
# v8.17 P1-4 起四类：+agent（Agent 生成作业队列，长文档异步化，见 agent/queue.py）
QUEUE_KINDS = ('scheduler', 'oj', 'material', 'agent')
# 调度器间隔：v4.0 起就定死 60s（原 `app.py` 里 `start_scheduler(app, interval=60)` 的
# 字面量），本版只是把它挪到能被 worker 覆盖的位置，默认值与行为一字未改
SCHEDULER_INTERVAL = 60


def auto_end_expired_exams():
    """自动结束已过截止时间的考试，并正确批改已作答的客观题。
    由 utils.scheduler 后台线程周期调用，不再挂在 before_request 上。
    """
    now = utcnow()
    from database.models import Exam, ExamSession, ExamStatusEnum, Answer, ExamQuestion, Result, Question, QuestionTypeEnum
    from sqlalchemy import exc as sa_exc
    from api.exam_engine import check_objective, session_question_ids, apply_exam_result
    try:
        expired_exams = Exam.query.filter(
            Exam.status == ExamStatusEnum.PUBLISHED,
            Exam.end_time < now
        ).all()

        if expired_exams:
            logger.info(f"Found {len(expired_exams)} expired exams to process")

        # 每个考试独立事务：避免单大事务长时间持有 SQLite 写锁阻塞学生交卷，
        # 也避免单个考试处理失败导致整批回滚、每轮重复失败
        for exam in expired_exams:
            try:
                logger.info(f"Auto ending exam: {exam.id} - {exam.title}")
                exam.status = ExamStatusEnum.ENDED
                in_progress_sessions = ExamSession.query.filter_by(
                    exam_id=exam.id, status='in_progress'
                ).all()

                # 批量预载本场考试的题目配置与题目实体，消除逐答案 N+1 查询
                eqs = ExamQuestion.query.filter_by(exam_id=exam.id).all()
                score_map = {eq.question_id: eq.score for eq in eqs}
                q_ids = list(score_map.keys())
                questions = {
                    q.id: q
                    for q in Question.query.filter(Question.id.in_(q_ids)).all()
                } if q_ids else {}
                rule = exam.multi_score_rule or 'all_or_nothing'

                for sess in in_progress_sessions:
                    sess.end_time = now
                    sess.status = 'submitted'
                    # v4.3：按会话题单收卷（含逐人随机卷），未答题补记 0 分空行
                    paper_ids = [qid for qid in session_question_ids(sess, exam) if qid in score_map]
                    answers = {a.question_id: a for a in Answer.query.filter_by(session_id=sess.id).all()}
                    earned = 0.0
                    total = 0.0
                    for qid in paper_ids:
                        eq_score = score_map.get(qid)
                        if eq_score is None:
                            continue
                        total += eq_score
                        question = questions.get(qid)
                        a = answers.get(qid)
                        if a is None:
                            a = Answer(session_id=sess.id, question_id=qid, student_answer='')
                            db.session.add(a)
                        if not question:
                            continue
                        if a.is_correct is None and a.manual_score is None:
                            student_ans = (a.student_answer or '').strip()
                            if QuestionTypeEnum.is_subjective(question.type):
                                if student_ans:
                                    a.needs_manual_grade = True
                                a.is_correct = False
                                a.score = 0
                            else:
                                ok, ratio = check_objective(question.type, student_ans,
                                                            (question.answer or '').strip(), rule)
                                a.is_correct = ok
                                a.score = round(eq_score * ratio, 2)
                        earned += (a.manual_score if a.manual_score is not None else (a.score or 0))
                    sess.score = earned
                    # best/last 成绩策略幂等 upsert（v4.3 多次作答；旧版已有成绩即跳过）
                    result, created, changed = apply_exam_result(sess, earned, total)
                    # flush 提前暴露唯一约束冲突（并发交卷竞态），冲突则整场回滚下轮重试
                    db.session.flush()
                    # 成绩未发布时不发含分通知，留待教师统一发布（v4.3）
                    if (created or changed) and exam.results_published:
                        from api.notification_routes import create_exam_result_notification
                        # 循环内不逐行 commit：通知随本场考试在循环结束后统一提交，
                        # 避免反复争抢 SQLite 写锁，也保证整场考试收卷的事务原子性
                        create_exam_result_notification(result, commit=False)

                db.session.commit()
                logger.info(f"Auto ended exam: {exam.id}")
                # v7.46：超时收卷会批量抬出主观题待批改，提醒创建教师（内部按 24h 去重）；
                # 收卷已提交成功，通知失败只记日志，不能反过来把收卷当成失败
                try:
                    from api.notification_routes import create_manual_grade_notification
                    create_manual_grade_notification(exam)
                except Exception:
                    db.session.rollback()
                    logger.exception("待批改提醒失败（非关键）exam_id=%s", exam.id)
            except sa_exc.IntegrityError:
                db.session.rollback()
                logger.warning(f"考试 {exam.id} 自动收卷时遇并发冲突（成绩已存在），已回滚，下轮重试")
            except Exception as e:
                db.session.rollback()
                logger.error(f"Error auto-ending exam {exam.id}: {str(e)}", exc_info=True)
    except Exception as e:
        logger.error(f"Error auto-ending expired exams: {str(e)}", exc_info=True)
        db.session.rollback()


def task_sources():
    """返回 `((任务名, 函数), ...)`：清单与顺序都在这里，别处不许再列第二份。

    顺序即每轮执行顺序：先收过期考试（涉及交卷落库），再做依赖这些成绩的结算。
    做成函数而不是模块级常量，正是为了让上面的真 import 留在函数体内被打包器静态拖出。
    """
    from competition.gamification import settle_pending_competitions
    from competition.season import ensure_seasons
    from competition.reminder import send_competition_reminders
    from api.learning_engine import learning_daily_tick
    from bounty.engine import bounty_expiry_tick
    from homework.services import (
        homework_expiry_tick, homework_series_tick, peer_review_deadline_tick,
    )
    from utils.backup import database_backup_tick
    from utils.sqlite_mirror import sqlite_mirror_tick

    return (
        ('auto_end_expired_exams', auto_end_expired_exams),
        ('settle_pending_competitions', settle_pending_competitions),
        ('ensure_seasons', ensure_seasons),
        ('send_competition_reminders', send_competition_reminders),
        ('learning_daily_tick', learning_daily_tick),
        ('bounty_expiry_tick', bounty_expiry_tick),
        ('homework_expiry_tick', homework_expiry_tick),
        ('homework_series_tick', homework_series_tick),
        ('peer_review_deadline_tick', peer_review_deadline_tick),
        ('database_backup_tick', database_backup_tick),
        ('sqlite_mirror_tick', sqlite_mirror_tick),
    )


def register_background_tasks(exclude=(), only=()):
    """把各域 tick 投递给调度器（v8.1 方案 A2，v8.4 起清单住在工厂侧）。

    utils/scheduler 原先自己反向 import 六个业务域取函数，底层模块却知道上层
    全部业务，属最重的一处层倒置；现在调度器只认 (名字, 函数) 列表，知道有哪些
    任务的是这里——也就是唯一被允许认识全部业务域的装配层模块（门 17 按文件钉：
    `app_factory/` 里只有本文件允许 import 业务域）。

    幂等：`register_task` 同名只替换函数，重复装配不会让一个 tick 跑两遍。

    `exclude` / `only` 是给 worker 进程的裁剪口（清单仍然只此一份，只是按名字筛）：
    与 Web 进程同机并跑时，运维型 tick（`database_backup_tick` 会双份备份、
    `sqlite_mirror_tick` 的整库重刷/每日对账靠**进程内** `_lock` 串行，两个进程同时
    做就是抢同一个 SQLite 文件）应当只由一个进程承担。
    """
    from utils import scheduler
    wanted = set(only) if only else None
    skip = set(exclude)
    unknown = (skip | (wanted or set())) - {n for n, _ in task_sources()}
    if unknown:
        # 拼错一个任务名就会让那个 tick 静默消失（比不裁更难查），故当场报错
        raise ValueError(f'未知的后台任务名: {sorted(unknown)}')
    for name, fn in task_sources():
        if wanted is not None and name not in wanted:
            continue
        if name in skip:
            continue
        scheduler.register_task(name, fn)


def start_background_threads(app, kinds=QUEUE_KINDS, scheduler_interval=SCHEDULER_INTERVAL,
                            exclude=()):
    """按 `kinds` 拉起后台线程，返回实际启动的 kind 列表。

    间隔口径全仓只此一处：调度器 60s（`scheduler_interval` 可覆盖，供 worker 命令行
    用），OJ / 讲义 / Agent 生成三个队列取 `Config.OJ_QUEUE_INTERVAL` /
    `Config.MATERIAL_QUEUE_INTERVAL` / `Config.AGENT_QUEUE_INTERVAL`（环境变量可改，
    默认 5.0 / 10.0 / 5.0）。四个 start 本身都是幂等的，重复调用不会双线程。

    `kinds` 里带 scheduler 时先 `register_background_tasks()`：注册制下「起了线程但没
    登记任务」会静默空转（过期收卷/竞赛结算全失效），所以这两步必须绑在一起，
    不给调用方留漏一半的机会。
    """
    started = []
    if scheduler_interval is None:
        # 不能让 None 透到 start_scheduler：`_stop_event.wait(None)` 会当场把调度线程
        # 挂死在第一轮，表现为「线程活着但永远不再跑」（worker 不传 --interval 时就是这形）
        scheduler_interval = SCHEDULER_INTERVAL
    if 'scheduler' in kinds:
        register_background_tasks(exclude=exclude)
        from utils.scheduler import start_scheduler
        start_scheduler(app, interval=scheduler_interval)
        started.append('scheduler')
    if 'oj' in kinds:
        # v7.0 阶段 3：OJ 异步评测后台线程（开关 OJ_ASYNC_GRADING 关闭时空转不处理）
        from oj.queue import start_queue
        start_queue(app, interval=getattr(Config, 'OJ_QUEUE_INTERVAL', 5.0))
        started.append('oj')
    if 'material' in kinds:
        # v7.9：批量讲义生成后台线程（学习计划一次 8 份文档同步做必超时，同构 DB 队列）
        from ai_service import start_queue as start_material_queue
        start_material_queue(app, interval=getattr(Config, 'MATERIAL_QUEUE_INTERVAL', 10.0))
        started.append('material')
    if 'agent' in kinds:
        # v8.17 P1-4：Agent 生成作业队列（长文档 180s 同步必超时，改受理即返回）
        from agent import start_agent_queue
        start_agent_queue(app, interval=getattr(Config, 'AGENT_QUEUE_INTERVAL', 5.0))
        started.append('agent')
    return started


def stop_background_threads(app=None, kinds=QUEUE_KINDS):
    """停线程（worker 收到 Ctrl+C 时用；daemon 线程本会随进程退出，这里只是收得干净）。"""
    stopped = []
    if 'scheduler' in kinds:
        from utils.scheduler import stop_scheduler
        stop_scheduler()
        stopped.append('scheduler')
    if 'oj' in kinds:
        from oj.queue import stop_queue
        stop_queue()
        stopped.append('oj')
    if 'material' in kinds:
        from ai_service import stop_queue as stop_material_queue
        stop_material_queue()
        stopped.append('material')
    if 'agent' in kinds:
        from agent import stop_agent_queue
        stop_agent_queue()
        stopped.append('agent')
    return stopped


def run_tasks_once(app, kinds=QUEUE_KINDS, exclude=()):
    """每类各跑一轮就返回，不起线程（运维定时任务/冒烟验证用）。

    与常驻线程的循环体严格同构，好让「`python worker.py scheduler --once` 跑通了」
    能真的等价于「调度线程那一轮会跑通」：调度走 `run_cycle`（逐任务 try/except，
    单点失败不阻塞其余），OJ 沿用 `_loop` 的 `async_enabled()` 门（开关关着时
    一轮都不该碰 DB），讲义队列本身无开关、无待处理行即空转返回 0。
    """
    ran = []
    with app.app_context():
        if 'scheduler' in kinds:
            from utils.scheduler import run_cycle
            register_background_tasks(exclude=exclude)
            run_cycle(app)
            ran.append('scheduler')
        if 'oj' in kinds:
            from oj.queue import async_enabled, process_once
            if async_enabled():
                process_once()
            ran.append('oj')
        if 'material' in kinds:
            from ai_service import process_once as material_process_once
            material_process_once()
            ran.append('material')
        if 'agent' in kinds:
            from agent import process_agent_jobs
            process_agent_jobs()
            ran.append('agent')
    return ran


__all__ = ['QUEUE_KINDS', 'SCHEDULER_INTERVAL', 'auto_end_expired_exams', 'task_sources',
           'register_background_tasks', 'start_background_threads',
           'stop_background_threads', 'run_tasks_once']
