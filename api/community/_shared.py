"""社区中心 拆分产物（v8.0 Phase A）：跨子域共享层。

整段搬移自 api/community_routes.py：原文件顶部 import、Blueprint、以及被两个以上子域引用的 helper/常量。
逻辑零改动；下划线名靠 __all__ 显式导出，供子域 `from ._shared import *` 取用。
"""
# -*- coding: utf-8 -*-
"""v5.29 社区中心 · Phase 1 论坛 MVP — 后端 API 蓝图。

挂载：app.py 统一 url_prefix='/api'
端点清单（13 个）：
  GET    /posts                 public    帖子列表
  GET    /posts/<id>            public    帖子详情
  POST   /posts                 login     发帖
  PUT    /posts/<id>            author    编辑自己的帖
  DELETE /posts/<id>            author+   软删除帖子
  POST   /posts/<id>/like       login     点赞帖子
  DELETE /posts/<id>/like       login     取消点赞
  GET    /posts/<id>/comments   public    帖子评论列表
  POST   /posts/<id>/comments   login     发表评论
  DELETE /comments/<id>         author+   软删除评论
  POST   /comments/<id>/like    login     评论点赞
  DELETE /comments/<id>/like    login     取消评论点赞
  GET    /posts/linked/<type>/<id>  public  按关联类型查帖子（轻联动）
"""
import re
from collections import Counter
from datetime import timedelta
from flask import Blueprint, request, jsonify
from sqlalchemy import desc, or_, and_, func
from sqlalchemy.exc import IntegrityError
from database import db
from database.models import (
    User, Course, Question, Exam, WrongAnswerRecord, UserFollow,
    CommunityPost, CommunityComment, CommunityLike,
    CommunityFavorite, CommunityNotification, CommunityReport,
    CommunityPollOption, CommunityPollVote, CommunityUserStat, CommunityPointLog,
    CommunityCategoryEnum, CommunityLinkTypeEnum,
    CommunityMoment, CommunityMomentComment, CommunityTopic,
    CommunityMomentTopic, CommunityMomentFavorite,
    CommunityMomentVisibilityEnum, CommunityRepostTypeEnum,
    CommunityDmConversation, CommunityDmMessage, CommunityUserBlock,
    CommunityDmAccessLog,
)
from utils.notify import create_notification
from homework.models import Homework
from utils.security import verify_token, limiter
from utils.permissions import require_login, require_teacher
from utils.redis_cache import cache_key, get_cache, set_cache, delete_cache, delete_pattern
from utils.uploads import save_upload
from utils.timeutil import utcnow, local_day_start


api_community_bp = Blueprint('api_community', __name__)

# Flask 3.x 蓝图的 url_prefix 与 register_blueprint 的 url_prefix 会互相覆盖而非叠加，
# 所以内部路由统一带 /community 前缀（app.register_blueprint 统一挂 /api）
# 最终所有端点地址: /api/community/*

# ───────────────────────────────────────────────────────────
# 工具函数
# ───────────────────────────────────────────────────────────

def _ok(data=None):
    """统一成功响应（与项目其他模块一致：直接返回业务数据本身）"""
    return jsonify(data if data is not None else {})

def _err(msg, code=400):
    """统一错误响应（message 键对齐 request.js 拦截器读取逻辑）"""
    return jsonify({'message': msg}), code

def _hot_like_count(target_type, target_id, db_value):
    """点赞热计数：Redis 命中优先，未命中回写 DB 真值（降级时直接用 DB）。"""
    key = cache_key('community:like', target_type, target_id)
    cached = get_cache(key)
    if cached is not None:
        try:
            return int(cached)
        except (TypeError, ValueError):
            pass
    set_cache(key, int(db_value or 0), 120)
    return int(db_value or 0)

def _refresh_like_cache(target_type, target_id, value):
    set_cache(cache_key('community:like', target_type, target_id), int(value or 0), 120)

def _post_serialize(post, viewer, viewer_liked_ids=None, viewer_fav_ids=None):
    """帖子序列化（viewer 用于匿名权限判断；viewer_liked_ids/viewer_fav_ids 可预查集合避免 N+1）"""
    data = post.to_dict(viewer=viewer)
    if viewer:
        data['liked'] = (post.id in viewer_liked_ids) if viewer_liked_ids is not None else _is_liked('post', post.id, viewer)
        data['favorited'] = (post.id in viewer_fav_ids) if viewer_fav_ids is not None else _is_favorited(post.id, viewer)
    else:
        data['liked'] = False
        data['favorited'] = False
    data['like_count'] = _hot_like_count('post', post.id, post.like_count)
    data['poll'] = _poll_serialize(post, viewer)
    return data

