# -*- coding: utf-8 -*-
"""agent 生成作业队列（v8.17 P1-4）：受理即返回，后台线程回填产物。

生成是本域唯一「动辄 180 秒」的 AI 路径（`config.AI_DOC_TIMEOUT`）。此前
`agent_generate` 同步跑完再返回，前端只能把超时放宽到 190 秒——区间里的每一次
长文档都会变成「前端报失败、服务端照常落稿」，用户刷新后看到一份凭空多出来的
草稿（评估文档 P0-3/P1-4 记录的那类投诉）。本模块把这条路径拆成两段：

1. **受理**（请求线程）：校验形态/主题/额度 → 落「生成中」占位产物 + 作业行 →
   立即返回 `job_id`；
2. **生产**（后台线程）：抢占 pending→running → 调 `agent.engine.generate_content`
   → 回填占位产物正文 → 扣额度、记用量、发通知。

三条口径与 `ai_service/material_queue.py` 对齐（那套队列已在生产跑了一年多）：
按状态条件 UPDATE 抢占（多 worker 不双生成）、异常回炉计 attempts（超限 failed
终态）、**额度不足留队不计 attempts**（次日额度惰性重置后自动续跑，半途作废才是
真浪费）。

不同之处只有一处，也是本域自建队列而不是复用 `material_gen_job` 的原因：那张表
由 ai_service 自己消费、写的是 `study_material`，而 Agent 产物必须写
`agent_artifact`（门 20：产出必经暂存区）。让 ai_service 反向 import agent 会给
「底层 → 业务」的倒挂再挂一条（门 13 红线），故作业表与线程都住在本域。

写库一律经 `agent/store.py`：本文件只排序、串线程、决定「谁先跑」。
"""
import threading
import time

from utils.logger import logger

# 后台线程轮询间隔（秒）：受理时 wake() 会立即打断等待，这个间隔只兜「崩溃后
# pending 重放」与「额度恢复后自动续跑」两种场景
DEFAULT_INTERVAL = 5.0
# 单轮最多领几份：一份最长 180 秒，领太多会让后到的用户排在别人长文档后面
BATCH_LIMIT = 3

_wake = threading.Event()
_stop = threading.Event()
_thread = None
_thread_lock = threading.Lock()

# _run_one 的三态回执：done=已出成品，retry=回炉待重试，blocked=额度不足留队
_R_DONE, _R_RETRY, _R_BLOCKED = 'done', 'retry', 'blocked'


def wake():
    """提醒后台线程立即排空（受理新作业后调用）。"""
    _wake.set()


