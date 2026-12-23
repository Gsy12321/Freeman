"""database/models/social.py — 关注关系

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：UserFollow
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ social ═══════════════



class UserFollow(db.Model):
    """关注关系：A 关注 B 一行记录，双向互关即好友"""
    __tablename__ = 'user_follow'
    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    followee_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('follower_id', 'followee_id', name='_user_follow_uc'),
        db.CheckConstraint('follower_id != followee_id', name='_follow_not_self_ck'),
        db.Index('ix_follow_followee', 'followee_id'),
    )

    follower = db.relationship('User', foreign_keys=[follower_id], backref=db.backref('followings', cascade='all, delete-orphan'))
    followee = db.relationship('User', foreign_keys=[followee_id], backref=db.backref('followers', cascade='all, delete-orphan'))