def _poll_serialize(post, viewer):
    """投票序列化：无选项返回 None；计数从投票表聚合。"""
    options = CommunityPollOption.query.filter_by(post_id=post.id).order_by(
        CommunityPollOption.order_index.asc(), CommunityPollOption.id.asc()
    ).all()
    if not options:
        return None

    counts = dict(db.session.query(
        CommunityPollVote.option_id, func.count(CommunityPollVote.id)
    ).filter(CommunityPollVote.post_id == post.id).group_by(
        CommunityPollVote.option_id
    ).all())
    total = sum(counts.values())

    voted_option_id = None
    if viewer:
        vote = CommunityPollVote.query.filter_by(
            post_id=post.id, user_id=viewer.id
        ).first()
        voted_option_id = vote.option_id if vote else None

    return {
        'options': [{
            'id': o.id,
            'text': o.text,
            'vote_count': counts.get(o.id, 0),
            'percent': round(counts.get(o.id, 0) * 100 / total) if total else 0,
        } for o in options],
        'total_votes': total,
        'voted_option_id': voted_option_id,
        'can_vote': viewer is not None,
    }

def _get_stat(user_id, create=False):
    stat = CommunityUserStat.query.filter_by(user_id=user_id).first()
    if not stat and create:
        stat = CommunityUserStat(user_id=user_id, points=0)
        db.session.add(stat)
        db.session.flush()
    return stat

def _award_points(user_id, delta, reason, related_type=None, related_id=None):
    """积分入账（delta 可为负）：账户不存在时自动创建，并记一条流水。"""
    delta = int(delta or 0)
    if not user_id or delta == 0:
        return None
    stat = _get_stat(user_id, create=True)
    stat.points = max(0, (stat.points or 0) + delta)
    db.session.add(CommunityPointLog(
        user_id=user_id, delta=delta, reason=reason,
        related_type=related_type, related_id=related_id,
    ))
    return stat

def _comment_serialize(comment, viewer, viewer_liked_ids=None):
    data = comment.to_dict(viewer=viewer)
    if viewer:
        data['liked'] = (comment.id in viewer_liked_ids) if viewer_liked_ids is not None else _is_liked('comment', comment.id, viewer)
    else:
        data['liked'] = False
    data['like_count'] = _hot_like_count('comment', comment.id, comment.like_count)
    return data

def _is_liked(target_type, target_id, user):
    if not user:
        return False
    return CommunityLike.query.filter_by(
        target_type=target_type, target_id=target_id, user_id=user.id
    ).first() is not None

def _is_favorited(post_id, user):
    if not user:
        return False
    return CommunityFavorite.query.filter_by(
        post_id=post_id, user_id=user.id
    ).first() is not None

# ── @提及 / 通知 ──────────────────────────────────────────

_MENTION_RE = re.compile(r'@([A-Za-z0-9_\u4e00-\u9fa5-]{1,20})')

def _extract_mentions(text):
    """从正文提取 @username（去重，忽略不存在的用户）。"""
    if not text:
        return []
    names = {m for m in _MENTION_RE.findall(text)}
    if not names:
        return []
    return User.query.filter(User.username.in_(names)).all()

def _notify(user_id, actor_id, ntype, post_id=None, comment_id=None, content=None,
            moment_id=None, moment_comment_id=None):
    """写一条社区通知；自己触发的动作不再通知自己。"""
    if not user_id or user_id == actor_id:
        return None
    n = CommunityNotification(
        user_id=user_id,
        actor_id=actor_id,
        type=ntype,
        post_id=post_id,
        comment_id=comment_id,
        moment_id=moment_id,
        moment_comment_id=moment_comment_id,
        content=(content or '')[:200] or None,
    )
    db.session.add(n)
    return n

# ───────────────────────────────────────────────────────────
# 点赞（帖子 + 评论共用一套逻辑）
# ───────────────────────────────────────────────────────────

