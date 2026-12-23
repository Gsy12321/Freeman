"""社区中心 拆分产物（v8.0 Phase A）：子域 moments。

整段搬移自 api/community_routes.py L311-L2706（17 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


def _notify_moment_mentions(text, actor_id, moment_id, moment_comment_id=None):
    """动态/动态评论里的 @ 提及：落到通知中心的 moment_id 上。"""
    for u in _extract_mentions(text):
        _notify(u.id, actor_id, 'mention', moment_id=moment_id,
                moment_comment_id=moment_comment_id,
                content=f'@{u.username} 你被提及了')

def _can_view_moment(moment, viewer):
    if not moment or moment.deleted:
        return False
    if viewer and moment.author_id == viewer.id:
        return True
    if moment.visibility == CommunityMomentVisibilityEnum.PUBLIC:
        return True
    if viewer is None:
        return False
    if viewer.role == 'teacher':
        return moment.visibility != CommunityMomentVisibilityEnum.PRIVATE
    if moment.visibility == CommunityMomentVisibilityEnum.FOLLOWERS:
        return UserFollow.query.filter_by(
            follower_id=viewer.id, followee_id=moment.author_id
        ).first() is not None
    return False

def _mcomment_serialize(comment, viewer, liked_ids=None):
    data = comment.to_dict(viewer=viewer)
    data['liked'] = bool(viewer and (
        comment.id in liked_ids if liked_ids is not None
        else _is_liked('mcomment', comment.id, viewer)
    ))
    data['like_count'] = _hot_like_count('mcomment', comment.id, comment.like_count)
    return data

def _moment_snapshot(moment):
    """转发快照：只读、脱敏，原动态删除后仍可展示。"""
    return {
        'id': moment.id,
        'author_id': moment.author_id,
        'display_username': moment.author.username if moment.author else '未知用户',
        'content': (moment.content or '')[:500],
        'created_at': moment.created_at.isoformat() if moment.created_at else None,
    }

def _attach_topics(moment, raw_topics, user):
    """写入话题关联：同名复用，最多 4 个、每个 ≤ 30 字。返回错误消息或 None。"""
    if raw_topics in (None, ''):
        return None
    if not isinstance(raw_topics, list):
        return '话题格式无效'
    names = []
    for item in raw_topics:
        name = str(item or '').strip().lstrip('#').rstrip('#')
        if not name:
            continue
        if len(name) > 30:
            return '单个话题 ≤ 30 字'
        if name not in names:
            names.append(name)
    if len(names) > 4:
        return '最多选择 4 个话题'
    for name in names:
        topic = CommunityTopic.query.filter_by(name=name).first()
        if not topic:
            topic = CommunityTopic(name=name, created_by=user.id)
            db.session.add(topic)
            db.session.flush()
        topic.moment_count = (topic.moment_count or 0) + 1
        db.session.add(CommunityMomentTopic(moment_id=moment.id, topic_id=topic.id))
    return None

def _detach_topics(moment):
    links = CommunityMomentTopic.query.filter_by(moment_id=moment.id).all()
    for link in links:
        topic = db.session.get(CommunityTopic, link.topic_id)
        if topic:
            topic.moment_count = max(0, (topic.moment_count or 0) - 1)
        db.session.delete(link)

def _parse_moment_payload(data, partial=False):
    """解析并校验动态正文。返回 (fields, error)。"""
    fields = {}
    if not partial or 'content' in data:
        content = (data.get('content') or '').strip()
        if len(content) > 500:
            return None, '短动态正文 ≤ 500 字'
        fields['content'] = content
    if not partial or 'long_body' in data:
        long_body = (data.get('long_body') or '').strip() or None
        if long_body and len(long_body) > 20000:
            return None, '长文正文 ≤ 20000 字'
        fields['long_body'] = long_body
        fields['is_long'] = bool(long_body)
    if not partial:
        if not fields.get('content') and not fields.get('long_body'):
            return None, '动态内容不能为空'
        visibility = data.get('visibility') or CommunityMomentVisibilityEnum.PUBLIC
        if visibility not in CommunityMomentVisibilityEnum.ALL:
            return None, '无效的可见范围'
        fields['visibility'] = visibility
        fields['is_anonymous'] = bool(data.get('is_anonymous', False))
    return fields, None

@api_community_bp.route('/community/moments/<int:moment_id>', methods=['GET'])
@limiter.limit('120/minute')
def get_moment(moment_id):
    viewer = verify_token()
    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or not _can_view_moment(moment, viewer):
        return _err('动态不存在或已删除', 404)

    comments = CommunityMomentComment.query.filter_by(
        moment_id=moment_id, deleted=False
    ).order_by(CommunityMomentComment.created_at.asc()).all()
    comment_ids = [c.id for c in comments]
    liked_ids = set()
    if viewer and comment_ids:
        liked_ids = {row[0] for row in db.session.query(CommunityLike.target_id).filter(
            CommunityLike.user_id == viewer.id,
            CommunityLike.target_type == 'mcomment',
            CommunityLike.target_id.in_(comment_ids),
        ).all()}

    data = _serialize_moments([moment], viewer)[0]
    data['comments'] = [_mcomment_serialize(c, viewer, liked_ids) for c in comments]
    return _ok(data)

@api_community_bp.route('/community/moments', methods=['POST'])
@limiter.limit('10/minute')
def create_moment():
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    fields, payload_err = _parse_moment_payload(data)
    if payload_err:
        return _err(payload_err)

    anon_index = None
    if fields['is_anonymous']:
        max_idx = db.session.query(func.max(CommunityMoment.anon_index)).filter(
            CommunityMoment.author_id == user.id,
            CommunityMoment.is_anonymous == True,  # noqa: E712
        ).scalar()
        anon_index = (max_idx or 0) + 1

    moment = CommunityMoment(
        author_id=user.id,
        content=fields['content'],
        long_body=fields['long_body'],
        is_long=fields['is_long'],
        visibility=fields['visibility'],
        is_anonymous=fields['is_anonymous'],
        anon_index=anon_index,
    )
    db.session.add(moment)
    db.session.flush()

    topic_err = _attach_topics(moment, data.get('topics'), user)
    if topic_err:
        db.session.rollback()
        return _err(topic_err)

    _notify_moment_mentions(
        f"{fields['content']}\n{fields['long_body'] or ''}", user.id, moment.id
    )
    db.session.commit()
    return _ok(_moment_serialize(moment, user)), 201

@api_community_bp.route('/community/moments/<int:moment_id>', methods=['PUT'])
@limiter.limit('60/minute')
def update_moment(moment_id):
    user, err = require_login()
    if err:
        return err

    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or moment.deleted:
        return _err('动态不存在或已删除', 404)
    if moment.author_id != user.id:
        return _err('无权编辑他人动态', 403)

    data = request.get_json(silent=True) or {}
    fields, payload_err = _parse_moment_payload(data, partial=True)
    if payload_err:
        return _err(payload_err)
    if 'visibility' in data:
        visibility = data.get('visibility')
        if visibility not in CommunityMomentVisibilityEnum.ALL:
            return _err('无效的可见范围')
        fields['visibility'] = visibility
    for key, value in fields.items():
        setattr(moment, key, value)
    if not moment.content and not moment.long_body:
        db.session.rollback()
        return _err('动态内容不能为空')
    if 'content' in fields or 'long_body' in fields:
        _notify_moment_mentions(
            f"{moment.content or ''}\n{moment.long_body or ''}", user.id, moment.id
        )

    db.session.commit()
    return _ok(_moment_serialize(moment, user))

@api_community_bp.route('/community/moments/<int:moment_id>', methods=['DELETE'])
@limiter.limit('60/minute')
def delete_moment(moment_id):
    user, err = require_login()
    if err:
        return err

    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or moment.deleted:
        return _err('动态不存在或已删除', 404)
    if moment.author_id != user.id and user.role != 'teacher':
        return _err('无权删除', 403)

    _detach_topics(moment)
    moment.deleted = True
    db.session.commit()
    return _ok({'deleted': True})

# ── 互动：点赞 / 收藏 / 评论 ─────────────────────────────

@api_community_bp.route('/community/moments/<int:moment_id>/like', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def like_moment(moment_id):
    user, err = require_login()
    if err:
        return err

    value = request.method == 'POST'
    ok, error, code = _toggle_like('moment', moment_id, user, value)
    if not ok:
        return _err(error, code)
    moment = db.session.get(CommunityMoment, moment_id)
    return _ok({'liked': value, 'like_count': moment.like_count})

@api_community_bp.route('/community/moment-comments/<int:comment_id>/like', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def like_moment_comment(comment_id):
    user, err = require_login()
    if err:
        return err

    value = request.method == 'POST'
    ok, error, code = _toggle_like('mcomment', comment_id, user, value)
    if not ok:
        return _err(error, code)
    comment = db.session.get(CommunityMomentComment, comment_id)
    return _ok({'liked': value, 'like_count': comment.like_count})

@api_community_bp.route('/community/moments/<int:moment_id>/favorite', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def favorite_moment(moment_id):
    user, err = require_login()
    if err:
        return err

    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or moment.deleted or not _can_view_moment(moment, user):
        return _err('动态不存在或已删除', 404)

    existing = CommunityMomentFavorite.query.filter_by(
        moment_id=moment_id, user_id=user.id
    ).first()
    if request.method == 'POST':
        if not existing:
            db.session.add(CommunityMomentFavorite(moment_id=moment_id, user_id=user.id))
            moment.favorite_count = (moment.favorite_count or 0) + 1
            db.session.commit()
        favorited = True
    else:
        if existing:
            db.session.delete(existing)
            moment.favorite_count = max(0, (moment.favorite_count or 0) - 1)
            db.session.commit()
        favorited = False
    return _ok({'favorited': favorited, 'favorite_count': moment.favorite_count})

@api_community_bp.route('/community/moments/favorites', methods=['GET'])
@limiter.limit('120/minute')
def list_moment_favorites():
    user, err = require_login()
    if err:
        return err

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, max(1, request.args.get('per_page', 20, type=int)))
    query = CommunityMoment.query.join(
        CommunityMomentFavorite, CommunityMomentFavorite.moment_id == CommunityMoment.id
    ).filter(
        CommunityMomentFavorite.user_id == user.id,
        CommunityMoment.deleted == False,  # noqa: E712
    ).order_by(desc(CommunityMomentFavorite.created_at))

    paginated = query.paginate(page=page, per_page=per_page, error_out=False)
    return _ok({
        'items': _serialize_moments(paginated.items, user),
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

@api_community_bp.route('/community/moments/<int:moment_id>/comments', methods=['GET'])
@limiter.limit('120/minute')
def list_moment_comments(moment_id):
    viewer = verify_token()
    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or not _can_view_moment(moment, viewer):
        return _err('动态不存在或已删除', 404)

    comments = CommunityMomentComment.query.filter_by(
        moment_id=moment_id, deleted=False
    ).order_by(CommunityMomentComment.created_at.asc()).all()
    comment_ids = [c.id for c in comments]
    liked_ids = set()
    if viewer and comment_ids:
        liked_ids = {row[0] for row in db.session.query(CommunityLike.target_id).filter(
            CommunityLike.user_id == viewer.id,
            CommunityLike.target_type == 'mcomment',
            CommunityLike.target_id.in_(comment_ids),
        ).all()}
    return _ok([_mcomment_serialize(c, viewer, liked_ids) for c in comments])

@api_community_bp.route('/community/moments/<int:moment_id>/comments', methods=['POST'])
@limiter.limit('30/minute')
def create_moment_comment(moment_id):
    user, err = require_login()
    if err:
        return err

    moment = db.session.get(CommunityMoment, moment_id)
    if not moment or not _can_view_moment(moment, user):
        return _err('动态不存在或已删除', 404)

    data = request.get_json(silent=True) or {}
    content = (data.get('content') or '').strip()
    is_anonymous = bool(data.get('is_anonymous', False))
    parent_id = data.get('parent_id')
    if not content or len(content) > 2000:
        return _err('评论内容必填且 ≤ 2000 字')

    parent = None
    if parent_id:
        try:
            parent_id = int(parent_id)
        except (TypeError, ValueError):
            return _err('无效的回复目标')
        parent = db.session.get(CommunityMomentComment, parent_id)
        if not parent or parent.deleted or parent.moment_id != moment_id:
            return _err('回复的评论不存在或不属于该动态')

    anon_index = None
    if is_anonymous:
        max_idx = db.session.query(func.max(CommunityMomentComment.anon_index)).filter(
            CommunityMomentComment.author_id == user.id,
            CommunityMomentComment.is_anonymous == True,  # noqa: E712
        ).scalar()
        anon_index = (max_idx or 0) + 1

    comment = CommunityMomentComment(
        moment_id=moment_id,
        author_id=user.id,
        content=content,
        parent_id=parent_id or None,
        is_anonymous=is_anonymous,
        anon_index=anon_index,
    )
    db.session.add(comment)
    moment.comment_count = (moment.comment_count or 0) + 1
    db.session.flush()

    if parent:
        _notify(parent.author_id, user.id, 'moment_reply', moment_id=moment_id,
                moment_comment_id=comment.id, content=content)
    else:
        _notify(moment.author_id, user.id, 'moment_comment', moment_id=moment_id,
                moment_comment_id=comment.id, content=content)
    _notify_moment_mentions(content, user.id, moment_id, comment.id)

    db.session.commit()
    return _ok(_mcomment_serialize(comment, user)), 201

@api_community_bp.route('/community/moment-comments/<int:comment_id>', methods=['DELETE'])
@limiter.limit('60/minute')
def delete_moment_comment(comment_id):
    user, err = require_login()
    if err:
        return err

    comment = db.session.get(CommunityMomentComment, comment_id)
    if not comment or comment.deleted:
        return _err('评论不存在或已删除', 404)

    moment = db.session.get(CommunityMoment, comment.moment_id)
    is_moment_author = moment and moment.author_id == user.id
    if (comment.author_id != user.id
            and not is_moment_author
            and user.role != 'teacher'):
        return _err('无权删除', 403)

    to_delete = [comment]
    queue = [comment.id]
    while queue:
        children = CommunityMomentComment.query.filter(
            CommunityMomentComment.parent_id == queue.pop(0),
            CommunityMomentComment.deleted == False,  # noqa: E712
        ).all()
        for child in children:
            to_delete.append(child)
            queue.append(child.id)
    for c in to_delete:
        c.deleted = True
    if moment:
        moment.comment_count = max(0, (moment.comment_count or 0) - len(to_delete))
    db.session.commit()
    return _ok({'deleted': True, 'affected': len(to_delete)})

# ── 转发 / 引用 ──────────────────────────────────────────

@api_community_bp.route('/community/moments/<int:moment_id>/repost', methods=['POST'])
@limiter.limit('20/minute')
def repost_moment(moment_id):
    user, err = require_login()
    if err:
        return err

    target = db.session.get(CommunityMoment, moment_id)
    if not target or target.deleted:
        return _err('动态不存在或已删除', 404)
    if target.repost_of_id:
        return _err('不能转发一条转发动态', 400)
    if target.is_anonymous:
        return _err('匿名动态不可转发', 400)
    if target.visibility != CommunityMomentVisibilityEnum.PUBLIC:
        return _err('仅公开动态可转发', 400)

    data = request.get_json(silent=True) or {}
    quote = (data.get('quote') or '').strip()
    if len(quote) > 500:
        return _err('引用评论 ≤ 500 字')

    moment = CommunityMoment(
        author_id=user.id,
        content=quote,
        repost_of_id=target.id,
        repost_type=CommunityRepostTypeEnum.QUOTE if quote else CommunityRepostTypeEnum.REPOST,
        repost_snapshot=_moment_snapshot(target),
    )
    db.session.add(moment)
    target.repost_count = (target.repost_count or 0) + 1
    db.session.flush()

    _notify(target.author_id, user.id,
            'quote' if quote else 'repost',
            moment_id=target.id, content=quote or '转发了你的动态')
    if quote:
        _notify_moment_mentions(quote, user.id, moment.id)
    db.session.commit()
    return _ok(_moment_serialize(moment, user)), 201

@api_community_bp.route('/community/moments/<int:moment_id>/repost', methods=['DELETE'])
@limiter.limit('60/minute')
def cancel_repost(moment_id):
    user, err = require_login()
    if err:
        return err

    repost = CommunityMoment.query.filter_by(
        repost_of_id=moment_id, author_id=user.id, deleted=False
    ).order_by(desc(CommunityMoment.id)).first()
    if not repost:
        return _err('你还没有转发过该动态', 404)

    repost.deleted = True
    target = db.session.get(CommunityMoment, moment_id)
    if target:
        target.repost_count = max(0, (target.repost_count or 0) - 1)
    db.session.commit()
    return _ok({'deleted': True})

@api_community_bp.route('/community/moments/<int:moment_id>/reposts', methods=['GET'])
@limiter.limit('120/minute')
def list_reposts(moment_id):
    viewer = verify_token()
    target = db.session.get(CommunityMoment, moment_id)
    if not target or target.deleted:
        return _err('动态不存在或已删除', 404)

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, max(1, request.args.get('per_page', 20, type=int)))
    query = _apply_moment_filters(
        CommunityMoment.query.filter_by(repost_of_id=moment_id), viewer
    )
    paginated = query.order_by(desc(CommunityMoment.id)).paginate(
        page=page, per_page=per_page, error_out=False
    )
    return _ok({
        'items': _serialize_moments(paginated.items, viewer),
        'total': paginated.total,
        'page': page,
        'pages': paginated.pages,
    })

# ── 话题 / @ 补全 / 提及 ─────────────────────────────────

@api_community_bp.route('/community/topics', methods=['GET'])
@limiter.limit('120/minute')
def list_topics():
    q = (request.args.get('q') or '').strip()
    sort = (request.args.get('sort') or 'hot').strip()
    limit = min(50, max(1, request.args.get('limit', 20, type=int)))

    query = CommunityTopic.query.filter_by(is_hidden=False)
    if q:
        query = query.filter(CommunityTopic.name.ilike(f'%{q}%'))
    if sort == 'new':
        query = query.order_by(desc(CommunityTopic.created_at))
    else:
        query = query.order_by(desc(CommunityTopic.moment_count), desc(CommunityTopic.created_at))
    return _ok([t.to_dict() for t in query.limit(limit).all()])

@api_community_bp.route('/community/topics', methods=['POST'])
@limiter.limit('60/minute')
def create_topic():
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip().lstrip('#').rstrip('#')
    if not name or len(name) > 30:
        return _err('话题名必填且 ≤ 30 字')

    topic = CommunityTopic.query.filter_by(name=name).first()
    if not topic:
        topic = CommunityTopic(name=name, created_by=user.id)
        db.session.add(topic)
        db.session.commit()
    return _ok(topic.to_dict()), 201

@api_community_bp.route('/community/topics/<int:topic_id>/moments', methods=['GET'])
@limiter.limit('120/minute')
def list_topic_moments(topic_id):
    viewer = verify_token()
    topic = db.session.get(CommunityTopic, topic_id)
    if not topic or topic.is_hidden:
        return _err('话题不存在', 404)

    before_id = request.args.get('before_id', type=int)
    limit = min(50, max(1, request.args.get('limit', 20, type=int)))
    query = _apply_moment_filters(
        CommunityMoment.query.filter(db.session.query(CommunityMomentTopic.id).filter(
            CommunityMomentTopic.topic_id == topic_id,
            CommunityMomentTopic.moment_id == CommunityMoment.id,
        ).exists()), viewer
    )
    if before_id:
        query = query.filter(CommunityMoment.id < before_id)
    rows = query.order_by(desc(CommunityMoment.id)).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return _ok({
        'topic': topic.to_dict(),
        'items': _serialize_moments(rows, viewer),
        'next_cursor': rows[-1].id if (has_more and rows) else None,
        'has_more': has_more,
    })