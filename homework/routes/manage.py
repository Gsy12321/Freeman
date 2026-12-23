"""作业中心 拆分产物（v8.0 Phase A）：子域 manage。

整段搬移自 homework/routes.py L140-L2973（16 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


def _parse_deadline(value):
    if not value:
        return None
    try:
        return parse_dt(value)
    except Exception:
        return False

def _apply_common_fields(hw, data):
    """草稿/已发布共用可改字段；返回错误消息串或 None。"""
    if 'title' in data:
        title = str(data.get('title') or '').strip()
        if not title:
            return '标题不能为空'
        hw.title = title[:200]
    if 'description' in data:
        hw.description = str(data.get('description') or '')[:20000]
    # v5.21 课程归属（可空，成绩册聚合用）；v7.47 起走统一的三级级联校验
    if 'course_id' in data:
        try:
            scope = normalize_scope(None, data.get('course_id'), None)
        except ValueError as e:
            return str(e)
        hw.course_id = scope['course_id']
    for flag in ('allow_late', 'allow_resubmit', 'allow_revision'):
        if flag in data:
            setattr(hw, flag, bool(data[flag]))
    if 'remind_before' in data:
        try:
            hw.remind_before = min(max(int(data['remind_before']), 0), 7 * 24 * 60)
        except (TypeError, ValueError):
            return 'remind_before 须为 0~10080 的分钟数'
    if 'pass_score' in data:
        ps = data.get('pass_score')
        if ps is None or ps == '':
            hw.pass_score = None
        else:
            try:
                ps = float(ps)
            except (TypeError, ValueError):
                return 'pass_score 须为数字或留空'
            if ps < 0:
                return 'pass_score 不能为负'
            hw.pass_score = round(ps, 2)
    if 'is_group' in data:
        hw.is_group = bool(data['is_group'])
    # v5.11 迟交扣分 / 匿名批改 / 乱序开关 / 分级提醒
    if 'late_penalty_pct' in data:
        try:
            hw.late_penalty_pct = min(max(float(data['late_penalty_pct']), 0.0), 100.0)
        except (TypeError, ValueError):
            return 'late_penalty_pct 须为 0~100 的数字'
    for flag in ('blind_grading', 'shuffle_questions', 'shuffle_options'):
        if flag in data:
            setattr(hw, flag, bool(data[flag]))
    if 'remind_levels' in data:
        levels = data.get('remind_levels')
        if levels in (None, ''):
            hw.remind_levels_json = None
        elif not isinstance(levels, list):
            return 'remind_levels 须为列表或留空'
        else:
            cleaned = []
            for lv in levels:
                if not isinstance(lv, dict):
                    return 'remind_levels 元素须为 {minutes, label}'
                try:
                    m = min(max(int(lv.get('minutes')), 0), 7 * 24 * 60)
                except (TypeError, ValueError):
                    return 'remind_levels.minutes 须为 0~10080 分钟'
                cleaned.append({'minutes': m, 'label': str(lv.get('label') or '')[:20]})
            hw.remind_levels_json = cleaned
    # v5.14 多种评分制：仅显示层，不改分数/账本口径
    if 'grade_mode' in data:
        gm = str(data.get('grade_mode') or 'numeric').strip().lower()
        if gm not in ('numeric', 'level', 'comment'):
            return 'grade_mode 须为 numeric/level/comment'
        hw.grade_mode = gm
    if 'grade_scale' in data:
        sc = data.get('grade_scale')
        if sc in (None, ''):
            hw.grade_scale_json = None
        elif not isinstance(sc, list):
            return 'grade_scale 须为列表或留空'
        else:
            cleaned = []
            for it in sc:
                if not isinstance(it, dict):
                    return 'grade_scale 元素须为 {label, min}'
                try:
                    mv = float(it.get('min'))
                except (TypeError, ValueError):
                    return 'grade_scale.min 须为数字（得分率 0~1）'
                cleaned.append({'label': str(it.get('label') or '')[:12],
                                'min': round(mv, 4)})
            hw.grade_scale_json = cleaned
    # v5.15 评分量规：关联本教师的量规（可置空解除）；不改判分口径
    if 'rubric_id' in data:
        rid = data.get('rubric_id')
        if rid in (None, ''):
            hw.rubric_id = None
        else:
            try:
                rid = int(rid)
            except (TypeError, ValueError):
                return 'rubric_id 须为整数或留空'
            rb = db.session.get(HomeworkRubric, rid)
            if not rb or rb.teacher_id != hw.teacher_id:
                return '量规不存在或不属于你'
            hw.rubric_id = rid
    # v5.16 作答防作弊监测开关（仅记录事件、不强制交卷）
    if 'enable_monitor' in data:
        hw.enable_monitor = bool(data['enable_monitor'])
    return None

def _apply_groups(hw, groups):
    """整体替换小组名单（仅小组作业）；返回错误串或 None。

    groups: [{'name': str, 'student_ids': [int]}]
    同一名学生只能在一个小组内；自动同步到 HomeworkStudent。
    """
    if hw.status != HomeworkStatusEnum.DRAFT:
        return '已发布作业不可再调整小组'
    if not isinstance(groups, list) or not groups:
        return '小组作业至少需要 1 个小组'
    # 收集所有学生 id
    all_ids = []
    for g in groups:
        name = str(g.get('name') or '').strip()[:100] or '未命名小组'
        sids = g.get('student_ids') or []
        for sid in sids:
            try:
                all_ids.append(int(sid))
            except (TypeError, ValueError):
                return 'student_ids 须为整数列表'
    if not all_ids:
        return '每个小组至少需要 1 名学生'
    if len(all_ids) != len(set(all_ids)):
        return '同一名学生不能重复加入多个小组'
    valid = {u.id for u in User.query.filter(
        User.id.in_(all_ids), User.role == 'student').all()}
    missing = [i for i in all_ids if i not in valid]
    if missing:
        return f'学生不存在：{missing}'

    # 重建小组
    hw.groups.clear()
    db.session.flush()
    for g in groups:
        name = str(g.get('name') or '').strip()[:100] or '未命名小组'
        grp = HomeworkGroup(name=name)
        for sid in g.get('student_ids') or []:
            grp.members.append(HomeworkGroupMember(student_id=int(sid)))
        hw.groups.append(grp)
    db.session.flush()
    sync_roster_from_groups(hw)
    return None

def _apply_roster(hw, student_ids):
    """整体替换发布名单；返回错误串或 None。"""
    ids = []
    for x in student_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            return 'student_ids 须为整数列表'
    if not ids:
        return '发布名单不能为空'
    valid = {u.id for u in User.query.filter(
        User.id.in_(ids), User.role == 'student').all()}
    missing = [i for i in ids if i not in valid]
    if missing:
        return f'学生不存在：{missing}'
    keep = set(ids)
    for hs in list(hw.hw_students):
        if hs.student_id not in keep:
            db.session.delete(hs)
            keep_existing = True
    existing = {hs.student_id for hs in hw.hw_students}
    for sid in ids:
        if sid not in existing:
            db.session.add(HomeworkStudent(homework_id=hw.id, student_id=sid))
    return None

# ═══════════════════════ 列表 / 详情 ═══════════════════════

@homework_bp.route('/homeworks', methods=['GET'])
def api_list():
    user, err = require_login()
    if err:
        return err
    if user.is_teacher():
        q = Homework.query.filter_by(teacher_id=user.id)
        status = request.args.get('status')
        if status in HomeworkStatusEnum.ALL:
            q = q.filter(Homework.status == status)
        rows = q.order_by(Homework.id.desc()).all()
        counts = {}
        if rows:
            from sqlalchemy import func
            subq = (db.session.query(HomeworkSubmission.homework_id,
                                     func.count(HomeworkSubmission.id))
                    .filter(HomeworkSubmission.homework_id.in_([h.id for h in rows]),
                            HomeworkSubmission.status != SubmissionStatusEnum.DRAFT)
                    .group_by(HomeworkSubmission.homework_id).all())
            counts = {hid: n for hid, n in subq}
        items = [h.to_dict(for_teacher=True,
                           stats={'submitted_count': counts.get(h.id, 0),
                                  'student_count': len(h.hw_students)}) for h in rows]
        return jsonify({'items': items, 'is_teacher': True})
    # 学生：名单内 + 非草稿
    hw_ids = [hs.homework_id for hs in HomeworkStudent.query.filter_by(student_id=user.id).all()]
    rows = (Homework.query.filter(Homework.id.in_(hw_ids),
                                  Homework.status != HomeworkStatusEnum.DRAFT)
            .order_by(Homework.deadline.asc()).all()) if hw_ids else []
    mine = {s.homework_id: s for s in HomeworkSubmission.query.filter(
        HomeworkSubmission.homework_id.in_([h.id for h in rows]),
        HomeworkSubmission.student_id == user.id).all()} if rows else {}
    items = []
    for h in rows:
        d = h.to_dict()
        sub = mine.get(h.id)
        d['my_submission'] = sub.to_dict() if sub else None
        items.append(d)
    return jsonify({'items': items, 'is_teacher': False})

@homework_bp.route('/homeworks/<int:hw_id>', methods=['GET'])
def api_detail(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw:
        return jsonify({'message': '作业不存在'}), 404
    if hw.teacher_id == user.id and user.is_teacher():
        d = hw.to_dict(for_teacher=True,
                       stats={'submitted_count': sum(1 for s in hw.submissions
                                                     if s.status != SubmissionStatusEnum.DRAFT),
                              'student_count': len(hw.hw_students)})
        d['questions'] = [_question_payload(hq, True) for hq in
                          sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id))]
        d['student_ids'] = [hs.student_id for hs in hw.hw_students]
        d['groups'] = [g.to_dict() for g in hw.groups]
        return jsonify(d)
    if hw.status == HomeworkStatusEnum.DRAFT or not _in_roster(hw, user.id):
        return jsonify({'message': '作业不存在或未对你开放'}), 404
    d = hw.to_dict()
    if hw.hw_type == HomeworkTypeEnum.QUESTION_SET:
        d['questions'] = [_question_payload(hq, False) for hq in
                          sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id))]
    sub = _my_submission(hw, user.id)
    d['my_submission'] = sub.to_dict() if sub else None
    if hw.is_group:
        grp = get_student_group(hw, user.id)
        d['my_group'] = grp.to_dict() if grp else None
    return jsonify(d)

# ═══════════════════════ 教师：创建 / 编辑 / 删除 ═══════════════════════

@homework_bp.route('/homeworks', methods=['POST'])
def api_create():
    user, err = require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '标题不能为空'}), 400
    hw_type = data.get('hw_type') or HomeworkTypeEnum.QUESTION_SET
    if hw_type not in HomeworkTypeEnum.ALL:
        return jsonify({'message': 'hw_type 须为 question_set/open'}), 400
    deadline = _parse_deadline(data.get('deadline'))
    if deadline is False:
        return jsonify({'message': '时间格式错误'}), 400
    # deadline 为 None 表示不设截止时间（可选，永不过期）

    hw = Homework(title=title[:200], description=str(data.get('description') or ''),
                  hw_type=hw_type, teacher_id=user.id, deadline=deadline, status=HomeworkStatusEnum.DRAFT)
    msg = _apply_common_fields(hw, data)
    if msg:
        return jsonify({'message': msg}), 400
    db.session.add(hw)
    db.session.flush()

    if hw_type == HomeworkTypeEnum.QUESTION_SET:
        msg = _apply_questions(hw, data.get('questions'))
        if msg:
            db.session.rollback()
            return jsonify({'message': msg}), 400
    if data.get('student_ids') is not None:
        msg = _apply_roster(hw, data.get('student_ids'))
        if msg:
            db.session.rollback()
            return jsonify({'message': msg}), 400
    if hw.is_group and data.get('groups') is not None:
        msg = _apply_groups(hw, data.get('groups'))
        if msg:
            db.session.rollback()
            return jsonify({'message': msg}), 400
    db.session.commit()
    return jsonify({'message': '作业草稿已创建', 'homework': hw.to_dict(for_teacher=True)}), 201

def _apply_questions(hw, questions):
    """整体替换题目清单（仅草稿可用）；返回错误串或 None。"""
    if not isinstance(questions, list) or not questions:
        return '题集式作业至少选择 1 道题'
    if len(questions) > 100:
        return '题目数量上限 100'
    qids = []
    for item in questions:
        try:
            qid = int(item.get('question_id'))
        except (TypeError, ValueError, AttributeError):
            return 'question_id 无效'
        qids.append(qid)
    qmap = {q.id: q for q in Question.query.filter(Question.id.in_(qids)).all()}
    missing = [x for x in qids if x not in qmap]
    if missing:
        return f'题目不存在：{missing}'
    hw.hw_questions.clear()
    db.session.flush()   # 先落删除，避免同复合主键先插后删冲突
    for i, item in enumerate(questions):
        try:
            score = float(item.get('score', 1.0))
        except (TypeError, ValueError):
            return 'score 须为数字'
        if not (0 < score <= 100):
            return '每题分值须在 (0, 100] 区间'
        db.session.add(HomeworkQuestion(
            homework_id=hw.id, question_id=int(item.get('question_id')),
            score=score, order=i))
    return None

@homework_bp.route('/homeworks/<int:hw_id>', methods=['PUT'])
def api_update(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    msg = _apply_common_fields(hw, data)
    if msg:
        return jsonify({'message': msg}), 400

    if 'deadline' in data:
        deadline = _parse_deadline(data.get('deadline'))
        if deadline is False:
            return jsonify({'message': '时间格式错误'}), 400
        # deadline 为 None：取消截止时间（改为不限期）
        if hw.deadline != deadline:
            hw.deadline = deadline
            if deadline and not hw.is_expired:
                hw.reminded_at = None   # 改期至未来：允许重新提醒
    if hw.status == HomeworkStatusEnum.DRAFT:
        # 草稿：全量可改（题目清单仅限题集式）
        if 'hw_type' in data and data['hw_type'] != hw.hw_type:
            if data['hw_type'] not in HomeworkTypeEnum.ALL:
                return jsonify({'message': 'hw_type 须为 question_set/open'}), 400
            hw.hw_type = data['hw_type']
        if hw.hw_type == HomeworkTypeEnum.QUESTION_SET and data.get('questions') is not None:
            msg = _apply_questions(hw, data['questions'])
            if msg:
                return jsonify({'message': msg}), 400
        if data.get('student_ids') is not None:
            msg = _apply_roster(hw, data.get('student_ids'))
            if msg:
                return jsonify({'message': msg}), 400
        if hw.is_group and data.get('groups') is not None:
            msg = _apply_groups(hw, data.get('groups'))
            if msg:
                return jsonify({'message': msg}), 400
        if not hw.is_group:
            # 切回非小组：清空小组与提交的 group_id 关联
            for g in list(hw.groups):
                db.session.delete(g)
    else:
        # 已发布/已关闭：题目清单锁定，仅名单可调
        if data.get('student_ids') is not None:
            msg = _apply_roster(hw, data['student_ids'])
            if msg:
                return jsonify({'message': msg}), 400
            # 名单收缩：已退出学生的草稿提交一并清理（已提交的保留供留档）
            in_roster = {hs.student_id for hs in hw.hw_students}
            for sub in list(hw.submissions):
                if sub.student_id not in in_roster and sub.status == SubmissionStatusEnum.DRAFT:
                    db.session.delete(sub)
    db.session.commit()
    return jsonify({'message': '已保存', 'homework': hw.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>', methods=['DELETE'])
def api_delete(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.status != HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '仅草稿可删除；已发布作业请用关闭/撤回'}), 400
    db.session.delete(hw)
    db.session.commit()
    return jsonify({'message': '已删除'})

# ═══════════════════════ 发布 / 关闭 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/publish', methods=['POST'])
def api_publish(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.status != HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '仅草稿可发布'}), 400
    if hw.hw_type == HomeworkTypeEnum.QUESTION_SET and not hw.hw_questions:
        return jsonify({'message': '题集式作业须先选题'}), 400
    if hw.hw_type == HomeworkTypeEnum.OPEN and not (hw.description or '').strip():
        return jsonify({'message': '开放式作业须填写作业说明'}), 400
    if hw.is_expired:
        return jsonify({'message': '截止时间已过，请先修改截止时间'}), 400
    if not hw.hw_students:
        return jsonify({'message': '发布名单为空'}), 400
    if hw.is_group and not hw.groups:
        return jsonify({'message': '小组作业须先创建小组'}), 400

    hw.status = HomeworkStatusEnum.PUBLISHED
    hw.published_at = utcnow()
    hw.reminded_at = None
    title = '新作业发布'
    due_txt = f'截止 {iso_local(hw.deadline)}' if hw.deadline else '无截止时间（随到随做）'
    content = f'老师发布了作业《{hw.title}》，{due_txt}，请及时完成。'
    n = notify_homework_students(hw, title, content)
    db.session.commit()
    # v5.8：发布时为名单学生创建当日 DailyTask（非关键路径）
    try:
        from homework.services import _create_daily_tasks_for_homework
        _create_daily_tasks_for_homework(hw)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.debug('[homework] 发布时创建每日任务失败（非关键）', exc_info=True)
    return jsonify({'message': f'已发布并通知 {n} 名学生',
                    'homework': hw.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>/close', methods=['POST'])
def api_close(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '仅已发布作业可关闭'}), 400
    hw.status = HomeworkStatusEnum.CLOSED
    notify_homework_students(hw, '作业已关闭', f'作业《{hw.title}》已被老师关闭，不再接收提交。')
    db.session.commit()
    return jsonify({'message': '已关闭', 'homework': hw.to_dict(for_teacher=True)})

# ═══════════════════════ 教师：催交 / 统计 / 导出 / 复制 / 随机抽题 ═══════════════════════

def _compute_stats(hw):
    """作业成绩聚合：提交率/批改进度/分数分布/及格率/优秀率（仅计已批改）。"""
    subs = [s for s in hw.submissions if s.status != SubmissionStatusEnum.DRAFT]
    graded = [s for s in subs if s.status == SubmissionStatusEnum.GRADED]
    scores = [s.total_score for s in graded if s.total_score is not None]
    full = hw.max_score()
    if full is None:
        fulls = [s.max_score for s in graded if s.max_score]
        full = round(sum(fulls) / len(fulls), 2) if fulls else None
    student_count = len(hw.hw_students)
    submitted = len(subs)
    st = {'student_count': student_count,
          'submitted_count': submitted,
          'submitted_rate': round(submitted / student_count * 100, 1) if student_count else 0.0,
          'graded_count': len(graded),
          'pending_count': submitted - len(graded),
          'full_score': full,
          'avg_score': round(sum(scores) / len(scores), 2) if scores else None,
          'max_score_value': round(max(scores), 2) if scores else None,
          'min_score_value': round(min(scores), 2) if scores else None}
    st['pass_rate'] = (round(sum(1 for s in scores if s >= hw.pass_score) / len(scores) * 100, 1)
                       if hw.pass_score is not None and scores else None)
    st['excellent_rate'] = (round(sum(1 for s in scores if s >= full * 0.9) / len(scores) * 100, 1)
                            if full and scores else None)
    return st

@homework_bp.route('/homeworks/<int:hw_id>/stats', methods=['GET'])
def api_stats(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    return jsonify({'homework': hw.to_dict(for_teacher=True), 'stats': _compute_stats(hw)})

@homework_bp.route('/homeworks/analytics', methods=['GET'])
@limiter.limit('60/minute')
def api_class_analytics():
    """v5.18 跨作业学情分析看板（教师）：完成率/得分趋势/知识点薄弱热力/每题得分率+区分度。

    只读聚合，不改判分与账本口径；可选 ?homework_id= 限定单份作业。"""
    user, err = require_teacher()
    if err:
        return err
    q = Homework.query.filter(Homework.teacher_id == user.id,
                              Homework.status != HomeworkStatusEnum.DRAFT)
    hw_filter = request.args.get('homework_id', type=int)
    if hw_filter:
        q = q.filter(Homework.id == hw_filter)
    hws = q.order_by(Homework.id.asc()).all()
    return jsonify(build_class_analytics(hws))

@homework_bp.route('/homeworks/<int:hw_id>/urge', methods=['POST'])
@limiter.limit('30/minute')
def api_urge(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '仅已发布作业可催交'}), 400
    n = notify_homework_students(hw, '作业催交提醒',
                                 f'老师提醒：作业《{hw.title}》你尚未提交，请尽快完成。',
                                 only_unsubmitted=True)
    db.session.commit()
    if n == 0:
        return jsonify({'message': '全部学生已提交，无需催交', 'urged': 0})
    return jsonify({'message': f'已提醒 {n} 名未交学生', 'urged': n})

@homework_bp.route('/homeworks/<int:hw_id>/export', methods=['GET'])
def api_export(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    subs = [s for s in hw.submissions if s.status != SubmissionStatusEnum.DRAFT]
    subs.sort(key=lambda s: (s.student.username or '') if s.student else '')
    label = {SubmissionStatusEnum.SUBMITTED: '待批改', SubmissionStatusEnum.GRADED: '已批改',
             SubmissionStatusEnum.RETURNED: '待订正'}
    buf = io.StringIO()
    buf.write('\ufeff')   # BOM 让 Excel 正确识别 UTF-8
    w = csv.writer(buf)
    w.writerow(['学生', '状态', '版本', '是否迟交', '提交时间', '得分', '满分', '评语'])
    for s in subs:
        w.writerow([s.student.username if s.student else s.student_id,
                    label.get(s.status, s.status), s.version or 1,
                    '是' if s.is_late else '否',
                    iso_local(s.submitted_at) if s.submitted_at else '',
                    '' if s.total_score is None else s.total_score,
                    '' if s.max_score is None else s.max_score,
                    (s.comment or '').replace('\n', ' ')])
    submitted_ids = {s.student_id for s in subs}
    for hs in hw.hw_students:
        if hs.student_id not in submitted_ids:
            w.writerow([hs.student.username if hs.student else hs.student_id,
                        '未提交', '', '', '', '', '', ''])
    fname = f'homework_{hw.id}_scores.csv'
    return Response(buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{fname}"'})

@homework_bp.route('/homeworks/<int:hw_id>/copy', methods=['POST'])
def api_copy(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    new = Homework(title=(hw.title[:190] + '（副本）'), description=hw.description or '',
                   hw_type=hw.hw_type, teacher_id=user.id, status=HomeworkStatusEnum.DRAFT,
                   deadline=hw.deadline, allow_late=hw.allow_late,
                   allow_resubmit=hw.allow_resubmit, remind_before=hw.remind_before or 0,
                   pass_score=hw.pass_score,
                   late_penalty_pct=hw.late_penalty_pct or 0.0, blind_grading=hw.blind_grading,
                   shuffle_questions=hw.shuffle_questions, shuffle_options=hw.shuffle_options,
                   remind_levels_json=hw.remind_levels_json)
    # 参考资料：复制一份物理文件并换 stored_name，避免两个作业共享同一文件互相删毁
    if hw.reference_json and hw.reference_json.get('stored_name'):
        src = hw.reference_json['stored_name']
        src_path = os.path.join(_UPLOAD_DIR, src)
        if os.path.exists(src_path):
            new_stored = f'hwref_{uuid.uuid4().hex}{os.path.splitext(src)[1]}'
            shutil.copyfile(src_path, os.path.join(_UPLOAD_DIR, new_stored))
            new.reference_json = {**hw.reference_json, 'stored_name': new_stored}
    db.session.add(new)
    db.session.flush()
    for hq in sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id)):
        db.session.add(HomeworkQuestion(homework_id=new.id, question_id=hq.question_id,
                                        score=hq.score, order=hq.order))
    for hs in hw.hw_students:
        db.session.add(HomeworkStudent(homework_id=new.id, student_id=hs.student_id))
    db.session.commit()
    return jsonify({'message': '已复制为草稿', 'homework': new.to_dict(for_teacher=True)}), 201

# ── 学生：本周作业清单 ──

@homework_bp.route('/homeworks/weekly', methods=['GET'])
def api_weekly_homeworks():
    """学生本周作业清单：按发布时间聚合，供「我的本周作业」视图。"""
    user, err = require_login()
    if err:
        return err
    from datetime import datetime, timedelta
    # week_start：本周一 00:00（本地）
    now = utcnow()
    weekday = now.weekday()  # 周一=0
    week_start = (now - timedelta(days=weekday)).replace(hour=0, minute=0, second=0, microsecond=0)
    week_end = week_start + timedelta(days=7)
    # 取本周内发布的、在名单中的作业
    hws = Homework.query.join(HomeworkStudent, HomeworkStudent.homework_id == Homework.id) \
        .filter(HomeworkStudent.student_id == user.id,
                Homework.status == HomeworkStatusEnum.PUBLISHED,
                Homework.published_at >= week_start,
                Homework.published_at < week_end).all()
    items = []
    for hw in hws:
        sub = _my_submission(hw, user.id)
        items.append({
            'id': hw.id, 'title': hw.title, 'hw_type': hw.hw_type,
            'teacher_name': hw.teacher.username if hw.teacher else '',
            'has_deadline': hw.deadline is not None,
            'published_at': iso_local(hw.published_at),
            'deadline': iso_local(hw.deadline) if hw.deadline else None,
            'is_expired': hw.is_expired,
            'submitted': sub is not None and sub.status in (
                SubmissionStatusEnum.SUBMITTED, SubmissionStatusEnum.GRADED),
            'graded': sub is not None and sub.status == SubmissionStatusEnum.GRADED,
            'total_score': sub.total_score if sub and sub.status == SubmissionStatusEnum.GRADED else None,
            'series_id': hw.series_id,
        })
    return jsonify({'week_start': iso_local(week_start),
                    'week_end': iso_local(week_end),
                    'items': items})

@homework_bp.route('/homeworks/center', methods=['GET'])
@limiter.limit('60/minute')
def api_homework_center():
    """v5.13 作业中心/待办看板（学生）：跨本人相关全部作业（发布名单含小组）的只读聚合。

    每项返回 `{id,title,hw_type,deadline,has_deadline,status_of_me,days_left,total_score,max_score,
    is_late,can_submit}`，按「待交且临近截止」优先排序（待交→待批→已批，组内按剩余天数升序）。
    另附 `score_trend`（历次已批作业得分率序列）与 `stats`（待交/临近截止/待批/已批 计数）。
    不改判分与成绩口径（分数口径与 `to_dict` 一致：仅已批改可见总分）。"""
    user, err = require_login()
    if err:
        return err
    if user.is_teacher():
        return jsonify({'message': '作业中心仅对学生开放'}), 403
    now = utcnow()
    hws = (Homework.query.join(HomeworkStudent, HomeworkStudent.homework_id == Homework.id)
           .filter(HomeworkStudent.student_id == user.id,
                   Homework.status != HomeworkStatusEnum.DRAFT).all())
    items = []
    trend_src = []
    for hw in hws:
        sub = _my_submission(hw, user.id)
        if sub is None or sub.status == SubmissionStatusEnum.DRAFT:
            status_me = 'unsubmitted'
        elif sub.status == SubmissionStatusEnum.SUBMITTED:
            status_me = 'submitted'
        elif sub.status == SubmissionStatusEnum.RETURNED:
            status_me = 'returned'
        else:
            status_me = 'graded'
        days_left = (round((hw.deadline - now).total_seconds() / 86400.0, 2)
                     if hw.deadline else None)
        max_sc = (sub.max_score if (sub and sub.max_score is not None) else hw.max_score())
        can_submit = (status_me == 'unsubmitted'
                      and (hw.deadline is None or hw.deadline >= now or bool(hw.allow_late))
                      and hw.status == HomeworkStatusEnum.PUBLISHED)
        # v5.17 退回订正：教师已授权重交，不受截止限制
        if status_me == 'returned' and hw.status == HomeworkStatusEnum.PUBLISHED:
            can_submit = True
        # v5.14 多种评分制：显示层派生（不改 total_score 数值口径，仅影响呈现）
        gmode = (getattr(hw, 'grade_mode', 'numeric') or 'numeric')
        gdisp = None
        if status_me in ('graded', 'returned') and sub:
            if gmode == 'level':
                ratio = (sub.total_score / max_sc) if (max_sc and sub.total_score is not None) else None
                gdisp = hw.level_for_ratio(ratio) if ratio is not None else None
            elif gmode == 'comment':
                gdisp = sub.comment or ''
            else:
                gdisp = sub.total_score
        vis_total = (None if (gmode == 'comment' and status_me in ('graded', 'returned'))
                     else (sub.total_score if status_me in ('graded', 'returned') else None))
        items.append({'id': hw.id, 'title': hw.title, 'hw_type': str(hw.hw_type),
                      'teacher_name': hw.teacher.username if hw.teacher else '',
                      'deadline': iso_local(hw.deadline) if hw.deadline else None,
                      'has_deadline': hw.deadline is not None,
                      'is_expired': bool(hw.is_expired), 'allow_late': bool(hw.allow_late),
                      'status_of_me': status_me, 'days_left': days_left,
                      'total_score': vis_total,
                      'grade_mode': gmode, 'grade_display': gdisp,
                      'max_score': max_sc,
                      'is_late': bool(sub.is_late) if sub else False,
                      'can_submit': can_submit, 'sub_id': sub.id if sub else None})
        if status_me == 'graded' and sub and sub.total_score is not None:
            trend_src.append({'homework_id': hw.id, 'title': hw.title,
                              'total_score': sub.total_score, 'max_score': max_sc,
                              'graded_at': sub.graded_at})
    items.sort(key=lambda it: ({'unsubmitted': 0, 'returned': 1, 'submitted': 2, 'graded': 3}[it['status_of_me']],
                                it['days_left'] if it['days_left'] is not None else float('inf')))
    stats = {'unsubmitted': sum(1 for it in items if it['status_of_me'] == 'unsubmitted'),
             'returned': sum(1 for it in items if it['status_of_me'] == 'returned'),
             'submitted': sum(1 for it in items if it['status_of_me'] == 'submitted'),
             'graded': sum(1 for it in items if it['status_of_me'] == 'graded'),
             'due_soon': sum(1 for it in items if it['status_of_me'] == 'unsubmitted'
                             and it['days_left'] is not None and 0 <= it['days_left'] <= 3)}
    trend_src.sort(key=lambda x: x['graded_at'] or now)
    score_trend = [{'homework_id': t['homework_id'], 'title': t['title'],
                    'total_score': t['total_score'], 'max_score': t['max_score'],
                    'ratio': (round(t['total_score'] / t['max_score'], 4) if t['max_score'] else None),
                    'graded_at': iso_local(t['graded_at']) if t['graded_at'] else None}
                   for t in trend_src]
    return jsonify({'items': items, 'total': len(items), 'stats': stats,
                    'score_trend': score_trend})

# ═══════════════ v5.16 作答防作弊监测（只记不拦，不强制交卷）═══════════════

@homework_bp.route('/homeworks/<int:hw_id>/proctor', methods=['POST'])
@limiter.limit('60/minute')
def api_proctor_report(hw_id):
    """学生作答监测上报：记录一条异常行为事件（tab_switch|blur|paste|copy）。

    仅当作业开启 enable_monitor 时落库；未开启则空操作（不影响作答）。
    与考试不同：只记录、不强制交卷、不影响判分。无提交时先建 DRAFT 承载事件。
    """
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or not _in_roster(hw, user.id):
        return jsonify({'message': '作业不存在或未对你发布'}), 404
    if hw.status != HomeworkStatusEnum.PUBLISHED:
        return jsonify({'message': '作业未发布'}), 400
    if not hw.enable_monitor:
        return jsonify({'message': '本作业未开启监测', 'recorded': 0}), 200
    data = request.get_json(silent=True) or {}
    etype = str(data.get('type') or '').strip().lower()
    if etype not in ProctorEventTypeEnum.ALL:
        return jsonify({'message': '非法事件类型'}), 400
    sub = _my_submission(hw, user.id)
    if sub is None:
        sub = HomeworkSubmission(homework_id=hw.id, student_id=user.id,
                                 status=SubmissionStatusEnum.DRAFT)
        if hw.is_group:
            grp = get_student_group(hw, user.id)
            if grp:
                sub.group_id = grp.id
        db.session.add(sub)
        db.session.flush()
    db.session.add(HomeworkProctorEvent(homework_id=hw.id, submission_id=sub.id,
                                        student_id=user.id, type=etype, at=utcnow()))
    db.session.commit()
    return jsonify({'message': '已记录', 'recorded': 1}), 201

@homework_bp.route('/homeworks/<int:hw_id>/monitor', methods=['GET'])
def api_monitor(hw_id):
    """教师监测看板：逐生聚合异常事件计数/时间线（按总数降序）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    events = (HomeworkProctorEvent.query.filter_by(homework_id=hw.id)
              .order_by(HomeworkProctorEvent.at.asc()).all())
    by_student = {}
    for ev in events:
        rec = by_student.setdefault(ev.student_id, {
            'student_id': ev.student_id,
            'username': ev.student.username if ev.student else None,
            'counts': {t: 0 for t in ProctorEventTypeEnum.ALL},
            'total': 0, 'timeline': []})
        rec['counts'][ev.type] = rec['counts'].get(ev.type, 0) + 1
        rec['total'] += 1
        rec['timeline'].append({'type': ev.type, 'at': iso_local(ev.at)})
    students = sorted(by_student.values(), key=lambda x: x['total'], reverse=True)
    return jsonify({
        'homework': {'id': hw.id, 'title': hw.title, 'status': hw.status,
                     'enable_monitor': bool(hw.enable_monitor)},
        'summary': {'students_with_events': len(students), 'total_events': len(events)},
        'event_types': list(ProctorEventTypeEnum.ALL),
        'students': students,
    })