def _toggle_like(target_type, target_id, user, value):
    """点赞/取消点赞；value=True 点赞，value=False 取消。

    target_type: post/comment（论坛）与 moment/mcomment（动态）共用同一张点赞表。
    返回 (ok, error, status_code)"""
    if target_type not in ('post', 'comment', 'moment', 'mcomment'):
        return False, '无效点赞目标类型', 400

    # 校验目标存在
    if target_type == 'post':
        obj = db.session.get(CommunityPost, target_id)
        if not obj or obj.deleted:
            return False, '帖子不存在或已删除', 404
    elif target_type == 'comment':
        obj = db.session.get(CommunityComment, target_id)
        if not obj or obj.deleted:
            return False, '评论不存在或已删除', 404
    elif target_type == 'moment':
        obj = db.session.get(CommunityMoment, target_id)
        if not obj or obj.deleted:
            return False, '动态不存在或已删除', 404
    else:
        obj = db.session.get(CommunityMomentComment, target_id)
        if not obj or obj.deleted:
            return False, '评论不存在或已删除', 404

    existing = CommunityLike.query.filter_by(
        target_type=target_type, target_id=target_id, user_id=user.id
    ).first()

    delta = 0
    if value and not existing:
        db.session.add(CommunityLike(
            target_type=target_type, target_id=target_id, user_id=user.id
        ))
        delta = 1
    elif not value and existing:
        db.session.delete(existing)
        delta = -1
    # else: 已点赞重复点赞 / 已取消重复取消 —— 幂等，直接返回

    if delta != 0:
        obj.like_count = max(0, obj.like_count + delta)
        # 第三批：被点赞方 +1 积分（自赞不计）
        if delta == 1 and obj.author_id != user.id:
            _award_points(obj.author_id, 1, 'like', target_type, target_id)
        db.session.commit()
        _refresh_like_cache(target_type, target_id, obj.like_count)
    else:
        _refresh_like_cache(target_type, target_id, obj.like_count)

    return True, None, 200

# ───────────────────────────────────────────────────────────
# 第一批扩充：举报 + 折叠
# ───────────────────────────────────────────────────────────

def _require_teacher():
    user = verify_token()
    if not user:
        return None, _err('请先登录', 401)
    if user.role != 'teacher':
        return None, _err('无权访问', 403)
    return user, None

def _load_report_target(target_type, target_id):
    model_map = {
        'post': CommunityPost,
        'comment': CommunityComment,
        'moment': CommunityMoment,
        'mcomment': CommunityMomentComment,
        'dm_message': CommunityDmMessage,
    }
    model = model_map.get(target_type)
    return db.session.get(model, target_id) if model else None

# ═══════════════════════════════════════════════════════════
# v7.25 微博化：动态（moment）
# 与论坛帖并行：一句话/短文 + 转发引用 + 话题 + 关注流 + 私信（P2 另段）
# ═══════════════════════════════════════════════════════════

def _moment_visibility_clause(viewer):
    """当前 viewer 可见的可见范围条件（不含 deleted/hidden）。"""
    public = CommunityMoment.visibility == CommunityMomentVisibilityEnum.PUBLIC
    if viewer is None:
        return public
    own = CommunityMoment.author_id == viewer.id
    followers_only = CommunityMoment.visibility == CommunityMomentVisibilityEnum.FOLLOWERS
    if viewer.role == 'teacher':
        return or_(public, followers_only, own)
    # 仅关注者可见：作者本人 + 关注了作者的人（相关 EXISTS 命中索引）
    followed_by_viewer = db.session.query(UserFollow.id).filter(
        UserFollow.follower_id == viewer.id,
        UserFollow.followee_id == CommunityMoment.author_id,
    ).exists()
    return or_(public, own, and_(followers_only, followed_by_viewer))

def _apply_moment_filters(query, viewer):
    """统一叠加 deleted / hidden / visibility 过滤（与帖子列表口径对齐）。"""
    query = query.filter(CommunityMoment.deleted == False)  # noqa: E712
    if not (viewer and viewer.role == 'teacher'):
        query = query.filter(or_(
            CommunityMoment.hidden == False,  # noqa: E712
            CommunityMoment.author_id == (viewer.id if viewer else -1),
        ))
    return query.filter(_moment_visibility_clause(viewer))

def _moment_topics_map(moment_ids):
    """批量查动态话题，避免卡片逐条查询。"""
    if not moment_ids:
        return {}
    rows = db.session.query(
        CommunityMomentTopic.moment_id, CommunityTopic.id, CommunityTopic.name,
    ).join(
        CommunityTopic, CommunityTopic.id == CommunityMomentTopic.topic_id
    ).filter(CommunityMomentTopic.moment_id.in_(moment_ids)).all()
    mapping = {}
    for moment_id, topic_id, name in rows:
        mapping.setdefault(moment_id, []).append({'id': topic_id, 'name': name})
    return mapping

