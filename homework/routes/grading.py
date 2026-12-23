"""作业中心 拆分产物（v8.0 Phase A）：子域 grading。

整段搬移自 homework/routes.py L83-L2435（22 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


def _notify_graded(hw, sub, msg):
    """批改完成通知：个人作业通知本人；小组作业通知全组成员。"""
    if sub.group_id and sub.group:
        for m in sub.group.members:
            create_notification(m.student_id, '作业已批改', msg,
                                type='success', related_type='homework',
                                related_id=hw.id, commit=False)
    else:
        create_notification(sub.student_id, '作业已批改', msg,
                            type='success', related_type='homework', related_id=hw.id)

def _notify_returned(hw, sub, msg):
    """v5.17 退回订正通知：个人作业通知本人；小组作业通知全组成员（与批改口径一致）。"""
    if sub.group_id and sub.group:
        for m in sub.group.members:
            create_notification(m.student_id, '作业被退回订正', msg,
                                type='warning', related_type='homework',
                                related_id=hw.id, commit=False)
    else:
        create_notification(sub.student_id, '作业被退回订正', msg,
                            type='warning', related_type='homework', related_id=hw.id)

def _normalize_rubric_scores(rubric, raw):
    """按量规维度将提交的逐维度分归一为 [{index,label,score}]；返回 (list, err_str)。

    raw 可为 {index:score} 字典或 [{index,label,score}] 列表；score 限 [0, dim.max_score]。
    仅用于快照与“合计建议分”，不参与 total_score 推导。
    """
    dims = rubric.dimensions()
    by_index = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                by_index[int(k)] = v
            except (TypeError, ValueError):
                return None, 'rubric_scores 键须为维度索引'
    elif isinstance(raw, list):
        for i, it in enumerate(raw):
            if isinstance(it, dict):
                idx = it.get('index', i)
                try:
                    by_index[int(idx)] = it.get('score')
                except (TypeError, ValueError):
                    return None, 'rubric_scores.index 须为整数'
    else:
        return None, 'rubric_scores 须为对象或列表'
    out = []
    for i, d in enumerate(dims):
        if i not in by_index:
            continue
        sv = by_index[i]
        if sv is None or sv == '':
            continue
        try:
            sv = float(sv)
        except (TypeError, ValueError):
            return None, f'维度「{d.get("label")}」得分须为数字'
        mx = float(d.get('max_score') or 0)
        if sv < 0 or sv > mx:
            return None, f'维度「{d.get("label")}」得分须在 0~{mx} 之间'
        out.append({'index': i, 'label': d.get('label'), 'score': round(sv, 2)})
    return out, None

@homework_bp.route('/homeworks/<int:hw_id>/ai_review', methods=['GET'])
def api_class_review_get(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    rec = _get_class_review(hw)
    return jsonify({'exists': bool(rec), 'review': rec.to_dict() if rec else None})

@homework_bp.route('/homeworks/<int:hw_id>/ai_review', methods=['POST'])
@limiter.limit('6/minute')
def api_class_review_generate(hw_id):
    """生成/刷新班级共性分析（统计始终可用，AI 失败降级规则讲评）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    result = build_class_review(hw)
    rec = upsert_ai_review(hw, 'class', result, user.id)
    message = ('AI 服务暂不可用，已生成规则版讲评（统计数据完整）'
               if rec.degraded else '班级 AI 讲评已生成')
    if not result['stats']['submitted']:
        message = '暂无学生提交，已生成提交情况提醒'
    return jsonify({'message': message, 'degraded': bool(rec.degraded),
                    'review': rec.to_dict()})

