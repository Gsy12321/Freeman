"""v8.9：agent_share（模板/只读链接分享）+ 三处 ON DELETE CASCADE + 画像 source 增 auto

三件事合在一个迁移里，因为它们都在回答同一个问题「Agent 与用户的关系能有多紧」：

1. **agent_share 表**：模板分享与产物只读链接共用一张（取舍见 `agent/models.py`）。
   `target_id` 不设外键——分享出去的帖子不该因为 Agent 被停用就打不开。
2. **ON DELETE CASCADE**：`agent_profile.user_id` / `agent_artifact.agent_id,user_id` /
   `agent_memory_item.agent_id` / `agent_share.owner_id` 全部改成库级级联。ORM 的
   `cascade='all, delete-orphan'` 只管 `session.delete(user)` 这一条路径；删号若走
   原生 SQL 或 DBA 手工清理，缺库级约束就会留下孤儿 Agent/产物/画像。
3. **`_agent_memory_source_ck` 增 `auto`**：新 Agent 建出来时会把用户既有的学习计划
   与掌握度同步进画像（`memory.sync_from_records`），来源既非手填也非对话。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；`sa.inspect` 判表/约束存在性；
SQLite 改约束只能整表重建，故走 `batch_alter_table`（配合命名约定，因为建表时的
FK 是未命名的），PG 走 drop + create。**勿把两种方言合并成一条 `op.execute`**。

Revision ID: 0065_agent_share
Revises: 0064_agent_memory
Create Date: 2026-12-18
"""
import sqlalchemy as sa
from alembic import op

revision = '0065_agent_share'
down_revision = '0064_agent_memory'
branch_labels = None
depends_on = None

# (表, 列, 被引用表, 被引用列, 约束名)
# agent_share 也在这里：本迁移的 create_table 常被 `init_database` 先跑的
# `db.create_all()` 抢在前面（全新库会直接按模型建表），所以级联不能只写在
# create_table 的 ForeignKey 上——必须走同一段「按名重建约束」的路径才两种
# 安装方式（全新库 / 存量升级）结果一致。
_CASCADES = (
    ('agent_profile', 'user_id', 'user', 'id', 'fk_agent_profile_user'),
    ('agent_artifact', 'agent_id', 'agent_profile', 'id', 'fk_agent_artifact_agent'),
    ('agent_artifact', 'user_id', 'user', 'id', 'fk_agent_artifact_user'),
    ('agent_memory_item', 'agent_id', 'agent_profile', 'id', 'fk_agent_memory_agent'),
    ('agent_share', 'owner_id', 'user', 'id', 'fk_agent_share_owner'),
)
# SQLite 建表时 FK 未命名，batch 重建需要一套约定名才能按名删除
_SQLITE_NC = {'fk': 'fk_%(table_name)s_%(column_0_name)s'}


def _fk_name(insp, table, column):
    for fk in insp.get_foreign_keys(table):
        if fk.get('constrained_columns') == [column]:
            return fk.get('name')
    return None


def _set_cascade(table, column, ref_table, ref_col, name, ondelete):
    """把一列的 FK 改成带/不带 ON DELETE 的版本（双方言）。"""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(table):
        return False
    old = _fk_name(insp, table, column)
    if bind.dialect.name == 'postgresql':
        if old:
            op.drop_constraint(old, table, type_='foreignkey')
        op.create_foreign_key(name, table, ref_table, [column], [ref_col],
                              ondelete=ondelete)
        return True
    # SQLite：未命名 FK 用约定名参与 batch 重建
    drop_name = old or ('fk_%s_%s' % (table, column))
    with op.batch_alter_table(table, naming_convention=_SQLITE_NC) as batch:
        if old or drop_name:
            try:
                batch.drop_constraint(drop_name, type_='foreignkey')
            except Exception:                 # 已经是目标形态（重复执行）时忽略
                pass
        batch.create_foreign_key(name, ref_table, [column], [ref_col],
                                 ondelete=ondelete)
    return True


def _set_source_check(allowed_sql):
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table('agent_memory_item'):
        return
    names = {c.get('name') for c in insp.get_check_constraints('agent_memory_item')}
    if bind.dialect.name == 'postgresql':
        if '_agent_memory_source_ck' in names:
            op.drop_constraint('_agent_memory_source_ck', 'agent_memory_item',
                               type_='check')
        op.create_check_constraint('_agent_memory_source_ck', 'agent_memory_item',
                                   allowed_sql)
        return
    with op.batch_alter_table('agent_memory_item') as batch:
        if '_agent_memory_source_ck' in names:
            batch.drop_constraint('_agent_memory_source_ck', type_='check')
        batch.create_check_constraint('_agent_memory_source_ck', allowed_sql)


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table('agent_share'):
        op.create_table(
            'agent_share',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('owner_id', sa.Integer(),
                      sa.ForeignKey('user.id', ondelete='CASCADE'), nullable=False),
            sa.Column('kind', sa.String(12), nullable=False),
            sa.Column('target_id', sa.Integer(), nullable=False),
            sa.Column('post_id', sa.Integer(), sa.ForeignKey('community_post.id')),
            sa.Column('token', sa.String(64), unique=True),
            sa.Column('payload', sa.Text()),
            sa.Column('fork_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('expires_at', sa.DateTime()),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.CheckConstraint("kind IN ('profile', 'artifact')",
                               name='_agent_share_kind_ck'),
        )
        op.create_index('ix_agent_share_kind_post', 'agent_share', ['kind', 'post_id'])
        op.create_index('ix_agent_share_owner', 'agent_share', ['owner_id'])
        print('[0065] agent_share 已创建')
    else:
        print('[0065] agent_share 已存在，跳过')

    for item in _CASCADES:
        if _set_cascade(*item, ondelete='CASCADE'):
            print('[0065] %s.%s 已改为 ON DELETE CASCADE' % (item[0], item[1]))

    _set_source_check("source IN ('manual', 'chat', 'auto')")
    print('[0065] _agent_memory_source_ck 已允许 auto')


def downgrade():
    insp = sa.inspect(op.get_bind())
    _set_source_check("source IN ('manual', 'chat')")
    print('[0065 downgrade] _agent_memory_source_ck 已回收 auto')

    for table, column, ref_table, ref_col, name in _CASCADES:
        if _set_cascade(table, column, ref_table, ref_col, name, ondelete=None):
            print('[0065 downgrade] %s.%s 已去掉 ON DELETE' % (table, column))

    if insp.has_table('agent_share'):
        names = {ix.get('name') for ix in sa.inspect(op.get_bind()).get_indexes('agent_share')}
        for ix in ('ix_agent_share_kind_post', 'ix_agent_share_owner'):
            if ix in names:
                op.drop_index(ix, table_name='agent_share')
        op.drop_table('agent_share')
        print('[0065 downgrade] agent_share 已删除')