def _moment_author_followed_ids(viewer, moments):
    if not viewer or not moments:
        return set()
    author_ids = {m.author_id for m in moments if not m.is_anonymous or m.author_id == viewer.id}
    if not author_ids:
        return set()
    return {row[0] for row in db.session.query(UserFollow.followee_id).filter(
        UserFollow.follower_id == viewer.id,
        UserFollow.followee_id.in_(author_ids),
    ).all()}

def _moment_serialize(moment, viewer, liked_ids=None, fav_ids=None,
                      topics_map=None, followed_ids=None):
    data = moment.to_dict(viewer=viewer)
    data['liked'] = bool(viewer and (
        moment.id in liked_ids if liked_ids is not None else _is_liked('moment', moment.id, viewer)
    ))
    if viewer:
        data['favorited'] = bool(
            moment.id in fav_ids if fav_ids is not None else _is_moment_favorited(moment.id, viewer)
        )
    else:
        data['favorited'] = False
    data['like_count'] = _hot_like_count('moment', moment.id, moment.like_count)
    if topics_map is None:
        data['topics'] = _moment_topics_map([moment.id]).get(moment.id, [])
    else:
        data['topics'] = topics_map.get(moment.id, [])
    data['author_followed'] = bool(
        viewer and not moment.is_anonymous and moment.author_id in (followed_ids or set())
    )
    return data

def _serialize_moments(moments, viewer):
    """feed / 列表统一序列化：一次预查点赞、收藏、话题、关注关系。"""
    ids = [m.id for m in moments]
    liked_ids, fav_ids = set(), set()
    if viewer and ids:
        liked_ids = {row[0] for row in db.session.query(CommunityLike.target_id).filter(
            CommunityLike.user_id == viewer.id,
            CommunityLike.target_type == 'moment',
            CommunityLike.target_id.in_(ids),
        ).all()}
        fav_ids = {row[0] for row in db.session.query(CommunityMomentFavorite.moment_id).filter(
            CommunityMomentFavorite.user_id == viewer.id,
            CommunityMomentFavorite.moment_id.in_(ids),
        ).all()}
    topics_map = _moment_topics_map(ids)
    followed_ids = _moment_author_followed_ids(viewer, moments)
    return [
        _moment_serialize(m, viewer, liked_ids, fav_ids, topics_map, followed_ids)
        for m in moments
    ]

def _is_moment_favorited(moment_id, user):
    if not user:
        return False
    return CommunityMomentFavorite.query.filter_by(
        moment_id=moment_id, user_id=user.id
    ).first() is not None

__all__ = [
    'Blueprint',
    'CommunityCategoryEnum',
    'CommunityComment',
    'CommunityDmAccessLog',
    'CommunityDmConversation',
    'CommunityDmMessage',
    'CommunityFavorite',
    'CommunityLike',
    'CommunityLinkTypeEnum',
    'CommunityMoment',
    'CommunityMomentComment',
    'CommunityMomentFavorite',
    'CommunityMomentTopic',
    'CommunityMomentVisibilityEnum',
    'CommunityNotification',
    'CommunityPointLog',
    'CommunityPollOption',
    'CommunityPollVote',
    'CommunityPost',
    'CommunityReport',
    'CommunityRepostTypeEnum',
    'CommunityTopic',
    'CommunityUserBlock',
    'CommunityUserStat',
    'Counter',
    'Course',
    'Exam',
    'Homework',
    'IntegrityError',
    'Question',
    'User',
    'UserFollow',
    'WrongAnswerRecord',
    '_MENTION_RE',
    '_apply_moment_filters',
    '_award_points',
    '_comment_serialize',
    '_err',
    '_extract_mentions',
    '_get_stat',
    '_hot_like_count',
    '_is_favorited',
    '_is_liked',
    '_is_moment_favorited',
    '_load_report_target',
    '_moment_author_followed_ids',
    '_moment_serialize',
    '_moment_topics_map',
    '_moment_visibility_clause',
    '_notify',
    '_ok',
    '_poll_serialize',
    '_post_serialize',
    '_refresh_like_cache',
    '_require_teacher',
    '_serialize_moments',
    '_toggle_like',
    'and_',
    'api_community_bp',
    'cache_key',
    'create_notification',
    'db',
    'delete_cache',
    'delete_pattern',
    'desc',
    'func',
    'get_cache',
    'jsonify',
    'limiter',
    'local_day_start',
    'or_',
    're',
    'request',
    'require_login',
    'require_teacher',
    'save_upload',
    'set_cache',
    'timedelta',
    'utcnow',
    'verify_token',
]
