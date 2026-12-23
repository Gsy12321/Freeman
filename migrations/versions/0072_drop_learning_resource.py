"""v8.18 学习资料收口：下线旧 learning_resource

背景：学习资料长期两套实现并存——旧 `LearningResource`（`learning_resource` 表 +
`/learning/resources` CRUD）已被 `StudyMaterial`（`study_material`）取代，旧表全库 0 行，
节点页「外部资源」区因此永远空。本次把旧表、旧模型、旧端点一并下线，学习资料只认
`study_material`。

本迁移做两件事：
1. 删 `study_plan_task.resource_id`（指向 `learning_resource` 的外键列）。任务类型
   `task_type='resource'` 保留，语义收敛为「看资料」清单项，任务↔资料的关联改走
   `study_material.plan_id/task_id`（v7.9 起已建立）。
2. 删 `learning_resource` 表。

顺序不可换：先摘外键列再删表，否则 PG 会因外键依赖拒绝 DROP TABLE。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；`sa.inspect` 判存在性。
PG 走 `drop_constraint` + `drop_column`；SQLite 不支持带外键列的 ALTER，走
`batch_alter_table` 整表重建（与 0047/0067 同法）。SQLite 重建时按反射还原表结构，
`study_plan_task` 原有的两条 CHECK（`task_type` / `status`）、主键、其余外键与
`ix_plan_task_plan` 索引均保留，只少掉 `resource_id` 那一条外键。

downgrade 重建 `learning_resource` 并补回 `resource_id` 列；旧表 0 行，无需回填。

Revision ID: 0072_drop_learning_resource
Revises: 0071_agent_gen_job
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = '0072_drop_learning_resource'
down_revision = '0071_agent_gen_job'
branch_labels = None
depends_on = None

_TASK_TABLE = 'study_plan_task'
_TASK_COLUMN = 'resource_id'
_RESOURCE_TABLE = 'learning_resource'


def _columns(insp, table):
    return {c['name'] for c in insp.get_columns(table)}


def _drop_resource_fk(bind, insp):
    """按方言摘掉 study_plan_task.resource_id 上的外键（列本身另删）。"""
    for fk in insp.get_foreign_keys(_TASK_TABLE):
        if fk.get('constrained_columns') != [_TASK_COLUMN]:
            continue
        if bind.dialect.name == 'postgresql' and fk.get('name'):
            op.drop_constraint(fk['name'], _TASK_TABLE, type_='foreignkey')
        return


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(_TASK_TABLE) and _TASK_COLUMN in _columns(insp, _TASK_TABLE):
        if bind.dialect.name == 'postgresql':
            _drop_resource_fk(bind, insp)
            op.drop_column(_TASK_TABLE, _TASK_COLUMN)
        else:
            # SQLite：整表重建，外键随列一起消失
            with op.batch_alter_table(_TASK_TABLE) as batch:
                batch.drop_column(_TASK_COLUMN)
        print('[0072] %s.%s 已删除' % (_TASK_TABLE, _TASK_COLUMN))
    else:
        print('[0072] %s.%s 不存在，跳过' % (_TASK_TABLE, _TASK_COLUMN))

    insp = sa.inspect(bind)
    if insp.has_table(_RESOURCE_TABLE):
        op.drop_table(_RESOURCE_TABLE)
        print('[0072] %s 表已删除' % _RESOURCE_TABLE)
    else:
        print('[0072] %s 表不存在，跳过' % _RESOURCE_TABLE)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table(_RESOURCE_TABLE):
        op.create_table(
            _RESOURCE_TABLE,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('title', sa.String(120), nullable=False),
            sa.Column('type', sa.String(20), nullable=False, server_default='text'),
            sa.Column('content', sa.Text()),
            sa.Column('url', sa.String(500)),
            sa.Column('knowledge_point_id', sa.Integer(),
                      sa.ForeignKey('knowledge_point.id')),
            sa.Column('chapter_id', sa.Integer(), sa.ForeignKey('chapter.id')),
            sa.Column('creator_id', sa.Integer(), sa.ForeignKey('user.id')),
            sa.Column('order_num', sa.Integer()),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
        print('[0072 downgrade] %s 表已重建' % _RESOURCE_TABLE)

    insp = sa.inspect(bind)
    if insp.has_table(_TASK_TABLE) and _TASK_COLUMN not in _columns(insp, _TASK_TABLE):
        if bind.dialect.name == 'postgresql':
            op.add_column(_TASK_TABLE, sa.Column(_TASK_COLUMN, sa.Integer()))
            op.create_foreign_key('fk_study_plan_task_resource_id', _TASK_TABLE,
                                  _RESOURCE_TABLE, [_TASK_COLUMN], ['id'])
        else:
            with op.batch_alter_table(_TASK_TABLE) as batch:
                batch.add_column(sa.Column(_TASK_COLUMN, sa.Integer()))
                batch.create_foreign_key('fk_study_plan_task_resource_id', _RESOURCE_TABLE,
                                         [_TASK_COLUMN], ['id'])
        print('[0072 downgrade] %s.%s 已恢复' % (_TASK_TABLE, _TASK_COLUMN))
