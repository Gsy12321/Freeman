"""作业中心 拆分产物（v8.0 Phase A）：子域 _misc。

整段搬移自 homework/routes.py L54-L54（0 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


_TYPE_LABELS = {HomeworkTypeEnum.QUESTION_SET: '题集式', HomeworkTypeEnum.OPEN: '开放式'}