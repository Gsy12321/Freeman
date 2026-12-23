"""社区中心 拆分产物（v8.0 Phase A）：子域 users。

整段搬移自 api/community_routes.py L192-L3220（9 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


# ── 积分等级（第三批）─────────────────────────────────────
# 等级不落库，按积分阈值实时推导，避免账户与等级双写漂移
LEVEL_THRESHOLDS = (
    (0,    '新手上路'),
    (50,   '初出茅庐'),
    (150,  '社区活跃'),
    (300,  '热心达人'),
    (600,  '资深前辈'),
    (1000, '社区之星'),
)

def _level_info(points):
    points = max(0, int(points or 0))
    idx = 0
    for i, (threshold, _name) in enumerate(LEVEL_THRESHOLDS):
        if points >= threshold:
            idx = i
    threshold, name = LEVEL_THRESHOLDS[idx]
    next_points = (LEVEL_THRESHOLDS[idx + 1][0]
                   if idx + 1 < len(LEVEL_THRESHOLDS) else None)
    return {
        'points': points,
        'level': idx + 1,
        'level_name': name,
        'level_threshold': threshold,
        'next_level_points': next_points,
    }

# ───────────────────────────────────────────────────────────
# 第二批扩充：个人主页
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/users/<int:user_id>', methods=['GET'])
@limiter.limit('120/minute')
def get_user_profile(user_id):
    """公开个人主页：基本信息 + 发帖/评论累计 + 帖子/评论分页列表。

    匿名内容只对本人和教师可见，避免通过主页反查匿名作者。"""
    viewer = verify_token()

    user = db.session.get(User, user_id)
    if not user:
        return _err('用户不存在', 404)

    is_self = viewer is not None and viewer.id == user.id
    is_teacher_role = viewer is not None and viewer.role == 'teacher'
    can_see_anon = is_self or is_teacher_role

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, request.args.get('per_page', 20, type=int))

    post_query = CommunityPost.query.filter_by(author_id=user_id, deleted=False)
    comment_query = CommunityComment.query.filter_by(author_id=user_id, deleted=False)
    if not can_see_anon:
        post_query = post_query.filter_by(is_anonymous=False)
        comment_query = comment_query.filter_by(is_anonymous=False)

    post_total = post_query.count()
    comment_total = comment_query.count()
    resolved_total = post_query.filter_by(is_resolved=True).count()
    accepted_total = db.session.query(func.count(CommunityComment.id)).join(
        CommunityPost, CommunityComment.post_id == CommunityPost.id
    ).filter(
        CommunityComment.author_id == user_id,
        CommunityComment.deleted == False,
        CommunityPost.accepted_comment_id == CommunityComment.id,
    ).scalar() or 0
    like_received = db.session.query(
        func.coalesce(func.sum(CommunityPost.like_count), 0)
    ).filter(
        CommunityPost.author_id == user_id,
        CommunityPost.deleted == False,
    ).scalar() or 0

    posts_page = post_query.order_by(desc(CommunityPost.created_at)).paginate(
        page=page, per_page=per_page, error_out=False
    )
    comments_page = comment_query.order_by(desc(CommunityComment.created_at)).paginate(
        page=page, per_page=per_page, error_out=False
    )

    comment_items = []
    for c in comments_page.items:
        d = _comment_serialize(c, viewer)
        d['post_title'] = c.post.title if c.post else None
        comment_items.append(d)

    return _ok({
        'user': {
            'id': user.id,
            'username': user.username,
            'role': user.role,
            'created_at': user.created_at.isoformat() if user.created_at else None,
        },
        'stats': {
            'post_count': post_total,
            'comment_count': comment_total,
            'resolved_count': resolved_total,
            'accepted_count': int(accepted_total),
            'like_received': int(like_received),
            **{k: v for k, v in _level_info(
                (CommunityUserStat.query.filter_by(user_id=user_id).first() or
                 CommunityUserStat(points=0)).points
            ).items()},
            'rank': 1 + CommunityUserStat.query.filter(
                CommunityUserStat.points > (
                    CommunityUserStat.query.filter_by(user_id=user_id).first() or
                    CommunityUserStat(points=0)
                ).points
            ).count(),
        },
        'posts': {
            'items': [_post_serialize(p, viewer) for p in posts_page.items],
            'total': posts_page.total,
            'page': page,
            'pages': posts_page.pages,
        },
        'comments': {
            'items': comment_items,
            'total': comments_page.total,
            'page': page,
            'pages': comments_page.pages,
        },
    })

# ───────────────────────────────────────────────────────────
# 第三批扩充：错题一键求助 / 班级圈子 / 我的积分
# ───────────────────────────────────────────────────────────

POINT_REASON_LABELS = {
    'post': '发布帖子',
    'comment': '发表评论',
    'accept': '答案被采纳',
    'like': '获得点赞',
    'bounty_hold': '设置悬赏',
    'bounty_reward': '获得悬赏',
    'bounty_refund': '悬赏退回',
}

@api_community_bp.route('/community/circles', methods=['GET'])
@limiter.limit('120/minute')
def list_circles():
    """班级圈子：按课程聚合，返回帖子数，按帖子数倒序。"""
    q = request.args.get('q', '').strip()

    courses_query = Course.query
    if q:
        courses_query = courses_query.filter(Course.name.ilike(f'%{q}%'))
    courses = courses_query.order_by(Course.name.asc()).all()

    counts = dict(db.session.query(
        CommunityPost.course_id, func.count(CommunityPost.id)
    ).filter(
        CommunityPost.deleted == False,
        CommunityPost.course_id.isnot(None),
    ).group_by(CommunityPost.course_id).all())

    items = [{
        'course_id': c.id,
        'name': c.name,
        'post_count': counts.get(c.id, 0),
        'major_id': c.major_id,
        'major_name': c.major.name if c.major else None,
    } for c in courses]
    items.sort(key=lambda x: (-x['post_count'], x['name']))

    return _ok({'items': items, 'total': len(items)})

@api_community_bp.route('/community/me/points', methods=['GET'])
@limiter.limit('120/minute')
def my_points():
    """我的社区积分：余额、等级、排名与最近流水。"""
    user, err = require_login()
    if err:
        return err

    stat = _get_stat(user.id)
    points = stat.points if stat else 0
    rank = 1 + CommunityUserStat.query.filter(
        CommunityUserStat.points > points
    ).count()

    limit = min(50, max(1, request.args.get('limit', 20, type=int)))
    logs = CommunityPointLog.query.filter_by(user_id=user.id).order_by(
        desc(CommunityPointLog.created_at), desc(CommunityPointLog.id)
    ).limit(limit).all()

    return _ok({
        **_level_info(points),
        'rank': rank,
        'logs': [{
            'id': l.id,
            'delta': l.delta,
            'reason': l.reason,
            'reason_label': POINT_REASON_LABELS.get(l.reason, l.reason),
            'related_type': l.related_type,
            'related_id': l.related_id,
            'created_at': l.created_at.isoformat() if l.created_at else None,
        } for l in logs],
    })

@api_community_bp.route('/community/users/<int:user_id>/moments', methods=['GET'])
@limiter.limit('120/minute')
def list_user_moments(user_id):
    """个人主页动态列表（匿名动态只对本人/教师可见）。"""
    viewer = verify_token()
    author = db.session.get(User, user_id)
    if not author:
        return _err('用户不存在', 404)

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, max(1, request.args.get('per_page', 20, type=int)))

    query = _apply_moment_filters(CommunityMoment.query.filter_by(author_id=user_id), viewer)
    can_see_anon = viewer is not None and (
        viewer.id == user_id or viewer.role == 'teacher'
    )
    if not can_see_anon:
        query = query.filter(CommunityMoment.is_anonymous == False)  # noqa: E712

    paginated = query.order_by(desc(CommunityMoment.id)).paginate(
        page=page, per_page=per_page, error_out=False
    )
    return _ok({
        'items': _serialize_moments(paginated.items, viewer),
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/users/autocomplete', methods=['GET'])
@limiter.limit('120/minute')
def username_autocomplete():
    viewer = verify_token()
    q = (request.args.get('q') or '').strip()
    if not q:
        return _ok([])
    users = User.query.filter(User.username.ilike(f'%{q}%')).order_by(User.username).limit(20).all()
    return _ok([{
        'id': u.id,
        'username': u.username,
        'role': u.role,
        'is_self': bool(viewer and viewer.id == u.id),
    } for u in users])

@api_community_bp.route('/community/mentions', methods=['GET'])
@limiter.limit('120/minute')
def list_mentions():
    """提到我的：直接复用通知中心里的 mention（moment_id 落点）。"""
    user, err = require_login()
    if err:
        return err

    before_id = request.args.get('before_id', type=int)
    limit = min(50, max(1, request.args.get('limit', 20, type=int)))
    query = CommunityNotification.query.filter_by(user_id=user.id, type='mention').filter(
        CommunityNotification.moment_id.isnot(None)
    )
    if before_id:
        query = query.filter(CommunityNotification.id < before_id)
    rows = query.order_by(desc(CommunityNotification.id)).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return _ok({
        'items': [n.to_dict() for n in rows],
        'next_cursor': rows[-1].id if (has_more and rows) else None,
        'has_more': has_more,
    })

# ── 关注关系读取（写入复用 /api/learning/users/<uid>/follow）────

@api_community_bp.route('/community/users/<int:user_id>/relations', methods=['GET'])
@limiter.limit('120/minute')
def list_relations(user_id):
    viewer = verify_token()
    target = db.session.get(User, user_id)
    if not target:
        return _err('用户不存在', 404)

    rel_type = (request.args.get('type') or 'following').strip()
    if rel_type not in ('following', 'fans', 'mutual'):
        return _err('type 只能是 following / fans / mutual')
    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, max(1, request.args.get('per_page', 20, type=int)))

    if rel_type == 'following':
        query = User.query.join(UserFollow, UserFollow.followee_id == User.id).filter(
            UserFollow.follower_id == user_id
        ).order_by(desc(UserFollow.created_at))
    elif rel_type == 'fans':
        query = User.query.join(UserFollow, UserFollow.follower_id == User.id).filter(
            UserFollow.followee_id == user_id
        ).order_by(desc(UserFollow.created_at))
    else:
        f1 = db.aliased(UserFollow)
        f2 = db.aliased(UserFollow)
        query = User.query.join(f1, f1.followee_id == User.id).join(
            f2, and_(f2.follower_id == User.id, f2.followee_id == user_id)
        ).filter(f1.follower_id == user_id).order_by(desc(f1.created_at))

    paginated = query.paginate(page=page, per_page=per_page, error_out=False)
    items = paginated.items

    # 预批量查互关关系，避免逐行查询
    mutual_ids = set()
    followed_ids = set()
    if viewer and items:
        uids = [u.id for u in items]
        followed_ids = {row[0] for row in db.session.query(UserFollow.followee_id).filter(
            UserFollow.follower_id == viewer.id, UserFollow.followee_id.in_(uids)
        ).all()}
        mutual_ids = {row[0] for row in db.session.query(UserFollow.follower_id).filter(
            UserFollow.followee_id == viewer.id, UserFollow.follower_id.in_(uids)
        ).all()}

    return _ok({
        'type': rel_type,
        'items': [{
            'id': u.id,
            'username': u.username,
            'role': u.role,
            'is_self': bool(viewer and viewer.id == u.id),
            'is_following': u.id in followed_ids,
            'is_mutual': u.id in mutual_ids,
        } for u in items],
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/users/<int:user_id>/follow-stats', methods=['GET'])
@limiter.limit('120/minute')
def follow_stats(user_id):
    viewer = verify_token()
    target = db.session.get(User, user_id)
    if not target:
        return _err('用户不存在', 404)

    following_count = UserFollow.query.filter_by(follower_id=user_id).count()
    fans_count = UserFollow.query.filter_by(followee_id=user_id).count()
    f1 = db.aliased(UserFollow)
    f2 = db.aliased(UserFollow)
    mutual_count = db.session.query(func.count(f1.id)).filter(
        f1.follower_id == user_id,
        db.session.query(f2.id).filter(
            f2.follower_id == f1.followee_id,
            f2.followee_id == user_id,
        ).exists(),
    ).scalar() or 0

    is_following = bool(viewer and UserFollow.query.filter_by(
        follower_id=viewer.id, followee_id=user_id
    ).first())
    is_followed_by = bool(viewer and UserFollow.query.filter_by(
        follower_id=user_id, followee_id=viewer.id
    ).first())

    return _ok({
        'user_id': user_id,
        'following_count': following_count,
        'fans_count': fans_count,
        'mutual_count': int(mutual_count),
        'is_following': is_following,
        'is_followed_by': is_followed_by,
        'is_mutual': is_following and is_followed_by,
        'is_self': bool(viewer and viewer.id == user_id),
    })

@api_community_bp.route('/community/users/<int:user_id>/block', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def block_user(user_id):
    user, err = require_login()
    if err:
        return err
    if user_id == user.id:
        return _err('不能拉黑自己', 400)

    target = db.session.get(User, user_id)
    if not target:
        return _err('用户不存在', 404)

    existing = CommunityUserBlock.query.filter_by(
        blocker_id=user.id, blocked_id=user_id).first()
    if request.method == 'POST':
        if not existing:
            data = request.get_json(silent=True) or {}
            reason = (data.get('reason') or '').strip()[:200] or None
            db.session.add(CommunityUserBlock(
                blocker_id=user.id, blocked_id=user_id, reason=reason))
            db.session.commit()
        return _ok({'blocked': True, 'user_id': user_id})
    if existing:
        db.session.delete(existing)
        db.session.commit()
    return _ok({'blocked': False, 'user_id': user_id})