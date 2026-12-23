"""v8.6 用户 Agent 核心：新建 agent_profile + agent_artifact 两表

背景：全民 Agent 需求（不分教师/学生）。`agent_profile` 存用户配备的 Agent
（名字/人设/归属口径/长期画像），`agent_artifact` 是产出暂存区——Agent 生成的
建议/文档先落这里（status='draft'），用户再选「导出到电脑」或「存入资料空间」
（后者写 study_material 并回填 material_id，导入幂等靠它）。

不补种存量用户默认 Agent：「注册即配备」由 `agent/store.py::ensure_default_agent()`
在读取路径惰性实现——存量用户不用回填迁移就自动有，注册接口也不必认识 agent 域。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判表存在性。
memory_json 底层是 TEXT（database.types.JSONType.impl=Text），迁移按实现类型建列。

Revision ID: 0063_agent_core
Revises: 0062_material_primary
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = '0063_agent_core'
down_revision = '0062_material_primary'
branch_labels = None
depends_on = None


def _has(bind, table):
    return sa.inspect(bind).has_table(table)


def upgrade():
    bind = op.get_bind()
    if not _has(bind, 'agent_profile'):
        op.create_table(
            'agent_profile',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
            sa.Column('name', sa.String(30), nullable=False, server_default='学习助手'),
            sa.Column('persona', sa.Text(), nullable=False, server_default=''),
            sa.Column('scope', sa.String(16), nullable=False, server_default='learning'),
            sa.Column('memory_json', sa.Text(), nullable=True),
            sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('status', sa.String(12), nullable=False, server_default='active'),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('user_id', 'name', name='_agent_name_uc'),
            sa.CheckConstraint("scope IN ('learning', 'teaching', 'custom')",
                               name='_agent_scope_ck'),
            sa.CheckConstraint("status IN ('active', 'disabled')", name='_agent_status_ck'),
        )
        op.create_index('ix_agent_user_status', 'agent_profile', ['user_id', 'status'])
        print('[0063] agent_profile 已创建')
    else:
        print('[0063] agent_profile 已存在，跳过')

    if not _has(bind, 'agent_artifact'):
        op.create_table(
            'agent_artifact',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('agent_id', sa.Integer(), sa.ForeignKey('agent_profile.id'),
                      nullable=False),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
            sa.Column('kind', sa.String(20), nullable=False, server_default='advice'),
            sa.Column('title', sa.String(200), nullable=False),
            sa.Column('content', sa.Text(), nullable=False, server_default=''),
            sa.Column('origin', sa.String(12), nullable=False, server_default='oneshot'),
            sa.Column('conversation_id', sa.Integer(),
                      sa.ForeignKey('ai_chat_conversation.id'), nullable=True),
            sa.Column('material_id', sa.Integer(), sa.ForeignKey('study_material.id'),
                      nullable=True),
            sa.Column('status', sa.String(12), nullable=False, server_default='draft'),
            sa.Column('error', sa.String(200), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.CheckConstraint("status IN ('draft', 'imported', 'discarded')",
                               name='_artifact_status_ck'),
            sa.CheckConstraint("origin IN ('chat', 'oneshot', 'manual')",
                               name='_artifact_origin_ck'),
        )
        op.create_index('ix_artifact_user_status', 'agent_artifact',
                        ['user_id', 'status'])
        op.create_index('ix_artifact_agent', 'agent_artifact', ['agent_id'])
        print('[0063] agent_artifact 已创建')
    else:
        print('[0063] agent_artifact 已存在，跳过')


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table('agent_artifact'):
        op.drop_index('ix_artifact_agent', table_name='agent_artifact')
        op.drop_index('ix_artifact_user_status', table_name='agent_artifact')
        op.drop_table('agent_artifact')
        print('[0063 downgrade] agent_artifact 已删除')
    if insp.has_table('agent_profile'):
        op.drop_index('ix_agent_user_status', table_name='agent_profile')
        op.drop_table('agent_profile')
        print('[0063 downgrade] agent_profile 已删除')
