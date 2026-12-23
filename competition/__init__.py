# -*- coding: utf-8 -*-
"""competition 域包（v4.0 起答题竞赛，现含五大子域）的对外契约面。

v8.3 Phase C 注册表化：本包的 `__init__.py` 原先是**空文件**，装配根因此逐个
deep import 子文件（`from competition.routes import competition_bp` …）——域包
徒有其名。现在本包显式公开 `BLUEPRINTS`（五张路由表），装配根只读这一张。

子域划分（蓝图名 → 文件，均挂 `url_prefix='/api'`）：
- `routes.py`            competition_bp        赛事 CRUD / 报名 / 结算查询
- `play_routes.py`       competition_play_bp   开赛与实时答题
- `pk_routes.py`         pk_bp                 快速 1v1 对战
- `gamification_routes.py` gamification_bp     积分/等级/勋章（等级阀值与社区同源）
- `team_routes.py`       team_bp               战队与团队赛

非路由的域内实现（models/scoring/leaderboard/season/realtime/gamification/
reminder/socket_events）仍是域内私有：`register_socket_events` 由装配层显式取用
（它是 socket 事件注册器，不是 HTTP 路由，故不入 BLUEPRINTS）。
"""
from competition.gamification_routes import gamification_bp
from competition.play_routes import competition_play_bp
from competition.pk_routes import pk_bp
from competition.routes import competition_bp
from competition.team_routes import team_bp

BLUEPRINTS = [
    competition_bp,           # 赛事主路由
    competition_play_bp,      # 开赛与实时答题
    pk_bp,                    # 快速 1v1 对战
    gamification_bp,          # 积分/等级/勋章
    team_bp,                  # 战队与团队赛
]

__all__ = ['BLUEPRINTS']
