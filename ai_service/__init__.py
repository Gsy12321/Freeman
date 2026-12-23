# -*- coding: utf-8 -*-
"""AI 服务域 公开面（v8.5 批次② 由「裸命名空间包」升为有契约的域包）。

子模块 client（多供应商 HTTP 客户端与异常）、gate（配额与用量台账）、services
（各业务场景的提示词/解析/降级）、material_queue（资料批量生成队列）。

本版之前本目录**没有 `__init__.py`**，靠命名空间包直接 `from ai_service.services
import X` 使用——域内四个文件怎么切、怎么改名，域外 16 个生产文件 42 处引用全部
跟着抖（还有 `plans.py` 一处 `from ai_service import material_queue as mq` 拿整个
子模块再点内部名字，等于从正面绕过公开面，本版一并改成逐个名字）。这是「单一
把控」最弱的一环，同时也是层倒置震中：`services.py` 反向认识 api/oj 共 6 处，
见《模块化架构调整方案.md》2.3 批次②。

口径与大域一致：跨域只允许 `from ai_service import <公开面>`，名单见下方
`__all__`（门禁门 5 禁域外 deep import、门 8 校验名单里每个名字在域内确有出处、
门 18 禁从公开面取子模块对象）。

**公开面是惰性转发，不是值的副本**：`__getattr__` 在每次取名字时现去子模块
`__dict__` 里读。这一点是本轮回归逼出来的——最初这里写成 `from ai_service.services
import ai_generate_material` 的静态快照，于是 tests 里 `monkeypatch.setattr(svc,
'ai_generate_material', fake)`（打子模块）与生产侧 `from ai_service import
ai_generate_material`（读包属性）分家，打桩当场落空，`test_material_v7_18.py` 那条
「降级结果不发通知」的用例绕过替身直接打了火山方舟线上接口。写成转发后，
patch 名字的真实出处和 patch 公开面等价，tests 侧既有的 30+ 处 deep import 打桩
口径一个都不必改。子模块仍按顶层 import 拉齐：既给 `ai_service.services` 这类
属性访问留口子，也让 PyInstaller 在字节码里看得见静态边（R5 口径，不用
`importlib.import_module(变量)`）。
"""
from ai_service import client  # noqa: F401  静态边：子模块对象 + 打包器可拖
from ai_service import gate  # noqa: F401
from ai_service import services  # noqa: F401
from ai_service import material_queue  # noqa: F401

# ---- 公开面：逐项对应实测跨域消费点（多一个少一个都红）----
__all__ = [
    # 配额与台账（gate，api/learning/_shared、api/learning/plans 等）
    'check_ai_quota', 'charge_ai_quota', 'log_ai_usage', 'get_quota_info',
    # 客户端异常（client，api/ai_routes 分流超时/网络错误文案）
    'AITimeoutError', 'AINetworkError',
    # 队列生命周期与入队（material_queue，api/learning/materials·plans、
    # app_factory/tasks 的 worker tick）
    'DEFAULT_KIND', 'PENDING', 'RUNNING', 'batch_info', 'enqueue', 'kind_name',
    'plan_documents', 'process_once', 'purge_refs', 'retry_failed',
    'start_queue', 'stop_queue', 'wake',
    # 生成与判分（services，api/ai_routes·exam_routes·execution_routes、
    # api/learning 各子域、homework/services 复习建议与 AI 批改）
    'MATERIAL_KIND_NAMES', 'MATERIAL_TEMPLATES', 'ai_analyze_wrong_answer',
    'ai_chat_reply', 'ai_client', 'ai_decide_material_kind', 'ai_draft_framework',
    'ai_draft_template_items', 'ai_explain_topic', 'ai_generate_analysis',
    'ai_generate_insight_draft', 'ai_generate_material', 'ai_generate_path_skeleton',
    'ai_generate_questions', 'ai_grade_exam', 'ai_polish_note', 'ai_refine_item',
    'ai_review_framework', 'ai_revise_items', 'ai_suggest_daily_tasks',
    'ai_suggest_plan_tasks', 'build_chat_system', 'chat_stream_iter',
    'clean_json_text', 'material_kind_name',
]


def __getattr__(name):
    """PEP 562 惰性转发：取公开面名字时现读子模块，不在包命名空间里留副本。

    只做查表，不做业务；名字必须先在 `__all__` 里声明过，否则与 deep import
    一样红——公开面不能退化成「随便从子模块抓东西」的后门。
    """
    if name not in __all__:
        raise AttributeError('ai_service 公开面里没有 %r，名单见 __all__' % name)
    for sub in (services, material_queue, gate, client):
        if name in sub.__dict__:
            return sub.__dict__[name]
    raise AttributeError('ai_service.__all__ 声明了 %r 但域内无出处' % name)
