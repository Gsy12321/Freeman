"""自我学习模块 拆分产物（v8.0 Phase A）：子域 social。

整段搬移自 api/learning_routes.py L8898-L9005（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# ── 关注体系与公开主页 ──────────────────────────

def _user_public_dict(target, viewer):
    following = UserFollow.query.filter_by(follower_id=viewer.id,
                                           followee_id=target.id).first() is not None
    mutual = following and UserFollow.query.filter_by(follower_id=target.id,
                                                      followee_id=viewer.id).first() is not None
    return {'user_id': target.id, 'username': target.username,
            'role': target.role, 'is_following': following, 'is_mutual': mutual,
            'following_count': UserFollow.query.filter_by(follower_id=target.id).count(),
            'fans_count': UserFollow.query.filter_by(followee_id=target.id).count()}

@api_learning_bp.route('/learning/users/search', methods=['GET'])
def api_user_search():
    """按用户名搜索用户（排除机器人），附关注状态"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    if not q:
        return jsonify({'items': []})
    from database.models import RoleEnum
    users = User.query.filter(User.role != RoleEnum.BOT,
                              User.username.like(f'%{q}%')).limit(20).all()
    items = []
    for tu in users:
        if tu.id == user.id:
            continue
        d = {'user_id': tu.id, 'username': tu.username, 'role': tu.role,
             'public_count': StudyMaterial.query.filter_by(
                 user_id=tu.id, is_public=True, status='active').count()}
        d['is_following'] = UserFollow.query.filter_by(
            follower_id=user.id, followee_id=tu.id).first() is not None
        items.append(d)
    return jsonify({'items': items})

@api_learning_bp.route('/learning/users/<int:uid>/follow', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_follow_toggle(uid):
    """关注/取关：同一接口 toggle，互相关注即好友"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if uid == user.id:
        return jsonify({'message': '不能关注自己'}), 400
    target = db.session.get(User, uid)
    if not target or target.role == 'bot':
        return jsonify({'message': '用户不存在'}), 404
    exist = UserFollow.query.filter_by(follower_id=user.id, followee_id=uid).first()
    if exist:
        db.session.delete(exist)
        db.session.commit()
        return jsonify({'message': '已取消关注', 'following': False})
    db.session.add(UserFollow(follower_id=user.id, followee_id=uid))
    db.session.commit()
    # 互动通知：被关注→通知本人（取关不发；经 ORM 事件实时推送）
    create_notification(target.id, '有人关注了你',
                        f'{user.username} 关注了你，可去对方主页看看。',
                        type='info', related_type='user', related_id=user.id)
    return jsonify({'message': '已关注', 'following': True})

@api_learning_bp.route('/learning/users/<int:uid>/profile', methods=['GET'])
def api_user_public_profile(uid):
    """用户公开主页：关注信息 + 公开资料列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    target = db.session.get(User, uid)
    if not target or target.role == 'bot':
        return jsonify({'message': '用户不存在'}), 404
    data = _user_public_dict(target, user)
    if target.id != user.id:
        mats = StudyMaterial.query.filter_by(user_id=uid, is_public=True, status='active') \
            .order_by(StudyMaterial.updated_at.desc()).limit(50).all()
    else:
        mats = StudyMaterial.query.filter_by(user_id=uid) \
            .order_by(StudyMaterial.updated_at.desc()).limit(50).all()
    data['materials'] = [_material_to_dict(m, current_user_id=user.id) for m in mats]
    return jsonify(data)

@api_learning_bp.route('/learning/users/<int:uid>/follows', methods=['GET'])
def api_user_follows(uid):
    """v7.7 关注/粉丝列表：type=following|fans|mutual；限本人查看，他人只能看公开资料"""
    viewer = verify_token()
    if not viewer:
        return jsonify({'message': '未登录'}), 401
    if viewer.id != uid:
        return jsonify({'message': '仅可查看自己的关注关系'}), 403
    ftype = request.args.get('type', 'following')
    if ftype == 'fans':
        # 粉丝列表：谁关注了我
        ids = [r.follower_id for r in UserFollow.query.filter_by(followee_id=uid).all()]
    elif ftype == 'mutual':
        # 互相关注：我关注的人里同时也关注了我的
        my_follows = {r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()}
        ids = [r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()
               if r.followee_id in my_follows]
    else:
        # 我关注的人（默认）
        ids = [r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()]
    users = db.session.query(User).filter(User.id.in_(ids)).all() if ids else []
    return jsonify({'items': [
        {'id': u.id, 'username': u.username, 'role': u.role} for u in users
    ]})