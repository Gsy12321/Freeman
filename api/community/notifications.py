"""社区中心 拆分产物（v8.0 Phase A）：子域 notifications。

整段搬移自 api/community_routes.py L1023-L1095（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


# ───────────────────────────────────────────────────────────
# 第一批扩充：@通知 / 消息中心
# ───────────────────────────────────────────────────────────

@api_community_bp.route('/community/notifications', methods=['GET'])
@limiter.limit('120/minute')
def list_notifications():
    user, err = require_login()
    if err:
        return err

    page = max(1, request.args.get('page', 1, type=int))
    per_page = min(50, request.args.get('per_page', 20, type=int))
    unread_only = request.args.get('unread_only', '').lower() in ('1', 'true', 'yes')

    query = CommunityNotification.query.filter_by(user_id=user.id)
    if unread_only:
        query = query.filter_by(is_read=False)
    query = query.order_by(desc(CommunityNotification.created_at))

    paginated = query.paginate(page=page, per_page=per_page, error_out=False)
    unread = CommunityNotification.query.filter_by(
        user_id=user.id, is_read=False
    ).count()

    return _ok({
        'items': [n.to_dict() for n in paginated.items],
        'page': page,
        'per_page': per_page,
        'total': paginated.total,
        'pages': paginated.pages,
        'unread': unread,
    })

@api_community_bp.route('/community/notifications/unread-count', methods=['GET'])
@limiter.limit('120/minute')
def unread_notification_count():
    user, err = require_login()
    if err:
        return err
    count = CommunityNotification.query.filter_by(
        user_id=user.id, is_read=False
    ).count()
    return _ok({'unread': count})

@api_community_bp.route('/community/notifications/<int:notification_id>/read', methods=['PUT'])
@limiter.limit('120/minute')
def read_notification(notification_id):
    user, err = require_login()
    if err:
        return err

    n = db.session.get(CommunityNotification, notification_id)
    if not n or n.user_id != user.id:
        return _err('通知不存在', 404)
    n.is_read = True
    db.session.commit()
    return _ok({'read': True})

@api_community_bp.route('/community/notifications/read-all', methods=['PUT'])
@limiter.limit('60/minute')
def read_all_notifications():
    user, err = require_login()
    if err:
        return err
    updated = CommunityNotification.query.filter_by(
        user_id=user.id, is_read=False
    ).update({CommunityNotification.is_read: True})
    db.session.commit()
    return _ok({'updated': updated})