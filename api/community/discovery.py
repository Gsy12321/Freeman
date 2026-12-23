"""社区中心 拆分产物（v8.0 Phase A）：子域 discovery。

整段搬移自 api/community_routes.py L913-L2189（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


# ───────────────────────────────────────────────────────────
# 分类枚举（前端下拉框需要）
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/categories', methods=['GET'])
@limiter.limit('60/minute')
def list_categories():
    """返回所有分类的 value + label。公开端点，前端发帖页 select 用。"""
    return _ok([
        {'value': v, 'label': CommunityCategoryEnum.label(v)}
        for v in CommunityCategoryEnum.ALL
    ])

# ───────────────────────────────────────────────────────────
# 第一批扩充：图片 / 附件上传
# ───────────────────────────────────────────────────────────

_COMMUNITY_ALLOWED_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.webp',
    '.pdf', '.doc', '.docx', '.txt', '.md', '.zip', '.rar', '.7z',
}

@api_community_bp.route('/community/upload', methods=['POST'])
@limiter.limit('30/minute')
def upload_attachment():
    user, err = require_login()
    if err:
        return err

    file = request.files.get('file')
    if not file or not file.filename:
        return _err('请选择文件')

    import os
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in _COMMUNITY_ALLOWED_EXTS:
        return _err('仅支持图片(png/jpg/jpeg/gif/webp)或文档(pdf/doc/docx/txt/md/zip)')

    try:
        stored, size = save_upload(file, 'community')
    except ValueError as e:
        return _err(str(e))

    return _ok({
        'url': f'/uploads/{stored}',
        'name': file.filename,
        'size': size,
        'is_image': ext in {'.png', '.jpg', '.jpeg', '.gif', '.webp'},
    }), 201

# ───────────────────────────────────────────────────────────
# 第二批扩充：热门标签
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/tags', methods=['GET'])
@limiter.limit('120/minute')
def list_tags():
    """热门标签：聚合未删除帖子的 tags，按出现次数倒序取前 20。"""
    rows = db.session.query(CommunityPost.tags).filter(
        CommunityPost.deleted == False,
        CommunityPost.tags.isnot(None),
        CommunityPost.tags != '',
    ).all()

    counter = Counter()
    for (tags_text,) in rows:
        for t in (tags_text or '').split(','):
            t = t.strip()
            if t:
                counter[t] += 1

    return _ok([
        {'tag': tag, 'count': count}
        for tag, count in counter.most_common(20)
    ])

@api_community_bp.route('/community/feed', methods=['GET'])
@limiter.limit('120/minute')
def moment_feed():
    """动态流：recommend 推荐 / follow 关注 / user 个人 / topic 话题。

    公开流用 before_id 游标（倒序插入下不会翻页漂移）。"""
    viewer = verify_token()
    tab = (request.args.get('tab') or 'recommend').strip()
    before_id = request.args.get('before_id', type=int)
    limit = min(50, max(1, request.args.get('limit', 20, type=int)))

    query = CommunityMoment.query
    if tab == 'follow':
        user, err = require_login()
        if err:
            return err
        viewer = user
        query = query.filter(db.session.query(UserFollow.id).filter(
            UserFollow.follower_id == viewer.id,
            UserFollow.followee_id == CommunityMoment.author_id,
        ).exists())
    elif tab == 'user':
        user_id = request.args.get('user_id', type=int)
        if not user_id:
            return _err('缺少 user_id')
        author = db.session.get(User, user_id)
        if not author:
            return _err('用户不存在', 404)
        query = query.filter(CommunityMoment.author_id == user_id)
        can_see_anon = viewer is not None and (
            viewer.id == user_id or viewer.role == 'teacher'
        )
        if not can_see_anon:
            query = query.filter(CommunityMoment.is_anonymous == False)  # noqa: E712
    elif tab == 'topic':
        topic_id = request.args.get('topic_id', type=int)
        if not topic_id:
            return _err('缺少 topic_id')
        query = query.filter(db.session.query(CommunityMomentTopic.id).filter(
            CommunityMomentTopic.topic_id == topic_id,
            CommunityMomentTopic.moment_id == CommunityMoment.id,
        ).exists())
    elif tab != 'recommend':
        return _err('无效的动态流类型')

    query = _apply_moment_filters(query, viewer)
    if before_id:
        query = query.filter(CommunityMoment.id < before_id)
    rows = query.order_by(desc(CommunityMoment.id)).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = _serialize_moments(rows, viewer)
    return _ok({
        'items': items,
        'next_cursor': rows[-1].id if (has_more and rows) else None,
        'has_more': has_more,
    })