@homework_bp.route('/homeworks/<int:hw_id>/ai_review/publish', methods=['POST'])
def api_class_review_publish(hw_id):
    """班级讲评发布/撤回：发布后学生端 result 才可见。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    rec = _get_class_review(hw)
    if not rec:
        return jsonify({'message': '请先生成班级 AI 讲评'}), 404
    data = request.get_json(silent=True) or {}
    published = bool(data.get('published', True))
    rec.published_at = utcnow() if published else None
    db.session.commit()
    return jsonify({'message': '已发布给学生' if published else '已撤回，学生不可见',
                    'review': rec.to_dict()})

def _award_grade_bonus_safe(hw, sub):
    """批改完成按得分率补发质量积分（非关键路径，失败不阻断批改响应）。"""
    try:
        from homework.services import award_homework_grade_bonus
        award_homework_grade_bonus(hw, sub)
    except Exception:
        logger.exception('[homework] 批改积分入账失败（非关键）hw=%s sub=%s', hw.id, sub.id)

# ═══════════════════════ 教师：提交列表 / 批改 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/submissions', methods=['GET'])
def api_submissions(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    subs = [s for s in hw.submissions if s.status != SubmissionStatusEnum.DRAFT]
    subs.sort(key=lambda s: (s.status != SubmissionStatusEnum.SUBMITTED, s.id), reverse=False)
    submitted_ids = {s.student_id for s in subs}
    not_submitted = [{'student_id': hs.student_id,
                      'username': hs.student.username if hs.student else ''}
                     for hs in hw.hw_students if hs.student_id not in submitted_ids]
    blind = blind_active(hw)
    items = [s.to_dict(for_teacher=True) for s in subs]
    if blind:   # v5.11 匿名批改：批完前隐藏身份（不泄露真名/student_id）
        for s, d in zip(subs, items):
            d['username'] = blind_label(hw, s)
            d['student_id'] = None
            d['blind'] = True
        not_submitted = [{'student_id': None, 'username': '未提交'}] * len(not_submitted)
    return jsonify({'items': items,
                    'not_submitted': not_submitted,
                    'blind': blind,
                    'student_count': len(hw.hw_students),
                    'groups': [g.to_dict() for g in hw.groups]})

@homework_bp.route('/homeworks/grading-queue', methods=['GET'])
@limiter.limit('60/minute')
def api_grading_queue():
    """v5.12 批改工作台：跨该教师所有已发布作业聚合待批（SUBMITTED）提交。

    只读不改判分口径；`pending` 为题集式待人工题数（开放式为 0 但 hw_type=open 仍需整体给分）。
    尊重匿名批改（blind_grading）：批完前隐去真名/student_id。可选按作业过滤 + 分页。
    """
    user, err = require_teacher()
    if err:
        return err
    hws = (Homework.query.filter(Homework.teacher_id == user.id,
                                 Homework.status != HomeworkStatusEnum.DRAFT)
           .order_by(Homework.id.desc()).all())
    hw_filter = request.args.get('homework_id', type=int)
    try:
        page = max(1, request.args.get('page', 1, type=int))
        size = min(200, max(1, request.args.get('size', 100, type=int)))
    except (TypeError, ValueError):
        page, size = 1, 100

    rows = []            # (submitted_at_key, item_dict)
    per_hw = []          # 每作业进度
    graded_total = 0
    pending_total = 0
    for hw in hws:
        submitted = [s for s in hw.submissions if s.status != SubmissionStatusEnum.DRAFT]
        graded = [s for s in submitted if s.status == SubmissionStatusEnum.GRADED]
        to_grade = [s for s in submitted if s.status == SubmissionStatusEnum.SUBMITTED]
        graded_total += len(graded)
        pending_total += len(to_grade)
        per_hw.append({'id': hw.id, 'title': hw.title, 'hw_type': str(hw.hw_type),
                       'submitted': len(submitted), 'graded': len(graded), 'pending': len(to_grade)})
        if hw_filter and hw.id != hw_filter:
            continue
        blind = blind_active(hw)
        for s in to_grade:
            pend = sum(1 for a in s.answers if a.needs_manual_grade and a.manual_score is None)
            item = {'sub_id': s.id, 'homework_id': hw.id, 'homework_title': hw.title,
                    'hw_type': str(hw.hw_type), 'student_id': (None if blind else s.student_id),
                    'username': (blind_label(hw, s) if blind else
                                 (s.student.username if s.student else '')),
                    'blind': blind,
                    'submitted_at': iso_local(s.submitted_at) if s.submitted_at else None,
                    'pending': pend, 'max_score': s.max_score, 'is_late': bool(s.is_late)}
            rows.append(((s.submitted_at.timestamp() if s.submitted_at else 0), item))
    rows.sort(key=lambda x: x[0])            # 按提交时间升序（先交先批）
    items = [it for _, it in rows]
    total = len(items)
    start = (page - 1) * size
    paged = items[start:start + size]
    return jsonify({'items': paged, 'total': total, 'page': page, 'size': size,
                    'stats': {'pending_total': pending_total, 'graded_total': graded_total},
                    'homeworks': per_hw})

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>', methods=['GET'])
def api_grade_view(hw_id, sub_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    return jsonify(_grade_payload(hw, sub))

def _grade_payload(hw, sub):
    hq_map = {hq.question_id: hq for hq in hw.hw_questions}
    rec = HomeworkAiReview.query.filter_by(
        homework_id=hw.id, scope_key=f'sub:{sub.id}').first()
    sub_d = sub.to_dict(for_teacher=True)
    blind = blind_active(hw)
    if blind:   # v5.11 匿名批改：批改视图同样隐去真名，批改仍走 sub_id
        sub_d['username'] = blind_label(hw, sub)
        sub_d['student_id'] = None
        sub_d['blind'] = True
    return {'homework': hw.to_dict(for_teacher=True),
            'submission': sub_d,
            'blind': blind,
            'rubric': hw.rubric.to_dict() if hw.rubric else None,
            'answers': [a.to_dict(for_teacher=True,
                                  max_score=hq_map[a.question_id].score if a.question_id in hq_map else None)
                        for a in sub.answers],
            'questions': [_question_payload(hq, True) for hq in
                          sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id))],
            'ai_review': rec.to_dict() if rec else None,
            'peer_review': peer_review_received(sub)}

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>', methods=['POST'])
def api_grade_submit(hw_id, sub_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    if sub.status == SubmissionStatusEnum.DRAFT:
        return jsonify({'message': '学生尚未提交'}), 400
    was_graded = sub.status == SubmissionStatusEnum.GRADED  # v5.2：仅首次转 GRADED 触发学习闭环

    data = request.get_json(silent=True) or {}

    # v5.15 评分量规：逐维度得分快照（可选，仅记录/建议，不改 total_score/manual_score）
    if 'rubric_scores' in data:
        if hw.rubric is None:
            return jsonify({'message': '本作业未关联量规'}), 400
        rs, rerr = _normalize_rubric_scores(hw.rubric, data.get('rubric_scores'))
        if rerr:
            return jsonify({'message': rerr}), 400
        sub.rubric_scores_json = rs

    # 开放式：无逐题作答行，整体给一个总分（score 缺省则只存评语、保持待批）
    if hw.hw_type == HomeworkTypeEnum.OPEN:
        if 'comment' in data:
            sub.comment = str(data.get('comment') or '')[:5000]
        score = data.get('score')
        if score is None or score == '':
            db.session.commit()
            return jsonify({'message': '已保存评语', 'graded': False, 'pending_manual': 1,
                            'submission': sub.to_dict(for_teacher=True)})
        try:
            score = float(score)
        except (TypeError, ValueError):
            return jsonify({'message': '分数须为数字'}), 400
        full = data.get('max_score')
        try:
            full = float(full) if full not in (None, '') else 100.0
        except (TypeError, ValueError):
            full = 100.0
        if full <= 0:
            full = 100.0
        if not (0 <= score <= full):
            return jsonify({'message': f'分数须在 0~{full} 之间'}), 400
        sub.total_score = round(score, 2)
        sub.max_score = round(full, 2)
        sub.status = SubmissionStatusEnum.GRADED
        sub.graded_by = user.id
        sub.graded_at = utcnow()
        apply_late_penalty(hw, sub)   # v5.11 迟交扣分（转 GRADED 收口）
        msg = f'《{hw.title}》成绩已公布：{sub.total_score} 分（满分 {sub.max_score}）。'
        _notify_graded(hw, sub, msg)
        db.session.commit()
        if not was_graded:
            _award_grade_bonus_safe(hw, sub)
        return jsonify({'message': '已批改完成', 'graded': True, 'pending_manual': 0,
                        'submission': sub.to_dict(for_teacher=True)})

    hq_map = {hq.question_id: hq for hq in hw.hw_questions}
    amap = {a.id: a for a in sub.answers}
    applied = 0
    for item in data.get('answers') or []:
        a = amap.get(item.get('answer_id'))
        if not a:
            continue
        score = item.get('score')
        if score is not None and score != '':
            try:
                score = float(score)
            except (TypeError, ValueError):
                return jsonify({'message': f'题目 {a.question_id} 分数须为数字'}), 400
            full = (hq_map[a.question_id].score if a.question_id in hq_map else None) or 100.0
            if not (0 <= score <= full):
                return jsonify({'message': f'题目 {a.question_id} 分数须在 0~{full} 之间'}), 400
            a.manual_score = round(score, 2)
        comment = item.get('comment')
        if comment is not None:
            a.comment = str(comment)[:2000]
        applied += 1
    if 'comment' in data:
        sub.comment = str(data.get('comment') or '')[:5000]

    earned, max_total, pending = recompute_total(sub)
    if pending == 0:
        apply_late_penalty(hw, sub)   # v5.11 迟交扣分（转 GRADED 收口，先扣后播报）
        earned = sub.total_score
        sub.status = SubmissionStatusEnum.GRADED
        sub.graded_by = user.id
        sub.graded_at = utcnow()
        msg = (f'《{hw.title}》成绩已公布：{earned} 分'
               + (f'（满分 {max_total}）' if max_total else '') + '。')
        _notify_graded(hw, sub, msg)
    db.session.commit()
    if pending == 0 and not was_graded:
        # v5.2 学习闭环：人工判分部分错题收录 + 掌握度（首次转 GRADED 才触发，防重复收录）
        try:
            from homework.services import sync_learning_effects
            sync_learning_effects(hw, sub, scope='final')
        except Exception:
            logger.exception('[homework] 学习闭环联动失败（非关键）hw=%s sub=%s', hw.id, sub.id)
        # v5.10 批改完成：按得分率补发作业质量积分（独立幂等键）
        _award_grade_bonus_safe(hw, sub)
    return jsonify({'message': '已批改完成' if pending == 0 else f'已保存给分（仍有 {pending} 题待批）',
                    'graded': pending == 0, 'pending_manual': pending,
                    'submission': sub.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>/return', methods=['POST'])
def api_grade_return(hw_id, sub_id):
    """v5.17 教师将已批改提交退回订正（需作业开启 allow_revision）。

    区别 allow_resubmit（截止前自由覆盖）：本动作发生在批改之后，置 status=returned
    并落退回意见，通知学生重交。账务护栏：重交重批沿用既有幂等键
    （homework-submit/homework-grade 不含轮次）天然不二次发分，质量分不补差。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if not hw.allow_revision:
        return jsonify({'message': '本作业未开启订正重做'}), 400
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    if sub.status != SubmissionStatusEnum.GRADED:
        return jsonify({'message': '仅已批改的提交可退回订正'}), 400
    data = request.get_json(silent=True) or {}
    reason = str(data.get('reason') or '').strip()[:2000]
    if reason:
        sub.comment = reason
    sub.status = SubmissionStatusEnum.RETURNED
    db.session.commit()
    msg = f'《{hw.title}》已被老师退回订正' + (f'：{reason}' if reason else '，请查看反馈后重新提交。')
    _notify_returned(hw, sub, msg)
    db.session.commit()
    return jsonify({'message': '已退回订正', 'submission': sub.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/redo', methods=['GET'])
def api_homework_redo():
    """v5.17 学生待订正列表：跨本人相关已发布作业筛 status=returned 的提交，
    附上次分数/退回意见/订正轮次（小组作业取本组共享提交）。"""
    user, err = require_login()
    if err:
        return err
    if user.is_teacher():
        return jsonify({'message': '待订正列表仅对学生开放'}), 403
    hws = (Homework.query.join(HomeworkStudent, HomeworkStudent.homework_id == Homework.id)
           .filter(HomeworkStudent.student_id == user.id,
                   Homework.status == HomeworkStatusEnum.PUBLISHED).all())
    items = []
    for hw in hws:
        sub = _my_submission(hw, user.id)
        if not sub or sub.status != SubmissionStatusEnum.RETURNED:
            continue
        gmode = (getattr(hw, 'grade_mode', 'numeric') or 'numeric')
        items.append({'homework_id': hw.id, 'title': hw.title, 'hw_type': str(hw.hw_type),
                      'sub_id': sub.id, 'is_group': bool(hw.is_group),
                      'deadline': iso_local(hw.deadline) if hw.deadline else None,
                      'has_deadline': hw.deadline is not None,
                      'grade_mode': gmode,
                      'total_score': None if gmode == 'comment' else sub.total_score,
                      'max_score': sub.max_score, 'comment': sub.comment or '',
                      'revision_round': sub.revision_round or 0, 'version': sub.version or 1,
                      'graded_at': iso_local(sub.graded_at) if sub.graded_at else None})
    items.sort(key=lambda it: it['graded_at'] or '', reverse=True)
    return jsonify({'items': items, 'count': len(items)})

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>/feature', methods=['POST'])
def api_showcase_feature(hw_id, sub_id):
    """v5.19 教师提名/撤下优秀作业展示（仅已批改可提名；提名后待学生同意）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or 'nominate').strip()
    if action == 'withdraw':
        sub.showcase_status = ShowcaseStatusEnum.NONE
        sub.showcase_at = utcnow()
        db.session.commit()
        return jsonify({'message': '已从展示墙撤下', 'submission': sub.to_dict(for_teacher=True)})
    if sub.status != SubmissionStatusEnum.GRADED:
        return jsonify({'message': '仅已批改的提交可提名展示'}), 400
    sub.showcase_status = ShowcaseStatusEnum.NOMINATED
    sub.showcase_at = utcnow()
    create_notification(sub.student_id, '作品入选优秀作业展示',
                        f'《{hw.title}》你的作业被老师推荐展示，同意后可在展示墙与同学分享（可选择匿名）。',
                        type='success', related_type='homework', related_id=hw.id)
    db.session.commit()
    return jsonify({'message': '已提名，待学生确认授权后上墙',
                    'submission': sub.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>/ai_suggest', methods=['POST'])
@limiter.limit('10/minute')
def api_grade_ai(hw_id, sub_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    try:
        result = ai_suggest_grading(sub)
    except Exception:
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试或人工批改'}), 503
    return jsonify(result)

@homework_bp.route('/homeworks/<int:hw_id>/grade/batch', methods=['POST'])
@limiter.limit('30/minute')
def api_grade_batch(hw_id):
    """v5.11 同题批量给分：把某题统一分数/评语应用到多份提交（缺省=所有非草稿提交）。

    逐份重算总分，pending 归零则转 GRADED（首次转态才触发学习闭环与质量积分，批量内逐份幂等）。
    """
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.hw_type != HomeworkTypeEnum.QUESTION_SET:
        return jsonify({'message': '仅题集式作业支持逐题批量给分'}), 400
    data = request.get_json(silent=True) or {}
    try:
        qid = int(data.get('question_id'))
    except (TypeError, ValueError):
        return jsonify({'message': 'question_id 须为数字'}), 400
    hq = next((x for x in hw.hw_questions if x.question_id == qid), None)
    if not hq:
        return jsonify({'message': '题目不在本作业'}), 404
    score = data.get('score')
    if score is None or score == '':
        return jsonify({'message': 'score 必填'}), 400
    try:
        score = float(score)
    except (TypeError, ValueError):
        return jsonify({'message': '分数须为数字'}), 400
    full = hq.score or 100.0
    if not (0 <= score <= full):
        return jsonify({'message': f'分数须在 0~{full} 之间'}), 400
    comment = str(data.get('comment') or '')[:2000] if data.get('comment') is not None else None

    subs = [s for s in hw.submissions if s.status != SubmissionStatusEnum.DRAFT]
    sids = data.get('submission_ids')
    if sids:
        want = {int(x) for x in sids if str(x).isdigit()}
        subs = [s for s in subs if s.id in want]
    applied = still_pending = 0
    newly = []
    for sub in subs:
        a = next((x for x in sub.answers if x.question_id == qid), None)
        if a is None:
            continue
        was_graded = sub.status == SubmissionStatusEnum.GRADED
        a.manual_score = round(score, 2)
        if comment is not None:
            a.comment = comment
        _earned, _max, pending = recompute_total(sub)
        applied += 1
        if pending == 0:
            apply_late_penalty(hw, sub)   # 重算后重新扣（recompute 已回写原始分，幂等）
            if not was_graded:
                sub.status = SubmissionStatusEnum.GRADED
                sub.graded_by = user.id
                sub.graded_at = utcnow()
                newly.append(sub)
        else:
            still_pending += 1
    db.session.commit()
    # 首次转 GRADED：逐份补做学习闭环 + 通知 + 质量积分（失败不阻断，与单份一致）
    from homework.services import sync_learning_effects, award_homework_grade_bonus
    for sub in newly:
        msg = (f'《{hw.title}》成绩已公布：{sub.total_score} 分'
               + (f'（满分 {sub.max_score}）' if sub.max_score else '') + '。')
        _notify_graded(hw, sub, msg)
        try:
            sync_learning_effects(hw, sub, scope='final')
        except Exception:
            logger.exception('[homework] 批量批改学习闭环失败 hw=%s sub=%s', hw.id, sub.id)
        try:
            award_homework_grade_bonus(hw, sub)
        except Exception:
            logger.exception('[homework] 批量批改积分入账失败 hw=%s sub=%s', hw.id, sub.id)
    db.session.commit()
    return jsonify({'message': f'已批量给分 {applied} 份（新批完 {len(newly)}，待批 {still_pending}）',
                    'applied': applied, 'graded': len(newly), 'still_pending': still_pending})

# ═══════════════════════ v5.3 AI 讲评：单份讲评 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>/ai_review', methods=['GET'])
def api_submission_review_get(hw_id, sub_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    rec = HomeworkAiReview.query.filter_by(
        homework_id=hw.id, scope_key=f'sub:{sub.id}').first()
    return jsonify({'exists': bool(rec), 'review': rec.to_dict() if rec else None})

@homework_bp.route('/homeworks/<int:hw_id>/grade/<int:sub_id>/ai_review', methods=['POST'])
@limiter.limit('10/minute')
def api_submission_review_generate(hw_id, sub_id):
    """生成单份 AI 讲评（须已批改；未批改分数不完整，拒绝生成）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    if sub.status != SubmissionStatusEnum.GRADED:
        return jsonify({'message': '批改完成后才能生成单份 AI 讲评'}), 400
    result = build_submission_review(hw, sub)
    rec = upsert_ai_review(hw, 'submission', result, user.id, submission_id=sub.id)
    return jsonify({'message': 'AI 服务暂不可用，已生成规则版讲评'
                    if rec.degraded else '单份 AI 讲评已生成',
                    'degraded': bool(rec.degraded), 'review': rec.to_dict()})

# ═══════════════════════ v5.5 生生互评 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews/distribute', methods=['POST'])
def api_peer_distribute(hw_id):

    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    if hw.status == HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '请先发布作业再发起互评'}), 400
    data = request.get_json(silent=True) or {}
    # 不传才等于「用运营参数」：写成 data.get('per_submission', 2) 会永远传一个数过去，
    # 服务层的 cfg('homework.peer_review_slots') 就从来没生效过（管理页改了也是假开关）
    result = distribute_peer_reviews(hw, data.get('per_submission'))
    if result.get('error'):
        db.session.rollback()
        return jsonify({'message': result['error']}), 400
    for reviewer_id, count in result['reviewers'].items():
        create_notification(reviewer_id, '作业互评任务',
                            f'《{hw.title}》你收到 {count} 份同学作业待互评，请客观打分并给出建议。',
                            related_type='homework', related_id=hw.id, commit=False)
    db.session.commit()
    return jsonify({'message': f'已分配 {result["created"]} 份互评任务',
                    'created': result['created'],
                    'submitted_kept': result['submitted_kept'],
                    'summary': peer_review_summary(hw)})

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews', methods=['GET'])
def api_peer_summary(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    return jsonify(peer_review_summary(hw))

@homework_bp.route('/homeworks/peer_reviews/mine', methods=['GET'])
def api_peer_mine():
    user, err = require_login()
    if err:
        return err
    rows = (HomeworkPeerReview.query.filter_by(reviewer_id=user.id)
            .order_by(HomeworkPeerReview.id.desc()).all())
    items = []
    for r in rows:
        hw = r.homework
        if not hw or hw.status == HomeworkStatusEnum.DRAFT:
            continue
        items.append({'review': r.to_dict(),
                      'homework': {'id': hw.id, 'title': hw.title, 'hw_type': hw.hw_type,
                                   'teacher_name': hw.teacher.username if hw.teacher else '',
                                   'peer_review_deadline': iso_local(hw.peer_review_deadline)
                                   if hw.peer_review_deadline else None,
                                   'peer_review_weight': float(hw.peer_review_weight or 0.0)}})
    pending = sum(1 for i in items if i['review']['status'] == PeerReviewStatusEnum.PENDING)
    submitted = sum(1 for i in items if i['review']['status'] == PeerReviewStatusEnum.SUBMITTED)
    return jsonify({'items': items, 'pending_count': pending, 'submitted_count': submitted,
                    'dimensions': peer_review_dimensions()})

def _get_my_review(user, hw_id, review_id):
    review = db.session.get(HomeworkPeerReview, review_id)
    if not review or review.homework_id != hw_id:
        return None, (jsonify({'message': '互评任务不存在'}), 404)
    if review.reviewer_id != user.id:
        return None, (jsonify({'message': '无权查看该互评任务'}), 403)
    return review, None

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews/<int:review_id>', methods=['GET'])
def api_peer_detail(hw_id, review_id):
    user, err = require_login()
    if err:
        return err
    review, err = _get_my_review(user, hw_id, review_id)
    if err:
        return err
    hw = review.homework
    sub = review.submission
    if not hw or not sub:
        return jsonify({'message': '互评任务数据不完整'}), 404
    sub_payload = {'id': sub.id, 'version': sub.version, 'is_late': bool(sub.is_late),
                   'submitted_at': iso_local(sub.submitted_at) if sub.submitted_at else None,
                   'content': sub.content or '', 'attachment': sub.attachment_meta()}
    questions = []
    if hw.hw_type == HomeworkTypeEnum.QUESTION_SET:
        amap = {a.question_id: a for a in sub.answers}
        for hq in sorted(hw.hw_questions, key=lambda x: (x.order or 0, x.question_id)):
            qd = _question_payload(hq, False)
            a = amap.get(hq.question_id)
            qd['peer_answer'] = (a.answer or '') if a else ''
            questions.append(qd)
    return jsonify({'review': review.to_dict(), 'homework': hw.to_dict(),
                    'submission': sub_payload, 'questions': questions,
                    'dimensions': peer_review_dimensions()})

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews/<int:review_id>', methods=['POST'])
def api_peer_submit(hw_id, review_id):

    user, err = require_login()
    if err:
        return err
    review, err = _get_my_review(user, hw_id, review_id)
    if err:
        return err
    hw = review.homework
    if not hw or hw.status == HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '作业未开放'}), 404
    if review.status != PeerReviewStatusEnum.PENDING:
        return jsonify({'message': '该互评已提交，不可重复提交'}), 400
    if hw.peer_review_deadline and utcnow() > hw.peer_review_deadline:
        return jsonify({'message': '互评已截止，无法提交'}), 400
    data = request.get_json(silent=True) or {}
    # v5.9 多维度评分：传 scores 则按维度权重折算；兼容旧的单一 score
    dim_scores = _clean_dimension_scores(data.get('scores'))
    final_score = compute_peer_final_score(dim_scores)
    if final_score is None:
        try:
            final_score = float(data.get('score'))
        except (TypeError, ValueError):
            return jsonify({'message': '请至少为 1 个维度打分（0~100）'}), 400
        if final_score < 0 or final_score > 100:
            return jsonify({'message': '评分须在 0~100 之间'}), 400
        final_score = round(final_score, 2)
        dim_scores = {}
    comment = str(data.get('comment') or '').strip()
    if len(comment) > 2000:
        return jsonify({'message': '评语不能超过 2000 字'}), 400
    review.score = final_score
    review.scores_json = dim_scores or None
    review.comment = comment
    review.status = PeerReviewStatusEnum.SUBMITTED
    review.submitted_at = utcnow()
    complete_peer_review_daily_task(hw, user.id)
    create_notification(hw.teacher_id, '作业互评已提交',
                        f'《{hw.title}》{user.username} 完成 1 份同学互评。',
                        related_type='homework', related_id=hw.id, commit=False)
    db.session.commit()
    return jsonify(review.to_dict())

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews/settings', methods=['PUT'])
def api_peer_settings(hw_id):
    """教师设置互评截止时间与互评分权重（0~1，0=不计入总分视图）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if 'deadline' in data:
        deadline = parse_dt(data.get('deadline'))
        hw.peer_review_deadline = deadline
        hw.peer_review_reminded_at = None  # 修改截止时间后允许重新催办
    if 'weight' in data:
        try:
            weight = float(data.get('weight') or 0)
        except (TypeError, ValueError):
            return jsonify({'message': '权重须为 0~1 的数字'}), 400
        if not 0.0 <= weight <= 1.0:
            return jsonify({'message': '权重须在 0~1 之间'}), 400
        hw.peer_review_weight = round(weight, 4)
    db.session.commit()
    return jsonify({'message': '互评设置已保存',
                    'homework': hw.to_dict(for_teacher=True),
                    'summary': peer_review_summary(hw)})

@homework_bp.route('/homeworks/<int:hw_id>/peer_reviews/<int:review_id>/audit',
                   methods=['POST'])
def api_peer_audit(hw_id, review_id):
    """教师审核互评：采纳（计入加权分）/ 驳回。"""

    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    review = db.session.get(HomeworkPeerReview, review_id)
    if not review or review.homework_id != hw.id:
        return jsonify({'message': '互评记录不存在'}), 404
    data = request.get_json(silent=True) or {}
    result = audit_peer_review(review, str(data.get('action') or ''),
                               comment=data.get('comment') or '', teacher_id=user.id)
    if result.get('error'):
        db.session.rollback()
        return jsonify({'message': result['error']}), 400
    accepted = review.audit_status == PeerReviewAuditEnum.ACCEPTED
    create_notification(review.reviewer_id,
                        '互评审核结果',
                        f'《{hw.title}》你的互评已被教师{"采纳" if accepted else "驳回"}。'
                        + (f'教师意见：{review.teacher_comment}' if review.teacher_comment else ''),
                        type='info', related_type='homework', related_id=hw.id,
                        commit=False)
    db.session.commit()
    return jsonify({'message': '已采纳' if accepted else '已驳回',
                    'review': review.to_dict(for_teacher=True),
                    'summary': peer_review_summary(hw)})

# ═══════════════════════ v5.6 作业反抄袭 ═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/plagiarism', methods=['GET'])
@limiter.limit('20/minute')
def api_homework_plagiarism(hw_id):
    """作业级查重：题集式编程题复用 oj.plagiarism，开放式文字走字符 n-gram。

    query: threshold 相似度阈值（默认 0.7）。仅作复核线索。
    """
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    try:
        threshold = float(request.args.get('threshold', 0.7))
    except (TypeError, ValueError):
        return jsonify({'message': 'threshold 须为 0~1 的数值'}), 400
    if not 0.0 <= threshold <= 1.0:
        return jsonify({'message': 'threshold 须为 0~1 的数值'}), 400
    result = homework_plagiarism_check(hw, threshold=threshold)
    return jsonify({'homework_id': hw.id, 'threshold': threshold, **result})