"""v8.16 P1-3：agent_profile 增加 memory_enabled（画像自动抽取开关）

背景：此前每轮成功对话都会跑 `extract_from_chat`，用户没有任何关闭入口——「不想
被记」只能靠不聊，或者事后一条条删。本迁移只加一列，默认开（存量 Agent 行为不变）：

- `memory_enabled` Boolean NOT NULL server_default=1
- 方言可移植：SQLite 用 batch_alter_table、PG 直接 ADD COLUMN；先 sa.inspect
  判列是否已存在，重复执行安全（同一套写法见 0068）

⚠️ 零 PRAGMA/sqlite_master。

Revision ID: 0070_agent_memory_switch
Revises: 0069_agent_suggest_feedback
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = '0070_agent_memory_switch'
down_revision = '0069_agent_suggest_feedback'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table('agent_profile'):
        print('[0070] agent_profile 不存在，跳过')
        return
    cols = {c.get('name') for c in insp.get_columns('agent_profile')}
    if 'memory_enabled' in cols:
        print('[0070] agent_profile.memory_enabled 已存在，跳过')
        return
    with op.batch_alter_table('agent_profile') as batch:
        batch.add_column(sa.Column('memory_enabled', sa.Boolean(), nullable=False,
                                   server_default=sa.true()))
    print('[0070] agent_profile.memory_enabled 已添加')


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table('agent_profile'):
        return
    cols = {c.get('name') for c in insp.get_columns('agent_profile')}
    if 'memory_enabled' not in cols:
        return
    with op.batch_alter_table('agent_profile') as batch:
        batch.drop_column('memory_enabled')
    print('[0070 downgrade] agent_profile.memory_enabled 已删除')
