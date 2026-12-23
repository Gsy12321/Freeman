"""database/models/sysconfig.py — 运营参数（库值 > 代码默认）

由 v8.2 架构线 Phase B 从原单文件 database/models.py（2,467 行）机械拆出：
整段搬移不改逻辑，`from database.models import X` 的口径由包 __init__ 聚合保留。
本段成员：SysConfig
"""

# -*- 原单文件顶部 import，按本段实际引用裁剪 -*-
from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

# ═══════════════ sysconfig ═══════════════



class SysConfig(db.Model):
    """v7.45 运营参数覆盖表：代码常量降级为默认值，库里这行才是生效值。

    key：参数名（模块.参数，如 homework.peer_review_slots），主键——一个参数只允许一行；
    value：文本承载 + value_type 标注，读侧统一走 utils/sys_config.cfg() 转换；
           转换失败（手抖写了个非数字）回退代码默认而不抛，避免一行坏值打断发积分；
    scope/owner_id：预留位。本轮只落 global；将来做「按用户/按赛季」覆盖时另设
           组合唯一约束，不拿主键硬塞（主键即 key 会让同名参数无法多档共存）；
    updated_by / description：谁在管理页上改的、这行是干什么的——出了事能追。

    登记口径：能被页面调的参数必须在 utils/sys_config.CONFIG_DEFAULTS 登记且真的接了
    cfg()，否则就是「显示一个没生效的数」的静默失效（有护栏用例钉住）。"""
    __tablename__ = 'sys_config'

    key = db.Column(db.String(96), primary_key=True)
    value = db.Column(db.Text, nullable=False)
    value_type = db.Column(db.String(10), nullable=False, default='str',
                           server_default='str')      # str/int/float/bool/json
    scope = db.Column(db.String(16), nullable=False, default='global',
                      server_default='global')        # global/user/season
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    description = db.Column(db.String(200))
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'))

    __table_args__ = (
        db.CheckConstraint("value_type IN ('str', 'int', 'float', 'bool', 'json')",
                           name='_sysconfig_type_ck'),
        db.CheckConstraint("scope IN ('global', 'user', 'season')",
                           name='_sysconfig_scope_ck'),
    )
