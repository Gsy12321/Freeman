"""自我学习模块 拆分产物（v8.0 Phase A）：子域 governance。

整段搬移自 api/learning_routes.py L9008-L9643（8 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── AI 额度与治理（教师） ──────────────────────

@api_learning_bp.route('/learning/ai-quota', methods=['GET'])
def api_ai_quota_mine():
    """任意登录用户查自己当日 AI 额度"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    return jsonify(get_quota_info(user))

@api_learning_bp.route('/learning/ai-governance/summary', methods=['GET'])
def api_ai_governance_summary():
    """教师端：近 N 天 AI 用量按天聚合 + 额度占用 TOP 用户"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    days = min(max(request.args.get('days', type=int) or 14, 1), 90)
    since = utcnow() - timedelta(days=days)
    logs = AiUsageLog.query.filter(AiUsageLog.created_at >= since).all()
    per_day = defaultdict(lambda: {'total': 0, 'success': 0, 'degraded': 0, 'fail': 0,
                                   'avg_cost_ms': 0, '_sum': 0})
    by_user = defaultdict(int)
    for lg in logs:
        d = per_day[local_date(lg.created_at).isoformat()]
        d['total'] += 1
        d[lg.status if lg.status in ('success', 'degraded', 'fail') else 'fail'] += 1
        d['_sum'] += lg.cost_ms or 0
        by_user[lg.user_id] += 1
    day_list = []
    for day in sorted(per_day):
        v = per_day[day]
        day_list.append({'day': day, 'total': v['total'], 'success': v['success'],
                         'degraded': v['degraded'], 'fail': v['fail'],
                         'avg_cost_ms': round(v['_sum'] / v['total']) if v['total'] else 0})
    top_users = []
    for uid, cnt in sorted(by_user.items(), key=lambda kv: -kv[1])[:10]:
        tu = db.session.get(User, uid)
        quota = db.session.get(AiQuota, uid)
        top_users.append({'user_id': uid,
                          'username': tu.username if tu else str(uid),
                          'calls': cnt,
                          'daily_limit': quota.daily_limit if quota else 30})
    return jsonify({'per_day': day_list, 'top_users': top_users,
                    'total_calls': len(logs), 'days': days})

@api_learning_bp.route('/learning/ai-governance/logs', methods=['GET'])
def api_ai_governance_logs():
    """教师端：AI 调用日志分页明细，可按用户/动作筛"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    page = max(request.args.get('page', type=int) or 1, 1)
    size = min(max(request.args.get('size', type=int) or 20, 1), 100)
    query = AiUsageLog.query
    uid = request.args.get('user_id', type=int)
    action = request.args.get('action')
    if uid:
        query = query.filter(AiUsageLog.user_id == uid)
    if action:
        query = query.filter(AiUsageLog.action.like(f'{action}%'))
    total = query.count()
    rows = query.order_by(AiUsageLog.id.desc()).offset((page - 1) * size).limit(size).all()
    items = [{'id': lg.id, 'user': lg.user.username if lg.user else None,
              'user_id': lg.user_id, 'action': lg.action, 'status': lg.status,
              'cost_ms': lg.cost_ms, 'created_at': iso_local(lg.created_at)}
             for lg in rows]
    return jsonify({'items': items, 'total': total, 'page': page, 'size': size})

def _teacher_roster_student_ids(teacher_id):
    """教师「自己考试/作业名单」中的学生 id 集合（AI 额度调整的授权边界）。

    口径与既有判定完全一致，不新增表、不放宽范围：
      - 考试：ExamStudent，且 Exam.creator_id == teacher_id
      - 作业：HomeworkStudent，且 Homework.teacher_id == teacher_id
    """
    from homework.models import Homework, HomeworkStudent

    ids = set()
    ids.update(r[0] for r in db.session.query(ExamStudent.student_id)
               .join(Exam, Exam.id == ExamStudent.exam_id)
               .filter(Exam.creator_id == teacher_id).all())
    ids.update(r[0] for r in db.session.query(HomeworkStudent.student_id)
               .join(Homework, Homework.id == HomeworkStudent.homework_id)
               .filter(Homework.teacher_id == teacher_id).all())
    return ids

