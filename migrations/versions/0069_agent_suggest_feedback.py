"""v8.14 P1-1：新建 agent_suggest_feedback（建议反馈闭环）

背景：建议条目从裸字符串升级为对象（text/why/action/estimate_min/kp_id）之后，
「哪条有用 / 已采纳」需要一个落点——负反馈在下次生成时作排除项，采纳记录让
「建议 → 行动」可审计。本迁移只建一张小表：

- `unique(agent_id, signature)`：同一条建议重复点只覆盖 verdict，不刷行
- `verdict` 三档 useful/useless/adopted（CHECK 白名单，与 models 常量对齐）
- `title` 冗余一份：负反馈当排除项时要能读出「用户不想看的是哪条」（建议本身不落表）
- `agent_id`/`user_id` 双 CASCADE：删号或删 Agent 不留下孤儿反馈

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判表/索引存在性。

Revision ID: 0069_agent_suggest_feedback
Revises: 0068_memory_conversation_null
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = '0069_agent_suggest_feedback'
down_revision = '0068_memory_conversation_null'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table('agent_suggest_feedback'):
        print('[0069] agent_suggest_feedback 已存在，跳过')
        return
    op.create_table(
        'agent_suggest_feedback',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('agent_id', sa.Integer(),
                  sa.ForeignKey('agent_profile.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('user_id', sa.Integer(),
                  sa.ForeignKey('user.id', ondelete='CASCADE'), nullable=False),
        sa.Column('signature', sa.String(40), nullable=False),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('verdict', sa.String(12), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('agent_id', 'signature', name='_agent_suggest_fb_uc'),
        sa.CheckConstraint("verdict IN ('useful', 'useless', 'adopted')",
                           name='_agent_suggest_verdict_ck'),
    )
    op.create_index('ix_agent_suggest_fb_agent_verdict', 'agent_suggest_feedback',
                    ['agent_id', 'verdict'])
    print('[0069] agent_suggest_feedback 已创建')


def downgrade():
    insp = sa.inspect(op.get_bind())
    if insp.has_table('agent_suggest_feedback'):
        names = {ix.get('name') for ix in insp.get_indexes('agent_suggest_feedback')}
        if 'ix_agent_suggest_fb_agent_verdict' in names:
            op.drop_index('ix_agent_suggest_fb_agent_verdict',
                          table_name='agent_suggest_feedback')
        op.drop_table('agent_suggest_feedback')
        print('[0069 downgrade] agent_suggest_feedback 已删除')
