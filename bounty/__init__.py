# -*- coding: utf-8 -*-
"""征集悬赏域包（v4.x）的对外契约面。

v8.3 Phase C 注册表化：本包公开 `BLUEPRINTS`（唯一一张路由表 `bounty_bp`），
装配根不再 `from bounty.routes import bounty_bp` 直接碰域内文件。域内实现
（engine/models/rewards/wallet）仍是私有，外部取用走各自名字。
"""
from bounty.routes import bounty_bp

BLUEPRINTS = [bounty_bp]    # 悬赏广场/发布/采纳/退托管，挂 /api/bounties

__all__ = ['BLUEPRINTS']