@api_learning_bp.route('/learning/ai-governance/quota/<int:uid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_governance_quota(uid):
    """教师端：调整指定用户的每日 AI 生成上限（仅限本人名单内的学生）"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    target = db.session.get(User, uid)
    if not target:
        return jsonify({'message': '用户不存在'}), 404
    # 越权修复：原实现任何教师可改任何用户（含其他教师）的额度。
    # 收窄为「仅本人考试/作业名单中的学生」，与教学域归属口径一致。
    if target.id not in _teacher_roster_student_ids(user.id):
        return jsonify({'message': '无权调整该用户额度：仅可调整本人考试/作业名单中的学生'}), 403
    data = request.get_json(silent=True) or {}
    try:
        limit = int(data.get('daily_limit'))
    except (TypeError, ValueError):
        return jsonify({'message': 'daily_limit 必须为整数'}), 400
    limit = min(max(limit, 0), 1000)
    quota = db.session.get(AiQuota, uid)
    if quota is None:
        quota = AiQuota(user_id=uid, daily_limit=limit, used_today=0,
                        reset_date=local_today())
        db.session.add(quota)
    else:
        quota.daily_limit = limit
    db.session.commit()
    return jsonify({'message': '已更新', 'user': target.username,
                    'daily_limit': quota.daily_limit})

# ── v7.65 结课归档（「资料空间」新增：学完并及格的专业课程归档 + 本程资料归集）──
#
# 为什么零新表：结课是「掌握度 + 成绩」两个既有事实的派生结论，不是新事实。落一行
# 归档表就得回答「改了权重/重考了试这行要不要跟着变」「课程删了这行怎么办」，而这两个
# 问题在只读聚合下根本不存在。判定门槛走常量单一来源，页面展示什么就按什么判。

# 及格线：课程下可计入考核的平均得分率 ≥60%。刻意与 api.learning_engine.PASS_RATIO
# （0.8，节点小测/终测通过线）分开：那是「一次测验算不算过」，这是「一门课够不够格结课」，
# 共用一个常量会让两处语义互相牵制。
COURSE_PASS_RATIO = 0.6

def _candidate_course_ids(user_id):
    """本人「在修/学过」的课程集合：有掌握度记录的 KP 所属课程 ∪ 有成绩的课程。

    不从 Course 全表起算：主数据是全系统共享的（六大模块同一套表），全表扫会让每个人
    都看到一堆与自己无关的课程。"""
    ids = set()
    rows = (db.session.query(Chapter.course_id)
            .select_from(KnowledgeMastery)
            .join(KnowledgePoint, KnowledgeMastery.knowledge_point_id == KnowledgePoint.id)
            .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
            .filter(KnowledgeMastery.user_id == user_id).distinct().all())
    ids |= {r[0] for r in rows if r[0]}
    exam_ids = {r[0] for r in db.session.query(Result.exam_id)
                .filter(Result.student_id == user_id).all()}
    if exam_ids:
        ids |= {e[0] for e in db.session.query(Exam.course_id)
                .filter(Exam.id.in_(exam_ids), Exam.course_id.isnot(None)).all()}
    from homework.models import Homework, HomeworkSubmission, SubmissionStatusEnum
    hw_ids = {r[0] for r in db.session.query(HomeworkSubmission.homework_id)
              .filter(HomeworkSubmission.student_id == user_id,
                      HomeworkSubmission.status == SubmissionStatusEnum.GRADED).all()}
    if hw_ids:
        ids |= {c[0] for c in db.session.query(Homework.course_id)
                .filter(Homework.id.in_(hw_ids), Homework.course_id.isnot(None)).all()}
    return ids

def _course_exam_grades(user_id, course_ids):
    """{course_id: [考核明细]} —— 本人课程下考试成绩。

    过滤与成绩册 _collect_exam_rates 同口径：非草稿 + 已发布成绩（results_published=False
    时学生侧本就看不到分数，拿它算及格等于用学生看不到的数据判学生）。"""
    if not course_ids:
        return {}
    exams = Exam.query.filter(Exam.course_id.in_(course_ids),
                              Exam.status != ExamStatusEnum.DRAFT,
                              Exam.results_published == True).all()  # noqa: E712
    if not exams:
        return {}
    emap = {e.id: e for e in exams}
    out = defaultdict(list)
    for r in Result.query.filter(Result.exam_id.in_(list(emap)),
                                 Result.student_id == user_id).all():
        if not r.total_score or r.total_score <= 0 or r.score is None:
            continue
        out[emap[r.exam_id].course_id].append({
            'type': 'exam', 'item_id': r.exam_id, 'title': emap[r.exam_id].title,
            'score': round(float(r.score), 2), 'total': round(float(r.total_score), 2),
            'ratio': round(float(r.score) / float(r.total_score), 4),
            'at': iso_local(r.submitted_at)})
    return out

def _course_homework_grades(user_id, course_ids):
    """{course_id: [考核明细]} —— 本人课程下作业成绩（非草稿作业 + 已批改提交）。

    只认 GRADED：submitted 尚未定分，计入会把「没批」误算成「零分」。
    及格判定统一走课程线 60%，不逐条采用作业自身的 pass_score（那是教师对单次
    作业的统计线，与结课线不是同一件事，混用会让一门课的门槛随作业配置飘移）。"""
    if not course_ids:
        return {}
    from homework.models import (Homework, HomeworkSubmission,
                                 HomeworkStatusEnum, SubmissionStatusEnum)
    hws = Homework.query.filter(Homework.course_id.in_(course_ids),
                                Homework.status != HomeworkStatusEnum.DRAFT).all()
    if not hws:
        return {}
    hmap = {h.id: h for h in hws}
    subs = HomeworkSubmission.query.filter(
        HomeworkSubmission.homework_id.in_(list(hmap)),
        HomeworkSubmission.student_id == user_id,
        HomeworkSubmission.status == SubmissionStatusEnum.GRADED).all()
    out = defaultdict(list)
    for s in subs:
        if not s.max_score or s.max_score <= 0 or s.total_score is None:
            continue
        hw = hmap[s.homework_id]
        out[hw.course_id].append({
            'type': 'homework', 'item_id': hw.id, 'title': hw.title,
            'score': round(float(s.total_score), 2), 'total': round(float(s.max_score), 2),
            'ratio': round(float(s.total_score) / float(s.max_score), 4),
            'at': iso_local(s.graded_at or s.submitted_at)})
    return out

def _course_kps(course_ids):
    """{course_id: [KnowledgePoint]} —— 课程下 active 知识点（软删的不算结课缺口）。"""
    if not course_ids:
        return {}
    out = defaultdict(list)
    rows = (KnowledgePoint.query.join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
            .filter(Chapter.course_id.in_(course_ids), KnowledgePoint.status == 'active')
            .all())
    for kp in rows:
        if kp.chapter:
            out[kp.chapter.course_id].append(kp)
    return out

def _course_material_counts(user_id, course_ids):
    """{course_id: 本程资料份数}：走资料所挂 KP 的课程链反查，一次 group_by 批量。

    结课档案本身不挂 KP（knowledge_point_id 为空），所以不会被计进本程资料——
    否则「导出档案 → 份数+1 → 再导出」会自增，属自喂。"""
    if not course_ids:
        return {}
    rows = (db.session.query(Chapter.course_id, func.count(StudyMaterial.id))
            .join(KnowledgePoint, KnowledgePoint.chapter_id == Chapter.id)
            .join(StudyMaterial, StudyMaterial.knowledge_point_id == KnowledgePoint.id)
            .filter(StudyMaterial.user_id == user_id,
                    StudyMaterial.status == 'active',
                    Chapter.course_id.in_(course_ids))
            .group_by(Chapter.course_id).all())
    return {r[0]: r[1] for r in rows if r[0]}

def _course_completion(user_id, course_id, kps, mastery_map, grades, material_count):
    """单门课结课判定 → dict。口径：
      学完 = 本人有掌握度记录的那些 KP，原始 level 全部 >= eng.MASTERED_LEVEL(80)；
      及格 = 可计入考核（考试+作业）平均得分率 >= COURSE_PASS_RATIO(0.6)，且至少有一项。

    掌握度用原始值而不用衰减展示值：结课是历史事实，不该因为半年没复习而「被退课」；
    页面上同时下发 mastery_shown（衰减后），让人看见现在的真实水位。"""
    learned = [kp for kp in kps if kp.id in mastery_map]
    raws = [mastery_map[kp.id][0] for kp in learned]
    shown = [mastery_map[kp.id][1] for kp in learned]
    unmet = sum(1 for v in raws if v < eng.MASTERED_LEVEL)
    ratios = [g['ratio'] for g in grades]
    pass_ratio = round(sum(ratios) / len(ratios), 4) if ratios else None
    done_ok = bool(learned) and unmet == 0
    pass_ok = bool(ratios) and pass_ratio >= COURSE_PASS_RATIO
    gaps = []
    if not learned:
        gaps.append('本课程还没有你的知识点掌握记录')
    elif unmet:
        gaps.append('%d 个已学知识点未达 %d%% 掌握门槛' % (unmet, round(eng.MASTERED_LEVEL)))
    if not ratios:
        gaps.append('本课程下没有可计入的考试/作业成绩（未发布或未批改不计）')
    elif pass_ratio < COURSE_PASS_RATIO:
        gaps.append('平均得分率 %.1f%% 未达 %d%% 及格线'
                    % (pass_ratio * 100, round(COURSE_PASS_RATIO * 100)))
    course = db.session.get(Course, course_id)
    major = course.major if course else None
    return {
        'course_id': course_id,
        'course_name': course.name if course else '已删除课程',
        'major_id': major.id if major else None,
        'major_name': major.name if major else '未分类',
        'kp_total': len(kps), 'kp_learned': len(learned), 'kp_unmet': unmet,
        'mastery_avg': round(sum(shown) / len(shown), 1) if shown else 0.0,
        'mastery_min': round(min(shown), 1) if shown else 0.0,
        'grade_count': len(grades), 'pass_ratio': pass_ratio,
        'last_grade_at': max((g['at'] for g in grades if g['at']), default=None),
        'material_count': material_count,
        'done_ok': done_ok, 'pass_ok': pass_ok,
        'completed': done_ok and pass_ok,
        'gaps': gaps,
    }

def _mastery_pair_map(user_id, kp_ids):
    """{kp_id: (原始 level, 衰减后展示值, 最近验证时间)} —— 一次 IN 批量防逐条查。

    同时保留原始值与展示值：结课判定看原始值（历史事实），页面水位线看展示值。
    形状是既有 (raw, shown) 二元组的超集，_course_completion 只取 [0]/[1] 不受影响。"""
    ids = [k for k in set(kp_ids) if k]
    if not ids:
        return {}
    now = utcnow()
    out = {}
    for m in KnowledgeMastery.query.filter(KnowledgeMastery.user_id == user_id,
                                           KnowledgeMastery.knowledge_point_id.in_(ids)).all():
        out[m.knowledge_point_id] = (float(m.level or 0),
                                     eng.decayed_level(m.level, m.last_verified_at, now),
                                     iso_local(m.last_verified_at))
    return out

def _course_bundle(user_id, course_id):
    """单门课的结课计算包：判定摘要 + 考核明细 + KP 明细 + 本程资料。

    详情端点与归档端点共用，保证「页面上看到的」与「导出档案里的」是同一份数。"""
    kps = _course_kps({course_id}).get(course_id, [])
    kp_ids = [kp.id for kp in kps]
    mastery_map = _mastery_pair_map(user_id, kp_ids)
    exam_g = _course_exam_grades(user_id, {course_id}).get(course_id, [])
    hw_g = _course_homework_grades(user_id, {course_id}).get(course_id, [])
    grades = sorted(exam_g + hw_g, key=lambda g: g['at'] or '', reverse=True)
    mat_count = _course_material_counts(user_id, {course_id}).get(course_id, 0)
    info = _course_completion(user_id, course_id, kps, mastery_map, grades, mat_count)
    kp_rows = []
    for kp in kps:
        raw, shown, verified = mastery_map.get(kp.id, (None, None, None))
        kp_rows.append({
            'id': kp.id, 'name': kp.name,
            'chapter': kp.chapter.name if kp.chapter else None,
            'difficulty': kp.difficulty,
            'level_raw': raw, 'level_shown': shown, 'last_verified_at': verified,
            'learned': kp.id in mastery_map,
        })
    materials = []
    if kp_ids:
        kname = {kp.id: kp.name for kp in kps}
        for m in (StudyMaterial.query
                  .filter(StudyMaterial.user_id == user_id,
                          StudyMaterial.status == 'active',
                          StudyMaterial.knowledge_point_id.in_(kp_ids))
                  .order_by(StudyMaterial.created_at.desc()).limit(200).all()):
            materials.append({
                'id': m.id, 'title': m.title, 'kind': m.kind, 'source': m.source,
                'subject': m.subject, 'knowledge_point_id': m.knowledge_point_id,
                'kp_name': kname.get(m.knowledge_point_id),
                'attachment_count': len(m.attachment_json or []),
                'created_at': iso_local(m.created_at),
            })
    return info, grades, kp_rows, materials

@api_learning_bp.route('/learning/completed-courses', methods=['GET'])
def api_completed_courses_list():
    """结课归档列表：completed（双门槛均过）+ pending（差在哪）两组 + 未归类资料数。

    pending 也下发是刻意的：只给结果不给出路，用户面对「没结课」无从行动；
    gaps 里的中文缺口说明直接告诉他是差掌握度还是差成绩。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    ids = _candidate_course_ids(user.id)
    completed, pending = [], []
    if ids:
        kps_map = _course_kps(ids)
        all_kp_ids = {kp.id for lst in kps_map.values() for kp in lst}
        mastery_map = _mastery_pair_map(user.id, all_kp_ids)
        exam_g = _course_exam_grades(user.id, ids)
        hw_g = _course_homework_grades(user.id, ids)
        mat_map = _course_material_counts(user.id, ids)
        for cid in ids:
            grades = sorted(exam_g.get(cid, []) + hw_g.get(cid, []),
                            key=lambda g: g['at'] or '', reverse=True)
            info = _course_completion(user.id, cid, kps_map.get(cid, []), mastery_map,
                                      grades, mat_map.get(cid, 0))
            (completed if info['completed'] else pending).append(info)
    completed.sort(key=lambda x: x['last_grade_at'] or '', reverse=True)
    pending.sort(key=lambda x: (-x['kp_learned'], x['course_name']))
    untagged = db.session.query(func.count(StudyMaterial.id)).filter(
        StudyMaterial.user_id == user.id, StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.is_(None),
        # 结课档案不挂 KP（防本程份数自喂），但也不该被算进「待补挂」——
        # 它本来就是课程维度的产物，否则每导一次档案提醒条就 +1，越导越假
        ~StudyMaterial.title.like('结课档案·%')).scalar() or 0
    return jsonify({
        'completed': completed, 'pending': pending,
        'totals': {'completed': len(completed), 'pending': len(pending)},
        'untagged_count': untagged,
        'mastery_line': eng.MASTERED_LEVEL, 'pass_line': COURSE_PASS_RATIO,
    })

@api_learning_bp.route('/learning/completed-courses/<int:course_id>', methods=['GET'])
def api_completed_course_detail(course_id):
    """单门课档案详情：判定摘要 + 考核明细 + KP 掌握度明细 + 本程资料列表。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if course_id not in _candidate_course_ids(user.id):
        return jsonify({'message': '课程不存在或与你无学习关联'}), 404
    info, grades, kp_rows, materials = _course_bundle(user.id, course_id)
    return jsonify({'course': info, 'grades': grades, 'kps': kp_rows, 'materials': materials})

def _course_archive_markdown(info, grades, kp_rows, materials):
    """结课档案 Markdown：概览 / 考核明细 / 知识点明细 / 本程资料 四段。"""
    lines = [
        '# 结课档案 · %s' % info['course_name'],
        '',
        '> 归档时间：%s ｜ 专业：%s ｜ 判定口径：已学知识点原始掌握度全 ≥ %d%%，'
        '可计入考核平均得分率 ≥ %d%%'
        % (fmt_local(utcnow()), info['major_name'],
           round(eng.MASTERED_LEVEL), round(COURSE_PASS_RATIO * 100)),
        '',
        '## 课程概览',
        '',
        '| 项目 | 数值 |',
        '| --- | --- |',
        '| 知识点（已学/总数） | %d / %d |' % (info['kp_learned'], info['kp_total']),
        '| 平均掌握度（当前） | %.1f%% |' % info['mastery_avg'],
        '| 最低掌握度（当前） | %.1f%% |' % info['mastery_min'],
        '| 可计入考核项 | %d 项 |' % info['grade_count'],
        '| 平均得分率 | %s |' % ('%.1f%%' % (info['pass_ratio'] * 100) if info['pass_ratio'] is not None else '—'),
        '| 本程资料 | %d 份 |' % info['material_count'],
    ]
    lines += ['', '## 考核明细', '']
    if grades:
        lines += ['| 类型 | 名称 | 得分 | 得分率 | 时间 |', '| --- | --- | --- | --- | --- |']
        for g in grades:
            lines.append('| %s | %s | %.2f / %.2f | %.1f%% | %s |' % (
                '考试' if g['type'] == 'exam' else '作业', g['title'],
                g['score'], g['total'], g['ratio'] * 100, g['at'] or '—'))
    else:
        lines.append('（无可计入的考核成绩）')
    lines += ['', '## 知识点掌握度明细', '']
    if kp_rows:
        lines += ['| 章节 | 知识点 | 原始掌握度 | 当前掌握度 | 最近验证 |',
                  '| --- | --- | --- | --- | --- |']
        for r in kp_rows:
            lines.append('| %s | %s | %s | %s | %s |' % (
                r['chapter'] or '—', r['name'],
                ('%.1f%%' % r['level_raw']) if r['level_raw'] is not None else '未学',
                ('%.1f%%' % r['level_shown']) if r['level_shown'] is not None else '—',
                (r['last_verified_at'] or '')[:10] or '—'))
    else:
        lines.append('（本课程下暂无 active 知识点）')
    lines += ['', '## 本程资料', '']
    if materials:
        _kind_label = {'video_script': '视频脚本', 'mindmap': '思维导图', 'lecture': '讲义',
                       'summary': '摘要', 'quiz': '练习题集', 'lesson_plan': '教案', 'manual': '手写'}
        lines += ['| 标题 | 类型 | 关联知识点 | 时间 |', '| --- | --- | --- | --- |']
        for m in materials:
            lines.append('| %s | %s | %s | %s |' % (
                m['title'], _kind_label.get(m['kind'], m['kind']),
                m['kp_name'] or '—', (m['created_at'] or '')[:10] or '—'))
    else:
        lines.append('（本课程下暂无归档资料）')
    lines.append('')
    return '\n'.join(lines)

@api_learning_bp.route('/learning/completed-courses/<int:course_id>/archive-doc', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_completed_course_archive(course_id):
    """导出结课档案 Markdown，落库为一条个人资料（kind=summary，可在资料库点开/编辑）。

    幂等按 (user_id, title) 匹配 active 记录做覆盖更新，重复导出不堆文件；
    不挂 knowledge_point_id：档案是课程维度的产物，挂回 KP 会被 _course_material_counts
    计入本程资料，形成「导出→份数+1→再导出」的自喂。
    被举报下架（status=removed）的旧档案不参与匹配——下架内容不借导出复活，
    用户会拿到一份新档案，旧行维持下架态等待原有处置流程。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if course_id not in _candidate_course_ids(user.id):
        return jsonify({'message': '课程不存在或与你无学习关联'}), 404
    info, grades, kp_rows, materials = _course_bundle(user.id, course_id)
    if not info['completed']:
        return jsonify({'message': '未达结课门槛，暂不能归档', 'gaps': info['gaps']}), 400
    md = _course_archive_markdown(info, grades, kp_rows, materials)
    title = ('结课档案·%s' % info['course_name'])[:200]
    existing = StudyMaterial.query.filter_by(user_id=user.id, title=title, status='active').first()
    if existing:
        existing.content = md
        db.session.commit()
        return jsonify({'message': '结课档案已更新', 'material_id': existing.id, 'created': False})
    mat = StudyMaterial(user_id=user.id, title=title, content=md,
                        kind='summary', source='manual',
                        subject=(info['major_name'] or '')[:50] or None)
    db.session.add(mat)
    db.session.commit()
    return jsonify({'message': '结课档案已生成并归档到资料库', 'material_id': mat.id, 'created': True})

# ── v7.67 规划应用→跨模块只读联动引导条（不新建事实，答题自动核销走既有链路）──

@api_learning_bp.route('/learning/active-plan-context', methods=['GET'])
def api_active_plan_context():
    """当前生效学习计划的只读摘要：供在线考试/作业练习/错题本页顶引导条。

    拍板口径：规划应用后其他模块只展示关联引导、不代建考试/作业；多个 active
    取最近创建的一份；practice 任务的答题推进已由 eng.auto_complete_tasks 在
    答题链路里自动核销，本端点只读不算第二套账。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = StudyPlan.query.filter_by(user_id=user.id, status='active') \
        .order_by(StudyPlan.id.desc()).first()
    if not plan:
        return jsonify({'has_plan': False})
    tasks = plan.tasks or []
    kp_ids, kps = set(), []
    for t in tasks:
        kp = t.knowledge_point
        if kp and kp.id not in kp_ids:
            kp_ids.add(kp.id)
            kps.append({'id': kp.id, 'name': kp.name})
    practice = [t for t in tasks if t.task_type == 'practice']
    return jsonify({
        'has_plan': True,
        'plan_id': plan.id,
        'title': plan.title,
        'end_date': str(plan.end_date) if plan.end_date else None,
        'task_total': len(tasks),
        'task_done': sum(1 for t in tasks if t.status == 'done'),
        'practice_total': len(practice),
        'practice_done': sum(1 for t in practice if t.status == 'done'),
        'kp_count': len(kps),
        'kps': kps[:8],
    })