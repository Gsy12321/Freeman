"""v8.6 升级批①：新建 agent_memory_item（长期画像按条沉淀）+ 产物会话索引

背景：`agent_profile.memory_json` 是一整块 JSON，无法去重、无法逐条删、无法回溯
来源——所谓「随对话沉淀」一直没有落点。本迁移新建按条存画像的表：

- kind 四档 goal/preference/weakness/fact（CHECK 白名单）
- content 上限与列类型对齐（String(300)）
- `unique(agent_id, kind, content)` 让重复抽取自然幂等
- `source` manual/chat + `source_conversation_id`（会话删除时置空，不级联删记忆）

旧 `memory_json` 不在此迁移里搬数据：写入路径上惰性导入（`agent/memory.py::
import_legacy`），存量用户不用回填也能平滑过渡（与 0063「注册即配备惰性实现」
同一取舍）。`memory_json` 列保留不删——SQLite 删列要整表重建，收益不抵风险。

另给 `agent_artifact.conversation_id` 补索引：新增的「删会话」端点要按会话反查
产物并解绑，没索引就是全表扫。**外键 ON DELETE SET NULL 不在此改**：SQLite 改约束
需要 batch 整表重建、PG 需要先 drop 再 add，跨方言风险高；改为删除端点里显式解绑
（`store.delete_conversation`），行为等价且两种方言都安全，由门 22 钉住。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判表/索引存在性。

Revision ID: 0064_agent_memory
Revises: 0063_agent_core
Create Date: 2026-12-18
"""
import sqlalchemy as sa
from alembic import op

revision = '0064_agent_memory'
down_revision = '0063_agent_core'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table('agent_memory_item'):
        op.create_table(
            'agent_memory_item',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('agent_id', sa.Integer(), sa.ForeignKey('agent_profile.id'),
                      nullable=False),
            sa.Column('kind', sa.String(12), nullable=False),
            sa.Column('content', sa.String(300), nullable=False),
            sa.Column('source', sa.String(8), nullable=False, server_default='manual'),
            sa.Column('source_conversation_id', sa.Integer(),
                      sa.ForeignKey('ai_chat_conversation.id'), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('agent_id', 'kind', 'content', name='_agent_memory_uc'),
            sa.CheckConstraint("kind IN ('goal', 'preference', 'weakness', 'fact')",
                               name='_agent_memory_kind_ck'),
            sa.CheckConstraint("source IN ('manual', 'chat')",
                               name='_agent_memory_source_ck'),
        )
        op.create_index('ix_agent_memory_agent_kind', 'agent_memory_item',
                        ['agent_id', 'kind'])
        print('[0064] agent_memory_item 已创建')
    else:
        print('[0064] agent_memory_item 已存在，跳过')

    if insp.has_table('agent_artifact'):
        names = {ix.get('name') for ix in sa.inspect(bind).get_indexes('agent_artifact')}
        if 'ix_artifact_conversation' not in names:
            op.create_index('ix_artifact_conversation', 'agent_artifact',
                            ['conversation_id'])
            print('[0064] agent_artifact.conversation_id 索引已建')
        else:
            print('[0064] ix_artifact_conversation 已存在，跳过')


def downgrade():
    insp = sa.inspect(op.get_bind())
    if insp.has_table('agent_artifact'):
        names = {ix.get('name') for ix in insp.get_indexes('agent_artifact')}
        if 'ix_artifact_conversation' in names:
            op.drop_index('ix_artifact_conversation', table_name='agent_artifact')
            print('[0064 downgrade] ix_artifact_conversation 已删除')
    if insp.has_table('agent_memory_item'):
        names = {ix.get('name') for ix in insp.get_indexes('agent_memory_item')}
        if 'ix_agent_memory_agent_kind' in names:
            op.drop_index('ix_agent_memory_agent_kind', table_name='agent_memory_item')
        op.drop_table('agent_memory_item')
        print('[0064 downgrade] agent_memory_item 已删除')
