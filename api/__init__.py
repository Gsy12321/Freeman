# -*- coding: utf-8 -*-
"""api 域包（考试主干 + 主干外围）的对外契约面。

v8.3 Phase C 注册表化：本包原先只是个空命名空间（`api/__init__.py` 仅一行注释），
`app.py` 用 27 行硬编码逐个 `from api.xxx_routes import api_xxx_bp` 装配——装配根因此
deep import 了 `api/` 的内部文件，Phase D 想按进程裁剪路由时也无从下手。

现在本包显式公开 `BLUEPRINTS`：装配根只 `import api` 读这一张表，不再认识包内文件。
留守本包的仍是「考试主干」那批 v1 就存在的路由（auth/question/course/…）与两个
无宿主域可并的散文件（stats/config，见《模块化架构调整方案.md》批次 ① 实施纠偏），
批次 ⑥（core 主干整体迁出、`api/` 退役）时这张表随域改名，装配根零改动。

注意：本文件 import 期会拉起全部路由模块，而路由模块在装饰器里就要全局 `limiter`，
所以「先有 app 后有 api」的装配时序是硬前提（`app_factory` 的 build→runtime→blueprints
顺序即为此），不能把本包的 import 提前到 `init_security()` 之前。
"""
from api.ai_routes import api_ai_bp
from api.auth_routes import api_auth_bp
from api.chapter_routes import api_chapter_bp
from api.config_routes import api_config_bp
from api.course_routes import api_course_bp
from api.execution_routes import api_execution_bp
from api.exam_routes import api_exam_bp
from api.gradebook_routes import api_gradebook_bp
from api.log_routes import api_log_bp
from api.major_routes import api_major_bp
from api.notification_routes import api_notification_bp
from api.question_routes import api_question_bp
from api.result_routes import api_result_bp
from api.stats_routes import api_stats_bp
from api.student_routes import api_student_bp

# 注册顺序即 app.py 原硬编码顺序，逐个 url_prefix='/api'，URL 表与顺序无关但仍保持原样
BLUEPRINTS = [
    api_auth_bp,            # v1 认证（登录/注册/当前用户）
    api_question_bp,        # v1 题库
    api_course_bp,          # v1 课程
    api_gradebook_bp,       # v5.21 成绩册
    api_major_bp,           # v1 专业
    api_chapter_bp,         # v1 章节
    api_ai_bp,              # v1 AI 出题/批改
    api_exam_bp,            # v1 考试管理
    api_student_bp,         # v1 学生管理
    api_execution_bp,       # v1 学生答题
    api_result_bp,          # v1 成绩与记录
    api_notification_bp,    # v1 通知
    api_log_bp,             # v3.x 前端日志上报
    api_stats_bp,           # v6.1 首页公开统计（只读聚合，零鉴权）
    api_config_bp,          # v7.45 运营参数（sys_config 库值 > 代码默认）
]

__all__ = ['BLUEPRINTS']
