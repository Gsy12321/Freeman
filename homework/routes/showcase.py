"""作业中心 拆分产物（v8.0 Phase A）：子域 showcase。

整段搬移自 homework/routes.py L1514-L1727（5 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


# ═══════════════════ v5.19 优秀作业展示墙 / 精选归档 ═══════════════════

def _showcase_visible(hw, user):
    """展示墙可见性：该作业发布名单内成员，或作业创建教师本人。"""
    return hw.teacher_id == user.id or bool(_in_roster(hw, user.id))

def _showcase_author(sub, viewer):
    """作者展示名：学生选择匿名且查看者非本人/非该作业教师 → 匿名同学。"""
    name = sub.student.username if sub.student else ''
    if sub.showcase_anon and viewer.id != sub.student_id:
        hw = sub.homework
        if hw and hw.teacher_id != viewer.id:
            return '匿名同学'
    return name

def _showcase_summary(sub, viewer):
    hw = sub.homework
    return {
        'sub_id': sub.id, 'homework_id': hw.id, 'homework_title': hw.title,
        'teacher_id': hw.teacher_id,
        'hw_type': str(hw.hw_type), 'author': _showcase_author(sub, viewer),
        'is_mine': sub.student_id == viewer.id,
        'total_score': sub.total_score, 'max_score': sub.max_score,
        'comment': sub.comment or '', 'excerpt': (sub.content or '')[:160],
        'has_attachment': bool((sub.attachment_json or {}).get('stored_name')),
        'showcase_anon': bool(sub.showcase_anon),
        'showcase_status': sub.showcase_status,
        'graded_at': iso_local(sub.graded_at) if sub.graded_at else None,
    }

@homework_bp.route('/homeworks/showcase/<int:sub_id>/consent', methods=['POST'])
def api_showcase_consent(sub_id):
    """v5.19 学生对提名作品授权/拒绝（accept=true 上 featured，可带 anonymous 匿名展示；
    accept=false 撤回至 none）。仅提交本人（或小组成员）可操作。"""
    user, err = require_login()
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub:
        return jsonify({'message': '提交不存在'}), 404
    owner = sub.student_id == user.id
    if not owner and sub.group_id and sub.group:
        owner = any(m.student_id == user.id for m in sub.group.members)
    if not owner:
        return jsonify({'message': '只能处理自己的作品'}), 403
    if sub.showcase_status not in (ShowcaseStatusEnum.NOMINATED, ShowcaseStatusEnum.FEATURED):
        return jsonify({'message': '当前状态无需确认'}), 400
    data = request.get_json(silent=True) or {}
    accept = bool(data.get('accept'))
    if sub.showcase_status == ShowcaseStatusEnum.FEATURED and accept:
        return jsonify({'message': '作品已在展示墙'}), 400
    if accept:
        sub.showcase_anon = bool(data.get('anonymous'))
        sub.showcase_status = ShowcaseStatusEnum.FEATURED
        create_notification(sub.homework.teacher_id, '学生已同意展示作品',
                            f'《{sub.homework.title}》有作品已确认授权上展示墙。',
                            type='success', related_type='homework', related_id=sub.homework_id)
    else:
        sub.showcase_status = ShowcaseStatusEnum.NONE
    sub.showcase_at = utcnow()
    db.session.commit()
    return jsonify({'message': '已同意展示' if accept else '已拒绝/撤回展示',
                    'showcase_status': sub.showcase_status})

@homework_bp.route('/homeworks/showcase/<int:sub_id>/sync-community', methods=['POST'])
def api_showcase_sync_community(sub_id):
    """v6.1 教师把已上墙的优秀作业同步为社区经验帖（复用 community_bridge）。

    仅 featured 作品可同步；作者=操作教师（不暴露原作答学生）；
    匿名开关取自 sub.showcase_anon；关联 linked_type=homework。
    """
    user, err = require_teacher()
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub:
        return jsonify({'message': '提交不存在'}), 404
    hw = sub.homework
    if not hw or hw.teacher_id != user.id:
        return jsonify({'message': '无权操作该作业'}), 403
    if sub.showcase_status != ShowcaseStatusEnum.FEATURED:
        return jsonify({'message': '仅已上展示墙的作品可同步到社区'}), 400

    # 拼装社区帖正文：作业标题 + 得分 + 作答内容（开放式取 content；题集式取答案摘要）
    score_part = ''
    if sub.total_score is not None and sub.max_score:
        score_part = f'\n\n**得分**：{sub.total_score} / {sub.max_score}'
    if hw.hw_type == HomeworkTypeEnum.OPEN:
        body = (sub.content or '（无正文）')[:2000]
    else:
        lines = []
        for i, ans in enumerate(sub.answers, 1):
            q_text = (ans.question.content if ans.question else f'第{i}题')[:60]
            a_text = (ans.answer or '（未作答）')[:200]
            lines.append(f'**{i}. {q_text}**\n{a_text}')
        body = '\n\n'.join(lines)[:3000] or '（无作答内容）'
    if sub.comment:
        body += f'\n\n---\n**教师点评**：{sub.comment[:500]}'
    content = f'> 来自优秀作业展示：《{hw.title}》{score_part}\n\n{body}'

    from api.community import sync_to_community   # v8.2：原 utils.community_bridge，已归位 community 域
    post = sync_to_community(
        actor_id=user.id,
        category='experience',
        title=f'[优秀作业] {hw.title}',
        content=content,
        linked_type='homework',
        linked_id=hw.id,
        course_id=hw.course_id,
        anonymous=bool(sub.showcase_anon),
    )
    db.session.commit()
    create_notification(user.id, '优秀作业已同步到社区',
                        f'《{hw.title}》的优秀作品已发布为社区经验帖。',
                        type='success', related_type='community_post', related_id=post.id)
    return jsonify({'message': '已同步到社区', 'post_id': post.id})

@homework_bp.route('/homeworks/showcase', methods=['GET'])
@limiter.limit('60/minute')
def api_showcase_wall():
    """v5.19 展示墙：列出查看者所在名单作业里的 featured 作品（摘要+教师点评）。"""
    user, err = require_login()
    if err:
        return err
    subs = (HomeworkSubmission.query.filter(
        HomeworkSubmission.showcase_status == ShowcaseStatusEnum.FEATURED).all())
    items = []
    for sub in subs:
        hw = sub.homework
        if not hw or not _showcase_visible(hw, user):
            continue
        items.append(_showcase_summary(sub, user))
    items.sort(key=lambda x: x['graded_at'] or '', reverse=True)
    return jsonify({'items': items, 'count': len(items)})

@homework_bp.route('/homeworks/showcase/invitations', methods=['GET'])
def api_showcase_invitations():
    """v5.19 学生待确认的展示邀请（本人被提名 nominated 的作品）。教师 403。"""
    user, err = require_login()
    if err:
        return err
    if user.is_teacher():
        return jsonify({'message': '展示邀请仅对学生开放'}), 403
    subs = (HomeworkSubmission.query.filter_by(
        student_id=user.id, showcase_status=ShowcaseStatusEnum.NOMINATED).all())
    items = []
    for sub in subs:
        if not sub.homework:
            continue
        items.append({
            'sub_id': sub.id, 'homework_id': sub.homework_id,
            'homework_title': sub.homework.title, 'hw_type': str(sub.homework.hw_type),
            'total_score': sub.total_score, 'max_score': sub.max_score,
            'comment': sub.comment or '', 'excerpt': (sub.content or '')[:200],
            'nominated_at': iso_local(sub.showcase_at) if sub.showcase_at else None,
        })
    items.sort(key=lambda x: x['nominated_at'] or '', reverse=True)
    return jsonify({'items': items, 'count': len(items)})

@homework_bp.route('/homeworks/showcase/<int:sub_id>', methods=['GET'])
def api_showcase_detail(sub_id):
    """v5.19 展示详情：名单内可查看完整正文/附件元信息（按可见性再校验）。"""
    user, err = require_login()
    if err:
        return err
    sub = db.session.get(HomeworkSubmission, sub_id)
    if not sub or not sub.homework:
        return jsonify({'message': '作品不存在'}), 404
    if sub.showcase_status != ShowcaseStatusEnum.FEATURED and sub.student_id != user.id:
        return jsonify({'message': '该作品未公开'}), 403
    if not _showcase_visible(sub.homework, user):
        return jsonify({'message': '无权查看该作品'}), 403
    d = _showcase_summary(sub, user)
    d['content'] = sub.content or ''
    d['attachment'] = sub.attachment_meta()
    return jsonify(d)