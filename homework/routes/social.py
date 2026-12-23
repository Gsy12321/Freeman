"""作业中心 拆分产物（v8.0 Phase A）：子域 social。

整段搬移自 homework/routes.py L1730-L2201（5 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


# ═══════════════════ v5.20 批改批注（图片/PDF 画线，仅教师可写）═══════════════════

def _clean_shape(s):
    """校验并归一化单个批注图形；非法类型/非 dict 返回 None（不落库脏数据）。

    坐标以归一化比例（0~1）存储，适配不同显示尺寸；page 支持 PDF 多页（图片恒 0）。"""
    if not isinstance(s, dict):
        return None
    t = s.get('type')
    if t not in AnnotationTypeEnum.ALL:
        return None
    try:
        page = int(s.get('page', 0) or 0)
    except (TypeError, ValueError):
        page = 0
    if page < 0:
        page = 0
    try:
        width = max(0.0, min(float(s.get('width') or 2), 60.0))
    except (TypeError, ValueError):
        width = 2.0
    out = {'id': str(s.get('id') or '')[:40], 'type': t, 'page': page,
           'color': str(s.get('color') or '#ef4444')[:20], 'width': width}
    pts = s.get('points')
    if isinstance(pts, list):
        norm = []
        for p in pts[:400]:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    norm.append([round(float(p[0]), 4), round(float(p[1]), 4)])
                except (TypeError, ValueError):
                    continue
        out['points'] = norm
    if s.get('x') is not None and s.get('y') is not None:
        try:
            out['x'] = round(float(s['x']), 4)
            out['y'] = round(float(s['y']), 4)
        except (TypeError, ValueError):
            pass
    if t == AnnotationTypeEnum.TEXT:
        out['text'] = str(s.get('text') or '')[:200]
    return out

@homework_bp.route('/homeworks/<int:hw_id>/annotation', methods=['GET'])
def api_annotation_get(hw_id):
    """读某份提交的批注图层：创建教师 / 提交本人（含组员）可看，其余 403。"""
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw:
        return jsonify({'message': '作业不存在'}), 404
    sub_id = request.args.get('submission_id', type=int)
    mine = _my_submission(hw, user.id)
    sub = db.session.get(HomeworkSubmission, sub_id) if sub_id else mine
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    is_owner_teacher = user.is_teacher() and hw.teacher_id == user.id
    if not is_owner_teacher and not (mine and mine.id == sub.id):
        return jsonify({'message': '无权查看该批注'}), 403
    ann = HomeworkAnnotation.query.filter_by(submission_id=sub.id).first()
    return jsonify({'submission_id': sub.id,
                    'shapes': (ann.shapes_json if ann else []) or [],
                    'can_edit': bool(is_owner_teacher)})

@homework_bp.route('/homeworks/<int:hw_id>/annotation', methods=['POST'])
@limiter.limit('60/minute')
def api_annotation_save(hw_id):
    """教师 upsert 某份提交的批注图层（纯叠加，不改判分/总分/账本）。"""
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    sub_id = data.get('submission_id')
    sub = db.session.get(HomeworkSubmission, sub_id) if sub_id else None
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    shapes = data.get('shapes')
    if not isinstance(shapes, list):
        return jsonify({'message': 'shapes 必须为列表'}), 400
    if len(shapes) > 500:
        return jsonify({'message': '批注图形过多（上限 500）'}), 400
    clean = [c for c in (_clean_shape(s) for s in shapes) if c]
    ann = HomeworkAnnotation.query.filter_by(submission_id=sub.id).first()
    if ann is None:
        ann = HomeworkAnnotation(submission_id=sub.id, homework_id=hw.id,
                                 author_id=user.id, shapes_json=clean)
        db.session.add(ann)
    else:
        ann.shapes_json = clean
        ann.author_id = user.id
    db.session.commit()
    return jsonify({'message': '批注已保存', 'count': len(clean), 'shapes': clean})

# ═══════════════════════ v5.4 作业讨论区 ═══════════════════════

def _can_access_discussion(hw, user):
    """讨论区参与者：创建教师 + 发布名单学生。"""
    return (user.is_teacher() and hw.teacher_id == user.id) or bool(_in_roster(hw, user.id))

def _discuss_homework(user, hw_id):
    """取作业并校验讨论区访问权；返回 (hw, is_owner_teacher, error_response)。"""
    hw = db.session.get(Homework, hw_id)
    if not hw:
        return None, False, (jsonify({'message': '作业不存在'}), 404)
    owner_teacher = bool(user.is_teacher() and hw.teacher_id == user.id)
    if not owner_teacher:
        if hw.status == HomeworkStatusEnum.DRAFT or not _in_roster(hw, user.id):
            return None, False, (jsonify({'message': '作业不存在或未对你开放'}), 404)
    if not _can_access_discussion(hw, user):
        return None, False, (jsonify({'message': '无权参与该作业讨论'}), 403)
    return hw, owner_teacher, None

@homework_bp.route('/homeworks/<int:hw_id>/comments', methods=['GET'])
def api_comments(hw_id):
    user, err = require_login()
    if err:
        return err
    hw, owner_teacher, err = _discuss_homework(user, hw_id)
    if err:
        return err
    question_id = request.args.get('question_id', type=int)
    page = max(request.args.get('page', 1, type=int) or 1, 1)
    page_size = min(max(request.args.get('page_size', 20, type=int) or 20, 1), 50)
    q = HomeworkComment.query.filter_by(homework_id=hw.id, parent_id=None)
    if question_id:
        q = q.filter_by(question_id=question_id)
    total = q.count()
    tops = (q.order_by(HomeworkComment.created_at.desc(), HomeworkComment.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    ids = [c.id for c in tops]
    replies = (HomeworkComment.query
               .filter(HomeworkComment.parent_id.in_(ids))
               .order_by(HomeworkComment.created_at.asc(), HomeworkComment.id.asc()).all()
               ) if ids else []
    reply_map = {}
    for r in replies:
        reply_map.setdefault(r.parent_id, []).append(r)
    items = []
    for c in tops:
        d = c.to_dict(current_user_id=user.id, for_teacher=owner_teacher)
        d['replies'] = [r.to_dict(current_user_id=user.id, for_teacher=owner_teacher)
                        for r in reply_map.get(c.id, [])]
        items.append(d)
    return jsonify({'items': items, 'total': total, 'page': page, 'page_size': page_size,
                    'can_moderate': owner_teacher, 'is_teacher': owner_teacher})

@homework_bp.route('/homeworks/<int:hw_id>/comments', methods=['POST'])
def api_comment_create(hw_id):

    user, err = require_login()
    if err:
        return err
    hw, owner_teacher, err = _discuss_homework(user, hw_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'message': '评论内容不能为空'}), 400
    if len(content) > 2000:
        return jsonify({'message': '评论内容不能超过 2000 字'}), 400

    question_id = data.get('question_id')
    if question_id not in (None, ''):
        try:
            question_id = int(question_id)
        except (TypeError, ValueError):
            return jsonify({'message': 'question_id 须为整数'}), 400
        if question_id not in {hq.question_id for hq in hw.hw_questions}:
            return jsonify({'message': '该题目不属于本次作业'}), 400
    else:
        question_id = None

    parent = None
    parent_id = data.get('parent_id')
    if parent_id not in (None, ''):
        try:
            parent_id = int(parent_id)
        except (TypeError, ValueError):
            return jsonify({'message': 'parent_id 须为整数'}), 400
        parent = db.session.get(HomeworkComment, parent_id)
        if not parent or parent.homework_id != hw.id:
            return jsonify({'message': '回复的评论不存在'}), 404
        if parent.deleted_at:
            return jsonify({'message': '该评论已删除，无法回复'}), 400
        if parent.parent_id:   # 二层以上扁平化到主楼
            parent = db.session.get(HomeworkComment, parent.parent_id)
        parent_id = parent.id
        question_id = parent.question_id

    c = HomeworkComment(homework_id=hw.id, question_id=question_id,
                        parent_id=parent_id, user_id=user.id, content=content,
                        is_teacher=owner_teacher)
    db.session.add(c)
    db.session.flush()

    if parent and parent.user_id != user.id:
        create_notification(parent.user_id, '作业讨论有新回复',
                            f'《{hw.title}》{user.username} 回复了你：{content[:60]}',
                            related_type='homework', related_id=hw.id, commit=False)
    elif parent is None and not owner_teacher:
        create_notification(hw.teacher_id, '作业讨论有新提问',
                            f'《{hw.title}》{user.username}：{content[:60]}',
                            related_type='homework', related_id=hw.id, commit=False)
    db.session.commit()
    return jsonify(c.to_dict(current_user_id=user.id, for_teacher=owner_teacher)), 201

@homework_bp.route('/homeworks/<int:hw_id>/comments/<int:cid>', methods=['DELETE'])
def api_comment_delete(hw_id, cid):
    user, err = require_login()
    if err:
        return err
    hw, owner_teacher, err = _discuss_homework(user, hw_id)
    if err:
        return err
    c = db.session.get(HomeworkComment, cid)
    if not c or c.homework_id != hw.id:
        return jsonify({'message': '评论不存在'}), 404
    if c.user_id != user.id and not owner_teacher:
        return jsonify({'message': '只能删除自己的评论'}), 403
    if not c.deleted_at:
        c.deleted_at = utcnow()
        db.session.commit()
    return jsonify({'message': '已删除'})