def enqueue(user, agent, kind, topic, subject=None, difficulty=None,
            conversation_id=None):
    """受理一次生成：校验 + 额度 + 占位产物 + 作业行。返回 dict。

    返回 {'ok': True, 'job': ..., 'artifact': ..., 'trimmed': n}，或
    {'ok': False, 'code': ..., 'message': ...}（routes 直接按 code 透传）。

    校验放在这里而不是路由：同步端点与后台队列必须同一套口径，否则「同步能生成、
    异步回 400」这类分裂迟早出现。
    """
    from ai_service import MATERIAL_TEMPLATES, check_ai_quota
    from agent.models import ARTIFACT_EXTRA_KINDS
    from agent.store import create_gen_job

    kind = str(kind or 'advice').strip()[:20]
    if kind not in MATERIAL_TEMPLATES and kind not in ARTIFACT_EXTRA_KINDS:
        return {'ok': False, 'code': 400, 'message': '未知的生成形态'}
    topic = str(topic or '').strip()[:500]
    if not topic and kind not in ('advice', 'report'):
        return {'ok': False, 'code': 400, 'message': '请输入生成主题'}
    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return {'ok': False, 'code': 429,
                'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}

    job, a = create_gen_job(user, agent, kind, topic, subject=subject,
                            difficulty=difficulty,
                            conversation_id=conversation_id,
                            origin='chat' if conversation_id else 'oneshot')
    from agent.store import artifact_to_dict, gen_job_to_dict
    wake()
    return {'ok': True, 'job': gen_job_to_dict(job),
            'artifact': artifact_to_dict(a, generating=True),
            'trimmed': getattr(a, 'trimmed', 0) or 0}


def run_now(job_id):
    """同步模式：抢占并在**当前线程**跑完一份作业。返回 dict 供 routes 透传。

    与后台线程共用 `_run_one`，所以「同步返回的内容」与「异步回填的内容」是同一
    条产线出的，不会出现两套提示语/两套降级口径。
    """
    from agent.store import claim_gen_job, get_gen_job_by_id, gen_job_to_dict
    if not claim_gen_job(job_id):
        return {'ok': False, 'code': 409, 'message': '作业已被处理'}
    out = _run_one(job_id)
    job = get_gen_job_by_id(job_id)
    if out.get('artifact') is not None:
        return {'ok': True, 'degraded': bool(out.get('degraded')),
                'artifact': out['artifact'], 'job': gen_job_to_dict(job)}
    if out['status'] == _R_BLOCKED:
        return {'ok': False, 'code': 429,
                'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}
    return {'ok': False, 'code': 500, 'message': 'AI 服务暂不可用，请稍后重试'}


def _notify_ready(user_id, job, artifact):
    """成品通知（降级不发：给用户一条“已生成”的伪成功消息比不发更坑，v7.18）。"""
    from agent.store import artifact_kind_name
    from utils.notify import create_notification
    try:
        create_notification(
            user_id, '%s已生成' % artifact_kind_name(job.kind),
            '「%s」已进 Agent 暂存区，可导出到电脑或存入资料空间。' % artifact.title[:40],
            type='success', related_type='agent', related_id=artifact.id)
    except Exception:
        from database import db
        db.session.rollback()
        logger.exception('[agent-queue] 生成通知失败 artifact_id=%s', artifact.id)


def _run_one(job_id):
    """跑一份作业并回填产物。返回 {'status', 'degraded', 'artifact'}。

    额度在受理时查过一次，这里**再查一次**：排队期间别人可能把额度用完，此时留队
    等次日惰性重置，而不是把一次明知会失败的外呼打出去。
    """
    from database import db
    from database.models import User
    from agent.engine import generate_content
    from agent.models import AgentProfile, GEN_RUNNING
    from agent.store import (fail_gen_job, finish_gen_job, get_gen_job_by_id,
                             hold_gen_job)

    job = get_gen_job_by_id(job_id)
    if job is None or job.status != GEN_RUNNING:
        return {'status': _R_DONE}            # 已被清理/取消，视作处理完
    user = db.session.get(User, job.user_id)
    agent = db.session.get(AgentProfile, job.agent_id)
    if user is None or agent is None:
        fail_gen_job(job, '用户或 Agent 不存在')
        return {'status': _R_DONE}

    from ai_service import check_ai_quota, log_ai_usage
    allowed, _quota = check_ai_quota(user)
    if not allowed:
        hold_gen_job(job, '今日 AI 额度已用完，恢复后自动继续')
        return {'status': _R_BLOCKED}

    kind = job.kind
    t0 = time.perf_counter()
    try:
        out = generate_content(user, agent, kind, job.topic, job.subject,
                               job.difficulty)
    except Exception:
        logger.exception('[agent-queue] 生成异常 job_id=%s', job_id)
        db.session.rollback()
        log_ai_usage(user.id, 'agent_generate:' + kind, 'fail',
                     (time.perf_counter() - t0) * 1000)
        db.session.commit()
        fresh = get_gen_job_by_id(job_id)
        if fresh is not None:                 # 行已被删（删 Agent 级联）就不写回状态
            fail_gen_job(fresh, 'AI 调用异常')
        return {'status': _R_RETRY}

    # 生成期间用户可能已丢弃产物/取消作业（产物丢弃会连带置 cancelled）：
    # 结果照旧记用量（外呼真实发生过），但不往一份已丢弃的产物里回填正文
    db.session.expire_all()
    fresh = get_gen_job_by_id(job_id)
    if fresh is None or fresh.status != GEN_RUNNING:
        log_ai_usage(user.id, 'agent_generate:' + kind,
                     'degraded' if out['degraded'] else 'success',
                     (time.perf_counter() - t0) * 1000)
        db.session.commit()
        logger.info('[agent-queue] 作业在处理中被取消 job_id=%s', job_id)
        return {'status': _R_DONE, 'degraded': out['degraded'], 'artifact': None}

    artifact = finish_gen_job(fresh, out['title'], out['content'], out['note'])
    # 降级成稿不扣额度（与对话链路 `_settle` 同口径）：用户拿到的是框架大纲/规则
    # 建议兜底的稿子，却被告知额度用掉一次属于「降级发伪成功」的变体
    if not out['degraded']:
        from ai_service import charge_ai_quota
        charge_ai_quota(user)
    log_ai_usage(user.id, 'agent_generate:' + kind,
                 'degraded' if out['degraded'] else 'success',
                 (time.perf_counter() - t0) * 1000)
    db.session.commit()
    if artifact is not None and not out['degraded']:
        _notify_ready(user.id, fresh, artifact)
    return {'status': _R_DONE, 'degraded': out['degraded'], 'artifact': artifact}


def process_agent_jobs(limit=None):
    """排空一轮队列（在 app_context 内调用）。返回本轮出成品条数。

    轮次开头复位残留 running（上次崩溃/重启遗留），抢占保证不双生成；额度不足
    立即收轮——继续逐条查门禁只会空转。
    """
    from agent.store import claim_gen_job, pending_gen_job_ids, reset_running_gen_jobs
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        limit = BATCH_LIMIT
    reset_running_gen_jobs()
    done = 0
    for jid in pending_gen_job_ids(limit):
        if _stop.is_set():
            break
        if not claim_gen_job(jid):
            continue
        out = _run_one(jid)
        if out['status'] == _R_DONE and out.get('artifact') is not None:
            done += 1
        elif out['status'] == _R_BLOCKED:
            break
    return done


def job_progress(user, jid):
    """轮询用：作业状态 + 产物（正文随 done 一起回，避免前端再拉一次详情）。"""
    from agent.store import gen_job_to_dict, get_gen_job
    job = get_gen_job(user, jid)
    if job is None:
        return None
    return gen_job_to_dict(job, with_artifact=True)


def cancel(user, jid):
    """取消排队中的作业（running 的不可取消，理由见 store.cancel_gen_job）。"""
    from agent.store import cancel_gen_job
    return cancel_gen_job(user, jid)


# ── 后台线程装配（与 material_queue/oj.queue 同款 daemon 线程，不引外部 MQ）──
def _loop(app, interval):
    while not _stop.is_set():
        _wake.wait(timeout=interval)
        _wake.clear()
        if _stop.is_set():
            break
        with app.app_context():
            try:
                process_agent_jobs()
            except Exception:
                logger.exception('[agent-queue] 后台生成轮异常')
                try:
                    from database import db
                    db.session.rollback()
                except Exception:
                    pass


def start_agent_queue(app, interval=None):
    """启动后台生成线程（幂等：重复调用不重复启动）。"""
    global _thread
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop.clear()
        _thread = threading.Thread(target=_loop,
                                   args=(app, interval or DEFAULT_INTERVAL),
                                   daemon=True, name='agent-gen-queue')
        _thread.start()
        logger.info('[agent-queue] 后台生成线程已启动（间隔 %ss）',
                    interval or DEFAULT_INTERVAL)


def stop_agent_queue():
    """停线程（worker 收到 Ctrl+C 时用；daemon 线程本会随进程退出）。"""
    global _thread
    _stop.set()
    _wake.set()
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout=2)
    _thread = None
