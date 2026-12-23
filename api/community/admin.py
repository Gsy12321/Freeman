"""社区中心 拆分产物（v8.0 Phase A）：子域 admin。

整段搬移自 api/community_routes.py L319-L1726（8 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


# ── 举报折叠 ─────────────────────────────────────────────

REPORT_FOLD_THRESHOLD = 3   # 待处理举报达到 3 条自动折叠

def _auto_fold_if_needed(target_type, obj):
    pending = CommunityReport.query.filter_by(
        target_type=target_type, target_id=obj.id, status='pending'
    ).count()
    obj.report_count = pending
    if pending >= REPORT_FOLD_THRESHOLD and not obj.hidden:
        obj.hidden = True
        if target_type == 'post':
            _notify(obj.author_id, None, 'hidden', post_id=obj.id,
                    content='你的帖子因多次举报已被折叠，教师会尽快处理')
        elif target_type == 'moment':
            _notify(obj.author_id, None, 'hidden', moment_id=obj.id,
                    content='你的动态因多次举报已被折叠，教师会尽快处理')
        elif target_type == 'mcomment':
            _notify(obj.author_id, None, 'hidden', moment_id=obj.moment_id,
                    moment_comment_id=obj.id, content='你的评论因多次举报已被折叠')
        else:
            _notify(obj.author_id, None, 'hidden', comment_id=obj.id,
                    post_id=obj.post_id, content='你的评论因多次举报已被折叠')
    elif pending < REPORT_FOLD_THRESHOLD and obj.hidden:
        # 举报被驳回后待处理数下降，自动解除折叠
        obj.hidden = False
    return pending

REPORT_TARGET_TYPES = ('post', 'comment', 'moment', 'mcomment', 'dm_message')

def _report_target(rep):
    """举报队列展示用：带出被举报内容的摘要。"""
    data = rep.to_dict()
    target = _load_report_target(rep.target_type, rep.target_id)
    if target:
        data['target_title'] = getattr(target, 'title', None)
        data['target_content'] = (target.content or '')[:200]
        data['target_author_id'] = (target.sender_id if rep.target_type == 'dm_message'
                                    else target.author_id)
        data['target_deleted'] = bool(getattr(target, 'deleted', False))
        data['target_hidden'] = bool(getattr(target, 'hidden', False))
        if rep.target_type == 'comment':
            data['target_post_id'] = target.post_id
        elif rep.target_type == 'mcomment':
            data['target_moment_id'] = target.moment_id
        elif rep.target_type == 'dm_message':
            data['target_conversation_id'] = target.conversation_id
    return data

@api_community_bp.route('/community/reports', methods=['POST'])
@limiter.limit('20/minute')
def create_report():
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    target_type = (data.get('target_type') or '').strip()
    target_id = data.get('target_id')
    reason = (data.get('reason') or '').strip()

    if target_type not in REPORT_TARGET_TYPES:
        return _err('无效举报对象类型')
    if not target_id or not reason or len(reason) > 200:
        return _err('举报理由必填且 ≤ 200 字')

    target = _load_report_target(target_type, target_id)
    if not target:
        return _err('举报的内容不存在或已删除', 404)
    target_author_id = target.sender_id if target_type == 'dm_message' else target.author_id
    if target_author_id == user.id:
        return _err('不能举报自己的内容')
    if target_type == 'dm_message' and user.id not in (target.sender_id, target.receiver_id):
        return _err('无权举报该私信', 403)
    if target_type != 'dm_message' and target.deleted:
        return _err('举报的内容不存在或已删除', 404)

    existing = CommunityReport.query.filter_by(
        target_type=target_type, target_id=target.id, reporter_id=user.id
    ).first()
    if existing:
        return _err('你已经举报过该内容')

    rep = CommunityReport(
        target_type=target_type,
        target_id=target.id,
        reporter_id=user.id,
        reason=reason,
    )
    db.session.add(rep)
    db.session.flush()
    if target_type == 'dm_message':
        # 私信按合规要求保留原文，仅进入人工队列，不做自动折叠
        pending = CommunityReport.query.filter_by(
            target_type=target_type, target_id=target.id, status='pending'
        ).count()
        hidden = False
    else:
        pending = _auto_fold_if_needed(target_type, target)
        hidden = target.hidden
    db.session.commit()

    return _ok({
        'report': rep.to_dict(),
        'report_count': pending,
        'hidden': hidden,
    }), 201

@api_community_bp.route('/community/reports', methods=['GET'])
@limiter.limit('120/minute')
def list_reports():
    user, err = _require_teacher()
    if err:
        return err

    status = request.args.get('status', 'pending').strip() or None
    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, request.args.get('per_page', 20, type=int))

    query = CommunityReport.query
    if status:
        query = query.filter_by(status=status)
    query = query.order_by(desc(CommunityReport.created_at))
    paginated = query.paginate(page=page, per_page=per_page, error_out=False)

    return _ok({
        'items': [_report_target(r) for r in paginated.items],
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/reports/<int:report_id>', methods=['PUT'])
@limiter.limit('60/minute')
def handle_report(report_id):
    user, err = _require_teacher()
    if err:
        return err

    rep = db.session.get(CommunityReport, report_id)
    if not rep:
        return _err('举报记录不存在', 404)
    if rep.status != 'pending':
        return _err('该举报已处理', 400)

    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    if action not in ('dismiss', 'remove'):
        return _err('action 只能是 dismiss 或 remove')

    target = _load_report_target(rep.target_type, rep.target_id)

    if rep.target_type == 'dm_message':
        # 私信正文按合规要求留存，处理结论只影响举报状态，不删改原文
        if action == 'remove' and target:
            _notify(target.sender_id, user.id, 'report', content='你的一条私信因违规被教师处理')
    elif action == 'remove' and target and not target.deleted:
        target.deleted = True
        if rep.target_type == 'post':
            _notify(target.author_id, user.id, 'report', post_id=target.id,
                    content='你的帖子因违规已被教师删除')
        elif rep.target_type == 'comment':
            _notify(target.author_id, user.id, 'report', post_id=target.post_id,
                    comment_id=target.id, content='你的评论因违规已被教师删除')
        elif rep.target_type == 'moment':
            _notify(target.author_id, user.id, 'report', moment_id=target.id,
                    content='你的动态因违规已被教师删除')
        else:
            _notify(target.author_id, user.id, 'report', moment_id=target.moment_id,
                    moment_comment_id=target.id, content='你的评论因违规已被教师删除')

    rep.status = 'handled' if action == 'remove' else 'dismissed'
    rep.handled_by = user.id
    rep.handled_at = utcnow()

    if target and rep.target_type != 'dm_message':
        _auto_fold_if_needed(rep.target_type, target)
    db.session.commit()

    return _ok({'report': rep.to_dict()})

# ───────────────────────────────────────────────────────────
# 第二批扩充：社区管理后台
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/admin/stats', methods=['GET'])
@limiter.limit('120/minute')
def admin_stats():
    user, err = _require_teacher()
    if err:
        return err

    today_start = local_day_start()
    return _ok({
        'total_posts': CommunityPost.query.filter_by(deleted=False).count(),
        'total_comments': CommunityComment.query.filter_by(deleted=False).count(),
        'hidden_posts': CommunityPost.query.filter_by(deleted=False, hidden=True).count(),
        'hidden_comments': CommunityComment.query.filter_by(deleted=False, hidden=True).count(),
        'resolved_posts': CommunityPost.query.filter_by(deleted=False, is_resolved=True).count(),
        'pending_reports': CommunityReport.query.filter_by(status='pending').count(),
        'today_posts': CommunityPost.query.filter(
            CommunityPost.deleted == False,
            CommunityPost.created_at >= today_start,
        ).count(),
        'active_authors': db.session.query(
            func.count(func.distinct(CommunityPost.author_id))
        ).filter(CommunityPost.deleted == False).scalar() or 0,
    })

@api_community_bp.route('/community/admin/posts', methods=['GET'])
@limiter.limit('120/minute')
def admin_list_posts():
    """管理列表：包含 hidden / deleted；支持状态、分类、关键字、作者过滤。"""
    user, err = _require_teacher()
    if err:
        return err

    status = request.args.get('status', 'all').strip()
    category = request.args.get('category', '').strip() or None
    q = request.args.get('q', '').strip()
    author_id = request.args.get('author_id', type=int)
    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(100, request.args.get('per_page', 20, type=int))

    query = CommunityPost.query
    if status == 'normal':
        query = query.filter_by(deleted=False, hidden=False)
    elif status == 'hidden':
        query = query.filter_by(deleted=False, hidden=True)
    elif status == 'deleted':
        query = query.filter_by(deleted=True)
    elif status == 'resolved':
        query = query.filter_by(deleted=False, is_resolved=True)
    if category:
        query = query.filter_by(category=category)
    if author_id:
        query = query.filter_by(author_id=author_id)
    if q:
        query = query.filter(or_(
            CommunityPost.title.ilike(f'%{q}%'),
            CommunityPost.content.ilike(f'%{q}%'),
        ))

    paginated = query.order_by(desc(CommunityPost.created_at)).paginate(
        page=page, per_page=per_page, error_out=False
    )

    items = []
    for p in paginated.items:
        d = _post_serialize(p, user)
        d['author_username'] = p.author.username if p.author else None
        items.append(d)

    return _ok({
        'items': items,
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/admin/comments', methods=['GET'])
@limiter.limit('120/minute')
def admin_list_comments():
    """评论管理列表：包含 hidden / deleted，按帖子过滤可选。"""
    user, err = _require_teacher()
    if err:
        return err

    post_id = request.args.get('post_id', type=int)
    status = request.args.get('status', 'all').strip()
    q = request.args.get('q', '').strip()
    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(100, request.args.get('per_page', 20, type=int))

    query = CommunityComment.query
    if post_id:
        query = query.filter_by(post_id=post_id)
    if status == 'normal':
        query = query.filter_by(deleted=False, hidden=False)
    elif status == 'hidden':
        query = query.filter_by(deleted=False, hidden=True)
    elif status == 'deleted':
        query = query.filter_by(deleted=True)
    if q:
        query = query.filter(CommunityComment.content.ilike(f'%{q}%'))

    paginated = query.order_by(desc(CommunityComment.created_at)).paginate(
        page=page, per_page=per_page, error_out=False
    )

    items = []
    for c in paginated.items:
        d = _comment_serialize(c, user)
        d['author_username'] = c.author.username if c.author else None
        d['post_title'] = c.post.title if c.post else None
        items.append(d)

    return _ok({
        'items': items,
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/admin/posts/<int:post_id>/visibility', methods=['PUT'])
@limiter.limit('60/minute')
def admin_set_post_visibility(post_id):
    user, err = _require_teacher()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post:
        return _err('帖子不存在', 404)

    data = request.get_json(silent=True) or {}
    hidden = bool(data.get('hidden', True))
    post.hidden = hidden
    if hidden:
        _notify(post.author_id, user.id, 'hidden', post_id=post.id,
                content='你的帖子已被教师折叠')
    db.session.commit()

    return _ok(_post_serialize(post, user))

@api_community_bp.route('/community/admin/comments/<int:comment_id>/visibility', methods=['PUT'])
@limiter.limit('60/minute')
def admin_set_comment_visibility(comment_id):
    user, err = _require_teacher()
    if err:
        return err

    comment = db.session.get(CommunityComment, comment_id)
    if not comment:
        return _err('评论不存在', 404)

    data = request.get_json(silent=True) or {}
    hidden = bool(data.get('hidden', True))
    comment.hidden = hidden
    if hidden:
        _notify(comment.author_id, user.id, 'hidden', post_id=comment.post_id,
                comment_id=comment.id, content='你的评论已被教师折叠')
    db.session.commit()

    return _ok(_comment_serialize(comment, user))