# -*- coding: utf-8 -*-
"""v8.18 学习资料收口回归：旧 LearningResource 全链路下线，StudyMaterial 能力不回退。

背景：学习资料两套实现并存（旧 LearningResource / 新 StudyMaterial），旧表全库 0 行，
节点页「外部资源」区因此永远空。本用例钉住「旧的不许长回来、新的仍在用」：
  1. 模型与计划任务外键列已删；
  2. 后端不再暴露 /learning/resources，前端不再调用；
  3. 节点页资料区仍走 GET /learning/materials?knowledge_point_id=。
"""
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def test_legacy_model_and_fk_column_gone(app):
    import database.models as models
    from database.models import StudyPlanTask

    # 旧模型不得再出现在包公开面（否则 `from database.models import LearningResource` 复活）
    assert not hasattr(models, 'LearningResource'), '旧 LearningResource 模型又长回来了'
    assert 'LearningResource' not in models.__all__
    # 指向 learning_resource 的外键列随模型一起下线
    assert 'resource_id' not in StudyPlanTask.__table__.columns, \
        'StudyPlanTask.resource_id 已随迁移 0072 删除，不得再加回 ORM'
    # task_type='resource' 保留为「看资料」清单项，关联改走 study_material.plan_id/task_id
    assert 'task_type' in StudyPlanTask.__table__.columns
    # 新资料源仍在
    assert hasattr(models, 'StudyMaterial')


def test_no_legacy_route_exposed():
    """只看路由装饰器：注释/文档里出现旧路径是允许的（记录下线原因），注册才是问题。"""
    hits = []
    for f in glob.glob(os.path.join(ROOT, 'api', 'learning', '*.py')):
        if ".route('/learning/resources" in _read(os.path.relpath(f, ROOT).replace('\\', '/')):
            hits.append(os.path.basename(f))
    assert hits == [], '旧学习资源端点仍被注册：%s' % hits


def test_frontend_no_legacy_call_and_keeps_material_panel():
    src = _read('frontend/src/views/NodeLearnView.vue')
    assert '/api/learning/resources' not in src, '节点页仍在调已下线的旧资源接口'
    assert '外部资源' not in src, '旧「外部资源」空列表又回来了'
    # StudyMaterial 列表能力不回退：仍按知识点拉本人资料，并保留空态去资料库的入口
    assert "'/api/learning/materials'" in src
    assert 'knowledge_point_id' in src
    assert '/learning/materials' in src
