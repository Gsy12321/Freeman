"""v8.17 P1-4：新建 agent_gen_job（生成异步化的作业表）

背景：`agent_generate` 同步跑完模型再返回，最长 180 秒（`config.AI_DOC_TIMEOUT`），
必然撞上前端/网关的超时——前端报失败、服务端照常落稿，用户看到「凭空多出来的草稿」。
本迁移只建一张小表，把这条路径改成「受理即返回 + 队列回填」：

- 状态机 pending→running→done/failed/cancelled（CHECK 白名单与 models 常量对齐）；
- `artifact_id` 指向受理时先落的「生成中」占位产物，SET NULL 兜住产物行被删的运维动作；
- `attempts` 复用 material_queue 的回炉口径（AI 异常重试，超限置 failed 终态）；
- `agent_id`/`user_id` 双 CASCADE：删号或删 Agent 不留孤儿作业。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判表存在性。

Revision ID: 0071_agent_gen_job
Revises: 0070_agent_memory_switch
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = '0071_agent_gen_job'
down_revision = '0070_agent_memory_switch'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table('agent_gen_job'):
        print('[0071] agent_gen_job 已存在，跳过')
        return
    op.create_table(
        'agent_gen_job',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(),
                  sa.ForeignKey('user.id', ondelete='CASCADE'), nullable=False),
        sa.Column('agent_id', sa.Integer(),
                  sa.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('artifact_id', sa.Integer(),
                  sa.ForeignKey('agent_artifact.id', ondelete='SET NULL')),
        sa.Column('kind', sa.String(20), nullable=False, server_default='advice'),
        sa.Column('topic', sa.String(500), nullable=False, server_default=''),
        sa.Column('subject', sa.String(50)),
        sa.Column('difficulty', sa.String(20)),
        sa.Column('conversation_id', sa.Integer(),
                  sa.ForeignKey('ai_chat_conversation.id', ondelete='SET NULL')),
        sa.Column('status', sa.String(12), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error', sa.String(200)),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'running', 'done', 'failed', "
                           "'cancelled')", name='_agent_gen_job_status_ck'),
    )
    op.create_index('ix_agent_gen_job_user_status', 'agent_gen_job',
                    ['user_id', 'status'])
    op.create_index('ix_agent_gen_job_status', 'agent_gen_job', ['status'])
    print('[0071] agent_gen_job 已创建')


def downgrade():
    insp = sa.inspect(op.get_bind())
    if not insp.has_table('agent_gen_job'):
        return
    names = {ix.get('name') for ix in insp.get_indexes('agent_gen_job')}
    for name in ('ix_agent_gen_job_user_status', 'ix_agent_gen_job_status'):
        if name in names:
            op.drop_index(name, table_name='agent_gen_job')
    op.drop_table('agent_gen_job')
    print('[0071 downgrade] agent_gen_job 已删除')
