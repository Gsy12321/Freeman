"""v8.10：默认 Agent 唯一性（部分唯一索引）+ 产物会话指针 ON DELETE SET NULL

两件事都在收 v8.9 留下的尾：

1. **`uq_agent_default_active`**：`agent_profile` 上「同一用户最多一个默认」此前
   只有应用层保证（`store.set_default_profile` 先摘后置）。并发下两个请求可能
   各建一个默认，读取路径按 `is_default desc, id asc` 取到第一个，而用户眼前的
   「默认」是另一个——这类分家没有报错，只能靠索引兜住。用**部分唯一索引**
   （`WHERE is_default AND status='active'`）而不是全列唯一：停用行保留历史
   `is_default` 值不影响约束。

2. **`agent_artifact.conversation_id` → ON DELETE SET NULL**：ORM 的
   `store.delete_conversation` 已经显式解绑（一条 UPDATE 再删会话），但删号或
   DBA 走原生 SQL 删 `ai_chat_conversation` 时会撞外键。库级 SET NULL 让两条
   路径行为一致。

⚠️ **为什么不动 `_agent_name_uc`**（评估过「名称唯一只对 active 生效」）：
SQLite 删唯一约束只能整表重建，而 `agent_profile` 被 `agent_artifact.agent_id`
以 ON DELETE CASCADE 引用——重建过程中的 DROP 会把产物连带删光，而「迁移零
PRAGMA」的既有约束又不允许临时关掉外键检查。同一诉求改由
`store.restore_profile` 满足（停用的 Agent 可以恢复，名字不必「腾」）。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；`sa.inspect` 判表/索引/
约束存在性；SQLite 改外键只能整表重建，故走 `batch_alter_table`（配合命名约定，
建表时的 FK 未命名），PG 走 drop + create。**勿把两种方言合并成一条 op.execute**。
`agent_artifact` 没有子表引用，batch 重建是安全的（与 0065 同法）。

Revision ID: 0066_agent_governance
Revises: 0065_agent_share
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from alembic import op

revision = '0066_agent_governance'
down_revision = '0065_agent_share'
branch_labels = None
depends_on = None

_DEFAULT_IDX = 'uq_agent_default_active'
_SQLITE_NC = {'fk': 'fk_%(table_name)s_%(column_0_name)s'}
# (表, 列, 被引用表, 被引用列, 约束名)
_SET_NULL_FKS = (
    ('agent_artifact', 'conversation_id', 'ai_chat_conversation', 'id',
     'fk_agent_artifact_conversation'),
)


def _index_names(insp, table):
    return {ix.get('name') for ix in insp.get_indexes(table)}


def _dedupe_defaults(bind):
    """把历史脏数据收敛成「每用户至多一个 active 默认」，否则建索引必然失败。

    保留 id 最小的那一个（与读取路径 `order_by(is_default desc, id asc)` 一致），
    其余原地摘掉标记——不做删除，Agent 本身与产物不受影响。
    """
    if not sa.inspect(bind).has_table('agent_profile'):
        return 0
    meta = sa.MetaData()
    t = sa.Table('agent_profile', meta, autoload_with=bind)
    rows = bind.execute(
        sa.select(t.c.id, t.c.user_id)
        .where(t.c.status == 'active', t.c.is_default == sa.true())
        .order_by(t.c.user_id, t.c.id)).fetchall()
    keep, fixed = set(), 0
    for pk, uid in rows:
        if uid in keep:
            bind.execute(t.update().where(t.c.id == pk).values(is_default=False))
            fixed += 1
        else:
            keep.add(uid)
    return fixed


def _fk_name(insp, table, column):
    for fk in insp.get_foreign_keys(table):
        if fk.get('constrained_columns') == [column]:
            return fk.get('name')
    return None


def _set_fk_ondelete(table, column, ref_table, ref_col, name, ondelete):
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
    drop_name = old or ('fk_%s_%s' % (table, column))
    with op.batch_alter_table(table, naming_convention=_SQLITE_NC) as batch:
        try:
            batch.drop_constraint(drop_name, type_='foreignkey')
        except Exception:                     # 已经是目标形态（重复执行）时忽略
            pass
        batch.create_foreign_key(name, ref_table, [column], [ref_col],
                                 ondelete=ondelete)
    return True


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    fixed = _dedupe_defaults(bind)
    if fixed:
        print('[0066] 已收敛 %d 条重复的默认 Agent 标记' % fixed)
    if insp.has_table('agent_profile') and _DEFAULT_IDX not in _index_names(insp, 'agent_profile'):
        op.create_index(_DEFAULT_IDX, 'agent_profile', ['user_id'], unique=True,
                        postgresql_where=sa.text("is_default AND status = 'active'"),
                        sqlite_where=sa.text("is_default = 1 AND status = 'active'"))
        print('[0066] %s 已创建' % _DEFAULT_IDX)
    else:
        print('[0066] %s 已存在或表缺失，跳过' % _DEFAULT_IDX)

    for item in _SET_NULL_FKS:
        if _set_fk_ondelete(*item, ondelete='SET NULL'):
            print('[0066] %s.%s 已改为 ON DELETE SET NULL' % (item[0], item[1]))


def downgrade():
    for table, column, ref_table, ref_col, name in _SET_NULL_FKS:
        if _set_fk_ondelete(table, column, ref_table, ref_col, name, ondelete=None):
            print('[0066 downgrade] %s.%s 已去掉 ON DELETE' % (table, column))

    insp = sa.inspect(op.get_bind())
    if insp.has_table('agent_profile') and _DEFAULT_IDX in _index_names(insp, 'agent_profile'):
        op.drop_index(_DEFAULT_IDX, table_name='agent_profile')
        print('[0066 downgrade] %s 已删除' % _DEFAULT_IDX)
