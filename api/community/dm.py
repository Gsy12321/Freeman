"""社区中心 拆分产物（v8.0 Phase A）：子域 dm。

整段搬移自 api/community_routes.py L2852-L3273（9 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.community._shared import *  # noqa: F401,F403


# ═══════════════════════════════════════════════════════════
# v7.25 微博化 · P2：私信 / 拉黑 / 合规留痕
# ═══════════════════════════════════════════════════════════

def _are_mutual(a_id, b_id):
    return bool(
        UserFollow.query.filter_by(follower_id=a_id, followee_id=b_id).first()
        and UserFollow.query.filter_by(follower_id=b_id, followee_id=a_id).first()
    )

def _block_row(a_id, b_id):
    return CommunityUserBlock.query.filter(or_(
        and_(CommunityUserBlock.blocker_id == a_id, CommunityUserBlock.blocked_id == b_id),
        and_(CommunityUserBlock.blocker_id == b_id, CommunityUserBlock.blocked_id == a_id),
    )).first()

def _dm_rate_guard(sender_id, receiver_id):
    """非互关的首条后限 1 条/分钟、10 条/天（应用层滑动窗口）。"""
    if _are_mutual(sender_id, receiver_id):
        return None
    now = utcnow()
    last_minute = CommunityDmMessage.query.filter(
        CommunityDmMessage.sender_id == sender_id,
        CommunityDmMessage.receiver_id == receiver_id,
        CommunityDmMessage.created_at >= now - timedelta(minutes=1),
    ).count()
    if last_minute >= 1:
        return '对方尚未关注你，1 分钟内只能发送 1 条私信'
    last_day = CommunityDmMessage.query.filter(
        CommunityDmMessage.sender_id == sender_id,
        CommunityDmMessage.receiver_id == receiver_id,
        CommunityDmMessage.created_at >= now - timedelta(days=1),
    ).count()
    if last_day >= 10:
        return '对方尚未关注你，今日私信已达上限（10 条）'
    return None

def _get_or_create_conversation(a_id, b_id):
    lo, hi = (a_id, b_id) if a_id < b_id else (b_id, a_id)
    conv = CommunityDmConversation.query.filter_by(user_a_id=lo, user_b_id=hi).first()
    if not conv:
        conv = CommunityDmConversation(user_a_id=lo, user_b_id=hi)
        db.session.add(conv)
        db.session.flush()
    return conv

def _create_dm_message(conv, sender, receiver, content, content_type='text'):
    """落一条私信并维护会话最后消息/未读；返回 (消息, 接收方此前是否已有未读)。"""
    was_unread = conv.unread_of(receiver.id) > 0
    now = utcnow()
    msg = CommunityDmMessage(
        conversation_id=conv.id,
        sender_id=sender.id,
        receiver_id=receiver.id,
        content=(content or '')[:2000],
        content_type=content_type,
        created_at=now,
    )
    db.session.add(msg)
    db.session.flush()

    conv.last_message_id = msg.id
    conv.last_message_at = now
    if conv.user_a_id == receiver.id:
        conv.a_unread = (conv.a_unread or 0) + 1
    else:
        conv.b_unread = (conv.b_unread or 0) + 1
    conv.restore_for(receiver.id)
    conv.restore_for(sender.id)
    return msg, was_unread

def _dm_conv_serialize(conv, viewer_id, last_map=None, mutual_ids=None,
                       blocked_by_me=None, blocked_me=None):
    peer = conv.peer_of(viewer_id)
    last = (last_map or {}).get(conv.last_message_id)
    if last is None and last_map is None and conv.last_message_id:
        last = db.session.get(CommunityDmMessage, conv.last_message_id)
    preview = ''
    if last:
        if last.recalled:
            preview = '［消息已撤回］'
        elif last.content_type == 'image':
            preview = '［图片］'
        else:
            preview = (last.content or '')[:40]
    if peer is None:
        is_mutual = False
        is_blocked_by_me = is_blocked_me = False
    else:
        is_mutual = (peer.id in mutual_ids) if mutual_ids is not None else _are_mutual(viewer_id, peer.id)
        is_blocked_by_me = (peer.id in blocked_by_me) if blocked_by_me is not None else bool(
            CommunityUserBlock.query.filter_by(blocker_id=viewer_id, blocked_id=peer.id).first())
        is_blocked_me = (peer.id in blocked_me) if blocked_me is not None else bool(
            CommunityUserBlock.query.filter_by(blocker_id=peer.id, blocked_id=viewer_id).first())
    return {
        'id': conv.id,
        'peer': {'id': peer.id, 'username': peer.username, 'role': peer.role} if peer else None,
        'last_preview': preview,
        'last_message_at': conv.last_message_at.isoformat() if conv.last_message_at else None,
        'unread': conv.unread_of(viewer_id),
        'is_mutual': is_mutual,
        'is_blocked_by_me': is_blocked_by_me,
        'is_blocked_me': is_blocked_me,
        'is_blocked': is_blocked_by_me or is_blocked_me,
        'created_at': conv.created_at.isoformat() if conv.created_at else None,
    }

def _dm_prefetch(uid):
    """一次算好互关/双向拉黑集合，避免会话列表 N+1。"""
    followed = {row[0] for row in db.session.query(UserFollow.followee_id).filter(
        UserFollow.follower_id == uid).all()}
    fans = {row[0] for row in db.session.query(UserFollow.follower_id).filter(
        UserFollow.followee_id == uid).all()}
    my_blocks = {row[0] for row in db.session.query(CommunityUserBlock.blocked_id).filter(
        CommunityUserBlock.blocker_id == uid).all()}
    blocked_me = {row[0] for row in db.session.query(CommunityUserBlock.blocker_id).filter(
        CommunityUserBlock.blocked_id == uid).all()}
    return followed & fans, my_blocks, blocked_me

@api_community_bp.route('/community/dm/conversations', methods=['GET'])
@limiter.limit('120/minute')
def list_dm_conversations():
    user, err = require_login()
    if err:
        return err

    convs = CommunityDmConversation.query.filter(
        or_(
            and_(CommunityDmConversation.user_a_id == user.id,
                 CommunityDmConversation.a_deleted_at.is_(None)),
            and_(CommunityDmConversation.user_b_id == user.id,
                 CommunityDmConversation.b_deleted_at.is_(None)),
        )
    ).order_by(desc(func.coalesce(
        CommunityDmConversation.last_message_at, CommunityDmConversation.created_at
    ))).all()

    last_ids = [c.last_message_id for c in convs if c.last_message_id]
    last_map = {}
    if last_ids:
        last_map = {m.id: m for m in CommunityDmMessage.query.filter(
            CommunityDmMessage.id.in_(last_ids)).all()}
    mutual_ids, my_blocks, blocked_me = _dm_prefetch(user.id)

    unread_total = sum(c.unread_of(user.id) for c in convs)
    return _ok({
        'items': [_dm_conv_serialize(c, user.id, last_map, mutual_ids, my_blocks, blocked_me)
                  for c in convs],
        'unread_total': unread_total,
    })

@api_community_bp.route('/community/dm/unread-count', methods=['GET'])
@limiter.limit('120/minute')
def dm_unread_count():
    user, err = require_login()
    if err:
        return err

    rows = db.session.query(
        CommunityDmConversation.a_unread, CommunityDmConversation.b_unread,
        CommunityDmConversation.user_a_id, CommunityDmConversation.user_b_id,
        CommunityDmConversation.a_deleted_at, CommunityDmConversation.b_deleted_at,
    ).filter(or_(
        CommunityDmConversation.user_a_id == user.id,
        CommunityDmConversation.user_b_id == user.id,
    )).all()
    unread = 0
    for a_unread, b_unread, a_id, _b_id, a_del, b_del in rows:
        if a_id == user.id:
            if a_del is None:
                unread += a_unread or 0
        elif b_del is None:
            unread += b_unread or 0
    return _ok({'unread': unread})

@api_community_bp.route('/community/dm/conversations', methods=['POST'])
@limiter.limit('10/minute')
def create_dm_conversation():
    user, err = require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    peer_id = data.get('peer_id')
    try:
        peer_id = int(peer_id)
    except (TypeError, ValueError):
        return _err('缺少有效的 peer_id')
    if peer_id == user.id:
        return _err('不能给自己发私信', 400)

    peer = db.session.get(User, peer_id)
    if not peer or peer.role == 'bot':
        return _err('收信人不存在', 404)
    if _block_row(user.id, peer.id):
        return _err('你们之间存在拉黑关系，无法发起私信', 403)

    content = (data.get('content') or '').strip()
    if content and len(content) > 2000:
        return _err('私信内容 ≤ 2000 字')

    if content:
        guard = _dm_rate_guard(user.id, peer.id)
        if guard:
            return _err(guard, 429)

    conv = _get_or_create_conversation(user.id, peer.id)
    conv.restore_for(user.id)
    payload = None
    if content:
        msg, was_unread = _create_dm_message(conv, user, peer, content)
        payload = msg.to_dict()
        if not was_unread:
            create_notification(
                peer.id, '收到一条私信', content[:60],
                type='info', related_type='dm', related_id=conv.id, commit=False,
            )
    db.session.commit()
    return _ok({
        'conversation': _dm_conv_serialize(conv, user.id),
        'message': payload,
    }), 201

@api_community_bp.route('/community/dm/conversations/<int:conv_id>/messages', methods=['GET'])
@limiter.limit('120/minute')
def list_dm_messages(conv_id):
    user, err = require_login()
    if err:
        return err

    conv = db.session.get(CommunityDmConversation, conv_id)
    if not conv or user.id not in (conv.user_a_id, conv.user_b_id):
        return _err('会话不存在', 404)

    before_id = request.args.get('before_id', type=int)
    limit = min(50, max(1, request.args.get('limit', 30, type=int)))
    query = CommunityDmMessage.query.filter_by(conversation_id=conv_id)
    if before_id:
        query = query.filter(CommunityDmMessage.id < before_id)
    rows = query.order_by(desc(CommunityDmMessage.id)).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    rows.reverse()
    return _ok({
        'items': [m.to_dict() for m in rows],
        'next_cursor': rows[0].id if (has_more and rows) else None,
        'has_more': has_more,
        'peer': {
            'id': conv.peer_of(user.id).id,
            'username': conv.peer_of(user.id).username,
            'role': conv.peer_of(user.id).role,
        } if conv.peer_of(user.id) else None,
    })

@api_community_bp.route('/community/dm/conversations/<int:conv_id>/messages', methods=['POST'])
@limiter.limit('10/minute')
def send_dm_message(conv_id):
    user, err = require_login()
    if err:
        return err

    conv = db.session.get(CommunityDmConversation, conv_id)
    if not conv or user.id not in (conv.user_a_id, conv.user_b_id):
        return _err('会话不存在', 404)

    peer = conv.peer_of(user.id)
    if not peer:
        return _err('会话不存在', 404)
    if _block_row(user.id, peer.id):
        return _err('你们之间存在拉黑关系，无法发送私信', 403)

    data = request.get_json(silent=True) or {}
    content = (data.get('content') or '').strip()
    if not content or len(content) > 2000:
        return _err('私信内容必填且 ≤ 2000 字')

    guard = _dm_rate_guard(user.id, peer.id)
    if guard:
        return _err(guard, 429)

    msg, was_unread = _create_dm_message(conv, user, peer, content)
    if not was_unread:
        create_notification(
            peer.id, '收到一条私信', content[:60],
            type='info', related_type='dm', related_id=conv.id, commit=False,
        )
    db.session.commit()
    return _ok(msg.to_dict()), 201

@api_community_bp.route('/community/dm/conversations/<int:conv_id>/read', methods=['PUT'])
@limiter.limit('120/minute')
def mark_dm_read(conv_id):
    user, err = require_login()
    if err:
        return err

    conv = db.session.get(CommunityDmConversation, conv_id)
    if not conv or user.id not in (conv.user_a_id, conv.user_b_id):
        return _err('会话不存在', 404)

    now = utcnow()
    CommunityDmMessage.query.filter(
        CommunityDmMessage.conversation_id == conv_id,
        CommunityDmMessage.receiver_id == user.id,
        CommunityDmMessage.is_read == False,  # noqa: E712
    ).update({'is_read': True, 'read_at': now}, synchronize_session=False)
    if conv.user_a_id == user.id:
        conv.a_unread = 0
    else:
        conv.b_unread = 0
    db.session.commit()
    return _ok({'unread': 0})

@api_community_bp.route('/community/dm/conversations/<int:conv_id>', methods=['DELETE'])
@limiter.limit('60/minute')
def hide_dm_conversation(conv_id):
    user, err = require_login()
    if err:
        return err

    conv = db.session.get(CommunityDmConversation, conv_id)
    if not conv or user.id not in (conv.user_a_id, conv.user_b_id):
        return _err('会话不存在', 404)

    conv.hide_for(user.id)
    db.session.commit()
    return _ok({'hidden': True})

@api_community_bp.route('/community/dm/blocks', methods=['GET'])
@limiter.limit('120/minute')
def list_blocks():
    user, err = require_login()
    if err:
        return err

    rows = CommunityUserBlock.query.filter_by(blocker_id=user.id).order_by(
        desc(CommunityUserBlock.created_at)).all()
    return _ok([r.to_dict() for r in rows])

@api_community_bp.route('/community/dm/conversations/<int:conv_id>/context', methods=['GET'])
@limiter.limit('30/minute')
def dm_context_for_teacher(conv_id):
    """教师凭举报查看会话最近 50 条，并写入 access log。"""
    user, err = _require_teacher()
    if err:
        return err

    conv = db.session.get(CommunityDmConversation, conv_id)
    if not conv:
        return _err('会话不存在', 404)

    report_id = request.args.get('report_id', type=int)
    if not report_id:
        return _err('必须携带 report_id')
    rep = db.session.get(CommunityReport, report_id)
    target = _load_report_target('dm_message', rep.target_id) if rep and rep.target_type == 'dm_message' else None
    if not rep or not target or target.conversation_id != conv_id:
        return _err('举报记录与该会话不匹配', 403)

    messages = CommunityDmMessage.query.filter_by(conversation_id=conv_id).order_by(
        desc(CommunityDmMessage.id)).limit(50).all()
    messages.reverse()

    log = CommunityDmAccessLog(
        admin_id=user.id, conversation_id=conv_id, report_id=rep.id)
    db.session.add(log)
    db.session.commit()

    return _ok({
        'conversation_id': conv_id,
        'access_log_id': log.id,
        'participants': [
            {'id': conv.user_a.id, 'username': conv.user_a.username, 'role': conv.user_a.role},
            {'id': conv.user_b.id, 'username': conv.user_b.username, 'role': conv.user_b.role},
        ],
        'report': rep.to_dict(),
        'messages': [m.to_dict() for m in messages],
    })