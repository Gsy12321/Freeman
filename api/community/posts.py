"""社区中心 拆分产物（v8.0 Phase A）：子域 posts。

整段搬移自 api/community_routes.py L69-L1852（17 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


def _validate_category(cat):
    return cat in CommunityCategoryEnum.ALL

def _validate_linked_type(t):
    return t is None or t in CommunityLinkTypeEnum.ALL

def _normalize_tags(raw):
    """标签归一化：支持数组或逗号字符串，去空去重、最多 5 个、每个 ≤ 20 字。

    返回 (tags_string, error_message)。"""
    if raw in (None, ''):
        return None, None
    if isinstance(raw, str):
        items = raw.replace('，', ',').split(',')
    elif isinstance(raw, list):
        items = raw
    else:
        return None, '标签格式无效'

    cleaned = []
    for item in items:
        t = str(item).strip().lstrip('#')
        if not t:
            continue
        if len(t) > 20:
            return None, '单个标签 ≤ 20 字'
        if t not in cleaned:
            cleaned.append(t)
    if len(cleaned) > 5:
        return None, '最多 5 个标签'
    return (','.join(cleaned) or None), None

def _save_poll_options(post, raw_options):
    """校验并写入投票选项（2–6 个、每个 ≤ 100 字）。返回错误消息或 None。"""
    if not isinstance(raw_options, list):
        return '投票选项格式无效'
    texts = []
    for item in raw_options:
        t = str(item or '').strip()
        if not t:
            continue
        if len(t) > 100:
            return '单个投票选项 ≤ 100 字'
        texts.append(t)
    if len(texts) < 2 or len(texts) > 6:
        return '投票选项需 2–6 个'

    for index, text in enumerate(texts):
        db.session.add(CommunityPollOption(
            post_id=post.id, text=text, order_index=index
        ))
    return None

def _notify_mentions(text, actor_id, post_id, comment_id=None):
    for u in _extract_mentions(text):
        _notify(u.id, actor_id, 'mention', post_id=post_id,
                comment_id=comment_id, content=f'@{u.username} 你被提及了')

def _check_link_exists(linked_type, linked_id):
    """API 层校验关联有效性（DB 层无外键）"""
    if not linked_type or not linked_id:
        return True
    model_map = {
        'question': Question,
        'homework': Homework,
        'exam': Exam,
    }
    M = model_map.get(linked_type)
    if M is None:
        return False
    try:
        return db.session.get(M, int(linked_id)) is not None
    except Exception:
        return False

# ───────────────────────────────────────────────────────────
# 帖子 CRUD
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts', methods=['GET'])
@limiter.limit('120/minute')
def list_posts():
    """帖子列表。支持：
      - ?category=xxx 分类筛选
      - ?sort=new|hot  排序（默认 new）
      - ?q=关键字      标题搜索（LIKE %q%）
      - ?page=1&per_page=20 分页
      - ?linked_type=question&linked_id=123 轻联动过滤
      - ?tag=链表           标签精确过滤
      - ?course_id=9        班级圈子（课程）过滤
    """
    viewer = verify_token()
    category = request.args.get('category', '').strip() or None
    sort = request.args.get('sort', 'new').strip()
    q = request.args.get('q', '').strip()
    linked_type = request.args.get('linked_type', '').strip() or None
    linked_id = request.args.get('linked_id', type=int)
    resolved = request.args.get('resolved', '').strip()
    tag = request.args.get('tag', '').strip() or None
    course_id = request.args.get('course_id', type=int)
    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(100, request.args.get('per_page', 20, type=int))

    if category and not _validate_category(category):
        return _err('无效分类', 400)
    if sort not in ('new', 'hot'):
        sort = 'new'
    if linked_type and not _validate_linked_type(linked_type):
        return _err('无效关联类型', 400)

    # hidden 过滤：教师能看到全部，普通用户只能看到未被折叠的 + 自己的被折叠帖
    if viewer and viewer.role == 'teacher':
        query = CommunityPost.query.filter_by(deleted=False)
    else:
        query = CommunityPost.query.filter_by(deleted=False)
        query = query.filter(or_(
            CommunityPost.hidden == False,  # noqa: E712
            CommunityPost.author_id == (viewer.id if viewer else -1),
        ))
    if category:
        query = query.filter_by(category=category)
    if q:
        query = query.filter(or_(
            CommunityPost.title.ilike(f'%{q}%'),
            CommunityPost.content.ilike(f'%{q}%'),
        ))
    if linked_type and linked_id:
        query = query.filter_by(linked_type=linked_type, linked_id=linked_id)
    if tag:
        # tags 以逗号分隔存储；先精确匹配首尾，再兼容中段
        query = query.filter(or_(
            CommunityPost.tags == tag,
            CommunityPost.tags.ilike(f'{tag},%'),
            CommunityPost.tags.ilike(f'%,{tag}'),
            CommunityPost.tags.ilike(f'%,{tag},%'),
        ))
    if course_id:
        query = query.filter_by(course_id=course_id)
    if resolved in ('1', 'true', 'yes'):
        query = query.filter_by(is_resolved=True)
    elif resolved in ('0', 'false', 'no'):
        query = query.filter_by(is_resolved=False)

    if sort == 'hot':
        # 热帖 = like_count + comment_count*2，未加 Redis 热计数时用 DB 字段
        query = query.order_by(desc(CommunityPost.like_count + CommunityPost.comment_count * 2))
    else:
        query = query.order_by(desc(CommunityPost.created_at))

    paginated = query.paginate(page=page, per_page=per_page, error_out=False)

    # N+1 优化：预批量查询 viewer 对这批帖子的点赞/收藏
    posts_list = paginated.items
    post_ids = [p.id for p in posts_list]
    viewer_liked_ids = set()
    viewer_fav_ids = set()
    if viewer and post_ids:
        likes = CommunityLike.query.filter(
            CommunityLike.user_id == viewer.id,
            CommunityLike.target_type == 'post',
            CommunityLike.target_id.in_(post_ids),
        ).all()
        viewer_liked_ids = {l.target_id for l in likes}
        favs = CommunityFavorite.query.filter(
            CommunityFavorite.user_id == viewer.id,
            CommunityFavorite.post_id.in_(post_ids),
        ).all()
        viewer_fav_ids = {f.post_id for f in favs}

    posts = [_post_serialize(p, viewer, viewer_liked_ids, viewer_fav_ids) for p in posts_list]
    return _ok({
        'items': posts,
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
        'has_next': paginated.has_next,
        'has_prev': paginated.has_prev,
        'categories': [{'value': v, 'label': CommunityCategoryEnum.label(v)}
                       for v in CommunityCategoryEnum.ALL],
    })

@api_community_bp.route('/community/posts/<int:post_id>', methods=['GET'])
@limiter.limit('120/minute')
def get_post(post_id):
    viewer = verify_token()
    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    comments = CommunityComment.query.filter_by(
        post_id=post_id, deleted=False
    ).order_by(CommunityComment.created_at.asc()).all()

    post_data = _post_serialize(post, viewer)
    post_data['comments'] = [_comment_serialize(c, viewer) for c in comments]
    return _ok(post_data)

@api_community_bp.route('/community/posts', methods=['POST'])
@limiter.limit('10/minute')
def create_post():
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    content = (data.get('content') or '').strip()
    category = data.get('category') or 'other'
    linked_type = data.get('linked_type')
    linked_id = data.get('linked_id')
    is_anonymous = bool(data.get('is_anonymous', False))
    tags, tag_err = _normalize_tags(data.get('tags'))
    poll_options = data.get('poll_options')
    course_id = data.get('course_id')
    try:
        bounty_points = int(data.get('bounty_points') or 0)
    except (TypeError, ValueError):
        return _err('悬赏积分格式无效')

    if not title or len(title) > 100:
        return _err('标题必填且 ≤ 100 字')
    if not content or len(content) > 5000:
        return _err('正文必填且 ≤ 5000 字')
    if not _validate_category(category):
        return _err('无效分类')
    if tag_err:
        return _err(tag_err)
    if poll_options is not None and not isinstance(poll_options, list):
        return _err('投票选项格式无效')
    if linked_type or linked_id:
        if not _validate_linked_type(linked_type) or not linked_id:
            return _err('关联类型和 ID 必须同时有效')
        if not _check_link_exists(linked_type, linked_id):
            return _err('关联的题目/作业/考试不存在')
    if course_id:
        try:
            course_id = int(course_id)
        except (TypeError, ValueError):
            return _err('圈子（课程）ID 无效')
        if not db.session.get(Course, course_id):
            return _err('圈子（课程）不存在')
    if bounty_points < 0 or bounty_points > 100:
        return _err('悬赏积分须在 0–100 之间')
    if bounty_points and linked_type != 'question':
        return _err('悬赏仅支持关联题目的求助帖')
    if bounty_points:
        stat = _get_stat(user.id)
        if (stat.points if stat else 0) < bounty_points:
            return _err('社区积分不足，无法设置该悬赏')

    # 匿名序号：同一用户匿名帖序号递增
    anon_index = None
    if is_anonymous:
        max_idx = db.session.query(func.max(CommunityPost.anon_index)).filter(
            CommunityPost.author_id == user.id,
            CommunityPost.is_anonymous == True,
        ).scalar()
        anon_index = (max_idx or 0) + 1

    post = CommunityPost(
        title=title,
        content=content,
        category=category,
        author_id=user.id,
        linked_type=linked_type,
        linked_id=linked_id,
        is_anonymous=is_anonymous,
        anon_index=anon_index,
        tags=tags,
        course_id=course_id or None,
        bounty_points=bounty_points,
    )
    db.session.add(post)
    db.session.flush()

    if poll_options is not None:
        poll_err = _save_poll_options(post, poll_options)
        if poll_err:
            db.session.rollback()
            return _err(poll_err)

    # 第三批：发帖积分 + 悬赏冻结（采纳后转给最佳答案作者）
    _award_points(user.id, 5, 'post', 'post', post.id)
    if bounty_points:
        _award_points(user.id, -bounty_points, 'bounty_hold', 'post', post.id)

    _notify_mentions(content, user.id, post.id)
    db.session.commit()

    return _ok(_post_serialize(post, user)), 201

@api_community_bp.route('/community/posts/<int:post_id>', methods=['PUT'])
@limiter.limit('60/minute')
def update_post(post_id):
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)
    if post.author_id != user.id:
        return _err('无权编辑他人帖子', 403)

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        t = data['title'].strip()
        if not t or len(t) > 100:
            return _err('标题必填且 ≤ 100 字')
        post.title = t
    if 'content' in data:
        c = data['content'].strip()
        if not c or len(c) > 5000:
            return _err('正文必填且 ≤ 5000 字')
        post.content = c
        _notify_mentions(c, user.id, post.id)
    if 'category' in data:
        if not _validate_category(data['category']):
            return _err('无效分类')
        post.category = data['category']
    if 'tags' in data:
        tags, tag_err = _normalize_tags(data.get('tags'))
        if tag_err:
            return _err(tag_err)
        post.tags = tags
    if 'course_id' in data:
        cid = data.get('course_id')
        if cid in (None, ''):
            post.course_id = None
        else:
            try:
                cid = int(cid)
            except (TypeError, ValueError):
                return _err('圈子（课程）ID 无效')
            if not db.session.get(Course, cid):
                return _err('圈子（课程）不存在')
            post.course_id = cid

    db.session.commit()
    return _ok(_post_serialize(post, user))

@api_community_bp.route('/community/posts/<int:post_id>', methods=['DELETE'])
@limiter.limit('60/minute')
def delete_post(post_id):
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    # 权限：作者本人 / 教师
    if post.author_id != user.id and user.role != 'teacher':
        return _err('无权删除', 403)

    # 第三批：未发放的悬赏在删除时退回作者
    if post.bounty_points and not post.bounty_rewarded:
        _award_points(post.author_id, post.bounty_points, 'bounty_refund', 'post', post.id)
        post.bounty_rewarded = True

    post.deleted = True
    db.session.commit()
    return _ok({'deleted': True})

@api_community_bp.route('/community/posts/<int:post_id>/like', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def like_post(post_id):
    user, err = require_login()
    if err:
        return err

    value = request.method == 'POST'
    ok, error, code = _toggle_like('post', post_id, user, value)
    if not ok:
        return _err(error, code)

    post = db.session.get(CommunityPost, post_id)
    return _ok({'liked': value, 'like_count': post.like_count})

@api_community_bp.route('/community/comments/<int:comment_id>/like', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def like_comment(comment_id):
    user, err = require_login()
    if err:
        return err

    value = request.method == 'POST'
    ok, error, code = _toggle_like('comment', comment_id, user, value)
    if not ok:
        return _err(error, code)

    comment = db.session.get(CommunityComment, comment_id)
    return _ok({'liked': value, 'like_count': comment.like_count})

# ───────────────────────────────────────────────────────────
# 评论
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/<int:post_id>/comments', methods=['GET'])
@limiter.limit('120/minute')
def list_comments(post_id):
    viewer = verify_token()

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    comments = CommunityComment.query.filter_by(
        post_id=post_id, deleted=False
    ).order_by(CommunityComment.created_at.asc()).all()

    # N+1 优化：预批量查询 viewer 对这批评论的点赞
    comment_ids = [c.id for c in comments]
    comment_liked_ids = set()
    if viewer and comment_ids:
        likes = CommunityLike.query.filter(
            CommunityLike.user_id == viewer.id,
            CommunityLike.target_type == 'comment',
            CommunityLike.target_id.in_(comment_ids),
        ).all()
        comment_liked_ids = {l.target_id for l in likes}

    return _ok([_comment_serialize(c, viewer, comment_liked_ids) for c in comments])

@api_community_bp.route('/community/posts/<int:post_id>/comments', methods=['POST'])
@limiter.limit('30/minute')
def create_comment(post_id):
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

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
        parent = db.session.get(CommunityComment, parent_id)
        if not parent or parent.deleted or parent.post_id != post_id:
            return _err('回复的评论不存在或不属于该帖子')

    anon_index = None
    if is_anonymous:
        max_idx = db.session.query(func.max(CommunityComment.anon_index)).filter(
            CommunityComment.author_id == user.id,
            CommunityComment.is_anonymous == True,
        ).scalar()
        anon_index = (max_idx or 0) + 1

    comment = CommunityComment(
        post_id=post_id,
        author_id=user.id,
        content=content,
        parent_id=parent_id or None,
        is_anonymous=is_anonymous,
        anon_index=anon_index,
    )
    db.session.add(comment)
    post.comment_count = (post.comment_count or 0) + 1
    db.session.flush()

    # 第三批：评论 +2 积分
    _award_points(user.id, 2, 'comment', 'comment', comment.id)

    # 楼中楼：回复通知父评论作者；一级评论通知帖子作者
    if parent:
        _notify(parent.author_id, user.id, 'reply', post_id=post_id,
                comment_id=comment.id, content=content)
    else:
        _notify(post.author_id, user.id, 'comment', post_id=post_id,
                comment_id=comment.id, content=content)
    _notify_mentions(content, user.id, post_id, comment.id)

    db.session.commit()

    return _ok(_comment_serialize(comment, user)), 201

@api_community_bp.route('/community/comments/<int:comment_id>', methods=['DELETE'])
@limiter.limit('60/minute')
def delete_comment(comment_id):
    user, err = require_login()
    if err:
        return err

    comment = db.session.get(CommunityComment, comment_id)
    if not comment or comment.deleted:
        return _err('评论不存在或已删除', 404)

    # 权限：评论作者 / 帖子作者 / 教师
    post = db.session.get(CommunityPost, comment.post_id)
    is_post_author = post and post.author_id == user.id
    if (comment.author_id != user.id
            and not is_post_author
            and user.role != 'teacher'):
        return _err('无权删除', 403)

    # 楼中楼：删除父评论时级联软删其所有子孙回复
    to_delete = [comment]
    queue = [comment.id]
    while queue:
        children = CommunityComment.query.filter(
            CommunityComment.parent_id == queue.pop(0),
            CommunityComment.deleted == False,
        ).all()
        for child in children:
            to_delete.append(child)
            queue.append(child.id)
    for c in to_delete:
        c.deleted = True
    if post:
        post.comment_count = max(0, (post.comment_count or 0) - len(to_delete))
    db.session.commit()
    return _ok({'deleted': True, 'affected': len(to_delete)})

# ───────────────────────────────────────────────────────────
# 轻联动：按关联类型查帖子
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/linked/<linked_type>/<int:linked_id>', methods=['GET'])
@limiter.limit('120/minute')
def list_linked_posts(linked_type, linked_id):
    """轻联动端点：前端从题目/作业/考试详情页的「讨论」tab 调用。

    返回该题目/作业/考试关联的所有未删除帖子，格式与 list_posts 一致但不分页。
    """
    viewer = verify_token()

    if not _validate_linked_type(linked_type):
        return _err('无效关联类型', 400)

    posts = CommunityPost.query.filter_by(
        linked_type=linked_type,
        linked_id=linked_id,
        deleted=False,
    ).order_by(desc(CommunityPost.created_at)).all()

    return _ok([_post_serialize(p, viewer) for p in posts])

# ───────────────────────────────────────────────────────────
# 第一批扩充：收藏
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/<int:post_id>/favorite', methods=['POST', 'DELETE'])
@limiter.limit('60/minute')
def favorite_post(post_id):
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    existing = CommunityFavorite.query.filter_by(
        post_id=post_id, user_id=user.id
    ).first()

    if request.method == 'POST':
        if not existing:
            db.session.add(CommunityFavorite(post_id=post_id, user_id=user.id))
            post.favorite_count = (post.favorite_count or 0) + 1
            db.session.commit()
        favorited = True
    else:
        if existing:
            db.session.delete(existing)
            post.favorite_count = max(0, (post.favorite_count or 0) - 1)
            db.session.commit()
        favorited = False

    return _ok({'favorited': favorited, 'favorite_count': post.favorite_count})

@api_community_bp.route('/community/favorites', methods=['GET'])
@limiter.limit('120/minute')
def list_favorites():
    user, err = require_login()
    if err:
        return err

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, request.args.get('per_page', 20, type=int))

    query = CommunityPost.query.join(
        CommunityFavorite, CommunityFavorite.post_id == CommunityPost.id
    ).filter(
        CommunityFavorite.user_id == user.id,
        CommunityPost.deleted == False,
    ).order_by(desc(CommunityFavorite.created_at))

    paginated = query.paginate(page=page, per_page=per_page, error_out=False)
    return _ok({
        'items': [_post_serialize(p, user) for p in paginated.items],
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
    })

# ───────────────────────────────────────────────────────────
# 第一批扩充：已解决标记
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/<int:post_id>/resolve', methods=['PUT'])
@limiter.limit('60/minute')
def resolve_post(post_id):
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    is_post_author = post.author_id == user.id
    is_teacher_role = user.role == 'teacher'
    if not is_post_author and not is_teacher_role:
        return _err('只有作者或教师可以标记', 403)

    data = request.get_json(silent=True) or {}
    resolved = bool(data.get('resolved', True))
    post.is_resolved = resolved
    post.resolved_at = utcnow() if resolved else None
    post.resolved_by = user.id if resolved else None

    if resolved and not is_post_author:
        _notify(post.author_id, user.id, 'resolve', post_id=post.id,
                content='你的帖子已被标记为已解决')
    db.session.commit()

    return _ok(_post_serialize(post, user))

# ───────────────────────────────────────────────────────────
# 第二批扩充：投票帖
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/<int:post_id>/vote', methods=['POST'])
@limiter.limit('60/minute')
def vote_post(post_id):
    """投票：一个用户对同一帖只保留一票，可改投。"""
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)

    data = request.get_json(silent=True) or {}
    try:
        option_id = int(data.get('option_id'))
    except (TypeError, ValueError):
        return _err('请选择一个投票选项')

    option = CommunityPollOption.query.filter_by(
        id=option_id, post_id=post_id
    ).first()
    if not option:
        return _err('投票选项不存在', 404)

    vote = CommunityPollVote.query.filter_by(
        post_id=post_id, user_id=user.id
    ).first()
    if vote:
        vote.option_id = option.id
    else:
        db.session.add(CommunityPollVote(
            post_id=post_id, option_id=option.id, user_id=user.id
        ))
    db.session.commit()

    return _ok(_poll_serialize(post, user))

# ───────────────────────────────────────────────────────────
# 第二批扩充：采纳答案
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/posts/<int:post_id>/accept', methods=['PUT'])
@limiter.limit('60/minute')
def accept_answer(post_id):
    """采纳回答：仅帖子作者可操作；采纳后帖子自动标记已解决。"""
    user, err = require_login()
    if err:
        return err

    post = db.session.get(CommunityPost, post_id)
    if not post or post.deleted:
        return _err('帖子不存在或已删除', 404)
    if post.author_id != user.id:
        return _err('只有帖子作者可以采纳答案', 403)

    data = request.get_json(silent=True) or {}
    comment_id = data.get('comment_id')

    if not comment_id:
        post.accepted_comment_id = None
        post.is_resolved = False
        post.resolved_at = None
        post.resolved_by = None
        db.session.commit()
        return _ok(_post_serialize(post, user))

    try:
        comment_id = int(comment_id)
    except (TypeError, ValueError):
        return _err('无效的回答 ID')

    comment = db.session.get(CommunityComment, comment_id)
    if not comment or comment.deleted or comment.post_id != post_id:
        return _err('回答不存在或不属于该帖子', 404)

    changed = post.accepted_comment_id != comment.id
    post.accepted_comment_id = comment.id
    post.is_resolved = True
    post.resolved_at = utcnow()
    post.resolved_by = user.id
    if changed:
        # 第三批：采纳 +15 积分，悬赏转给最佳答案作者（仅首次采纳发放）
        _award_points(comment.author_id, 15, 'accept', 'comment', comment.id)
        if post.bounty_points and not post.bounty_rewarded:
            _award_points(comment.author_id, post.bounty_points,
                          'bounty_reward', 'post', post.id)
            post.bounty_rewarded = True
        _notify(comment.author_id, user.id, 'accept', post_id=post.id,
                comment_id=comment.id, content='你的回答被采纳为最佳答案')
        # v6.1 跨模块掌握度信号：被采纳回答视为对帖子标签对应知识点的掌握验证
        # 权重 0.3（弱于考试/作业的 1.0），避免刷社区回答刷高掌握度
        try:
            from api.learning_engine import update_mastery, resolve_kp_ids_by_names
            tag_names = (post.tags or '').split(',') if post.tags else []
            kp_ids = resolve_kp_ids_by_names(tag_names)
            if kp_ids:
                update_mastery(comment.author_id, kp_ids, 0.3)
        except Exception as e:
            # 掌握度更新为非关键路径，失败不影响采纳主流程
            from utils.logger import logger
            logger.warning('community accept mastery update failed: %s', e)
    db.session.commit()

    return _ok(_post_serialize(post, user))

def _format_question_options(options):
    """把题目选项格式化成可读文本（兼容字符串/字典两种历史形态）。"""
    if not isinstance(options, list):
        return ''
    lines = []
    for index, item in enumerate(options):
        letter = chr(ord('A') + index)
        if isinstance(item, dict):
            text = item.get('text') or item.get('value') or item.get('label') or ''
        else:
            text = item
        text = str(text).strip()
        if text:
            lines.append(f'{letter}. {text}')
    return '\n'.join(lines)

@api_community_bp.route('/community/ask-from-wrong-record', methods=['POST'])
@limiter.limit('10/minute')
def ask_from_wrong_record():
    """错题一键求助：由错题记录生成关联题目的求助帖（category=help）。"""
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    try:
        record_id = int(data.get('wrong_record_id'))
    except (TypeError, ValueError):
        return _err('错题记录 ID 无效')

    record = db.session.get(WrongAnswerRecord, record_id)
    if not record or record.user_id != user.id:
        return _err('错题记录不存在', 404)
    question = record.question
    if not question:
        return _err('关联题目不存在', 404)

    try:
        bounty_points = int(data.get('bounty_points') or 0)
    except (TypeError, ValueError):
        return _err('悬赏积分格式无效')
    if bounty_points < 0 or bounty_points > 100:
        return _err('悬赏积分须在 0–100 之间')
    if bounty_points:
        stat = _get_stat(user.id)
        if (stat.points if stat else 0) < bounty_points:
            return _err('社区积分不足，无法设置该悬赏')

    is_anonymous = bool(data.get('is_anonymous', False))
    stem = (question.content or '').strip()
    one_line = re.sub(r'\s+', ' ', stem)
    title = (data.get('title') or '').strip() or f'【错题求助】{one_line[:80]}'
    if len(title) > 100:
        return _err('标题必填且 ≤ 100 字')

    custom_content = (data.get('content') or '').strip()
    if custom_content:
        content = custom_content[:5000]
    else:
        parts = ['我在错题本里遇到这道题，想请同学帮忙讲解正确思路。', '']
        if stem:
            parts.append(f'题目：{stem}')
        option_text = _format_question_options(question.options)
        if option_text:
            parts.append(option_text)
        if record.wrong_answer:
            parts.append(f'我的答案：{record.wrong_answer}')
        content = '\n'.join(parts)[:5000]

    tags, tag_err = _normalize_tags(data.get('tags'))
    if tag_err:
        return _err(tag_err)
    if tags is None and question.knowledge:
        # 知识点可能是逗号分隔的长串，自动取前 5 个作为标签，不阻断求助
        tags, _ = _normalize_tags(','.join((question.knowledge or '').split(',')[:5]))

    anon_index = None
    if is_anonymous:
        max_idx = db.session.query(func.max(CommunityPost.anon_index)).filter(
            CommunityPost.author_id == user.id,
            CommunityPost.is_anonymous == True,
        ).scalar()
        anon_index = (max_idx or 0) + 1

    post = CommunityPost(
        title=title,
        content=content,
        category='help',
        author_id=user.id,
        linked_type='question',
        linked_id=question.id,
        is_anonymous=is_anonymous,
        anon_index=anon_index,
        tags=tags,
        course_id=question.course_id,
        bounty_points=bounty_points,
    )
    db.session.add(post)
    db.session.flush()

    _award_points(user.id, 5, 'post', 'post', post.id)
    if bounty_points:
        _award_points(user.id, -bounty_points, 'bounty_hold', 'post', post.id)

    _notify_mentions(content, user.id, post.id)
    db.session.commit()

    return _ok(_post_serialize(post, user)), 201