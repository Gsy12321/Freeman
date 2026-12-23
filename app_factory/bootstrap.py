# -*- coding: utf-8 -*-
"""app_factory.bootstrap — 启动装配段（v8.4 Phase D 从 `app.py` 拆出）。

`create_app()` 只负责「把应用装出来」；本模块负责「让它能干活」：建库/迁移/补种、
离线基线快照。这两段原先钉在 `app.py` 的模块级函数里，于是任何想绕开 HTTP 跑批的
入口（`worker.py`、将来的离线归并脚本）都得先 `import app`——那等于为了建一次库
把 27 个蓝图和 SPA 兜底全挂上，Phase D 的进程边界就是被这一条挡死的。

拆出来之后各入口的取舍变成明面参数：

| 入口 | 建库/迁移 | 离线基线 | 后台线程 |
|---|---|---|---|
| `app.py`（HTTP 进程） | ✅ 必跑 | ✅ | 三类全起 |
| `worker.py`（后台进程） | 默认**不跑**，`--init-db` 才跑 | 随 `--init-db` | 按命令行选起 |

worker 默认不跑迁移是刻意决策：两个进程同时 `alembic upgrade` 会并发放同一批 DDL
（`migrations/` 无跨进程锁），而 Web 进程本来就跑；worker 只在「这台机器只跑后台」
或明确知道自己在做什么时才带 `--init-db`。
"""
from database import db
from utils.logger import logger


def init_database(app):
    """建表 + Alembic 迁移到最新 + 幂等补种/数据修正（全部可重复执行）。"""
    with app.app_context():
        # 全新库：建表；已有库：create_all 幂等（不重建已存在表）
        db.create_all()

        # 表结构变更统一由 Alembic 迁移管理（0001 基线 / 0002 时区 / 0003 结构补全+约束）
        # directory 必须显式给：flask_migrate 默认取 `os.getcwd()/migrations`，frozen 实测
        # （v8.6 批④）从 dist 目录双 exe 均报「Path doesn't exist: migrations」直接拒起——
        # app.spec 早把 migrations 收进了 _MEIPASS，但默认口径根本不看打包产物，一直靠
        # 从项目根启动侥幸兼容。开发态 APP_DIR=项目根，与旧默认等价，零行为变化。
        import os as _os
        import sys as _sys
        if getattr(_sys, 'frozen', False):
            _mig = _os.path.join(getattr(_sys, '_MEIPASS', ''), 'migrations')
        else:
            from config import Config as _Cfg
            _mig = _os.path.join(_Cfg.APP_DIR, 'migrations')
        from flask_migrate import upgrade
        upgrade(directory=_mig)
        print('[DB] Alembic 迁移已执行至最新版本')

        # 幂等确保快速 PK 训练机器人账号存在（已有库也会补种）
        try:
            from database.init_data import ensure_bot_user
            ensure_bot_user()
        except Exception as e:
            db.session.rollback()
            print(f'[DB] 机器人账号初始化失败: {e}')

        # v7.32 幂等内置学习架构框架模板；v7.45 起按 seed_key 判重（教师改过的已本地化行
        # 不再被覆盖，新增/被删的出厂框架仍会补种），见 database/init_data.py
        try:
            from database.init_data import ensure_plan_frameworks
            ensure_plan_frameworks()
        except Exception as e:
            db.session.rollback()
            print(f'[DB] 学习架构内置模板初始化失败: {e}')

        # 幂等数据修正（不影响结构，可重复执行）
        # SQL 端过滤：只捞题型/难度含大写的行。原实现是 Question.query.all() 全表载入后
        # 在 Python 里逐行判，题库增长时启动开销线性上升（《更新日志》v3.3 声称已改
        # SQL 过滤但当时只落了 Course 那半，此处补齐）。
        try:
            from database.models import Question
            from sqlalchemy import func, or_
            pending = Question.query.filter(or_(
                Question.type != func.lower(Question.type),
                Question.difficulty != func.lower(Question.difficulty)
            )).all()
            for q in pending:
                if q.type:
                    q.type = q.type.lower()
                if q.difficulty:
                    q.difficulty = q.difficulty.lower()
            if pending:
                db.session.commit()
                print(f'[DB] 已修正 {len(pending)} 道题目的题型/难度值为小写')
        except Exception:
            db.session.rollback()

    # v7.45 起「学分映射启动批量回填」已移出启动路径：经验值表对已有库是空转，
    # 且模糊匹配会给出与教师填写冲突的建议值。改为建课时的建议值，见
    # utils/course_defaults.py 与四条建课路径（course/learning/question/ai routes）。


def capture_offline_baseline(app):
    """离线机第一次启动时记下基线快照，供回本机后导出「老师侧改了什么」。

    已存在则不动（见 capture_baseline 的说明）：每次启动重抓会把上一个离线周期的
    劳动当成基线本身，导出时永远看不见。

    失败不影响启动：基线只关系事后能不能归并，不该让页面因此起不来。
    """
    cfg = app.config
    if not cfg.get('DB_OFFLINE_MODE') or not cfg.get('OFFLINE_BASELINE_ON_START', True):
        return None
    from utils.offline_patch import capture_baseline
    try:
        # 基线必须在 init_database 之后抓：启动自身会提交（机器人账号、内置模板），
        # 那些写在 PG 侧早就存在，当成「老师侧新增」归并回去只会撞主键
        with app.app_context():
            dst, created = capture_baseline(
                str(db.engine.url.database), cfg['OFFLINE_PATCH_DIR'])
        if created:
            logger.info(f'[offline] 已抓离线基线快照：{dst}（本次离线周期的起点）')
        return dst
    except Exception as e:
        logger.warning(f'[offline] 基线快照失败（不影响使用，仅影响事后归并）: {e}')
        return None


__all__ = ['init_database', 'capture_offline_baseline']
