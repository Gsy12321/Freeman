"""v8.12：`agent_memory_item.source_conversation_id` → ON DELETE SET NULL

`agent/models.py` 的注释从 v8.6 起就写着「会话被删时置空」，但迁移 0064 建表时
留的是普通外键。后果是两边口径打架：PG 部署上删一个沉淀过记忆的会话直接外键
冲突 500（产物那条已在 0066 改成 SET NULL 兜底，记忆这条漏了）；SQLite 默认不
启用外键动作，本地只会留下指向已删会话的悬空指针——记忆面板仍显示「来源会话
#id」，点开 404。

应用层已在 `store.delete_conversation` 里显式解绑（一条 UPDATE，与产物解绑并列），
本迁移补的是**库级兜底**：DBA/运维脚本走原生 SQL 删会话、或将来别的删除路径忘了
解绑时，行为仍一致。

顺带把历史悬空指针清掉（`source_conversation_id` 指向不存在的会话行）：库里加
约束不会回头修旧数据，而 SQLite 上这批脏值正是本迁移之前删会话留下的。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；`sa.inspect` 判表/约束
存在性；SQLite 改外键只能整表重建，故走 `batch_alter_table`（配合命名约定，
建表时的 FK 未命名），PG 走 drop + create。**勿把两种方言合并成一条 op.execute**。
`agent_memory_item` 没有子表引用，batch 重建是安全的（与 0065 同法）。

Revision ID: 0068_memory_conversation_null
Revises: 0067_class_label
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = '0068_memory_conversation_null'
down_revision = '0067_class_label'
branch_labels = None
depends_on = None

_TABLE = 'agent_memory_item'
_COLUMN = 'source_conversation_id'
_REF_TABLE = 'ai_chat_conversation'
_REF_COL = 'id'
_FK_NAME = 'fk_agent_memory_item_source_conversation'
_SQLITE_NC = {'fk': 'fk_%(table_name)s_%(column_0_name)s'}


def _fk_name(insp):
    for fk in insp.get_foreign_keys(_TABLE):
        if fk.get('constrained_columns') == [_COLUMN]:
            return fk.get('name')
    return None


def _clear_dangling(bind):
    """把指向已不存在会话的来源指针置空（历史脏数据，一次性）。"""
    if not sa.inspect(bind).has_table('ai_chat_conversation'):
        return 0
    meta = sa.MetaData()
    mem = sa.Table(_TABLE, meta, autoload_with=bind)
    conv = sa.Table(_REF_TABLE, meta, autoload_with=bind)
    dangling = sa.select(mem.c.id).where(
        mem.c.source_conversation_id.isnot(None),
        ~mem.c.source_conversation_id.in_(sa.select(conv.c.id)))
    ids = [row[0] for row in bind.execute(dangling).fetchall()]
    if not ids:
        return 0
    bind.execute(mem.update().where(mem.c.id.in_(ids))
                 .values(source_conversation_id=None))
    return len(ids)


def _set_fk(ondelete):
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(_TABLE):
        return False
    old = _fk_name(insp)
    if bind.dialect.name == 'postgresql':
        if old:
            op.drop_constraint(old, _TABLE, type_='foreignkey')
        op.create_foreign_key(_FK_NAME, _TABLE, _REF_TABLE, [_COLUMN], [_REF_COL],
                              ondelete=ondelete)
        return True
    drop_name = old or ('fk_%s_%s' % (_TABLE, _COLUMN))
    with op.batch_alter_table(_TABLE, naming_convention=_SQLITE_NC) as batch:
        try:
            batch.drop_constraint(drop_name, type_='foreignkey')
        except Exception:                     # 已经是目标形态（重复执行）时忽略
            pass
        batch.create_foreign_key(_FK_NAME, _REF_TABLE, [_COLUMN], [_REF_COL],
                                 ondelete=ondelete)
    return True


def upgrade():
    bind = op.get_bind()
    fixed = _clear_dangling(bind)
    if fixed:
        print('[0068] 已清空 %d 条悬空记忆来源指针' % fixed)
    if _set_fk('SET NULL'):
        print('[0068] %s.%s 已改为 ON DELETE SET NULL' % (_TABLE, _COLUMN))
    else:
        print('[0068] 表 %s 缺失，跳过' % _TABLE)


def downgrade():
    if _set_fk(None):
        print('[0068 downgrade] %s.%s 已去掉 ON DELETE' % (_TABLE, _COLUMN))
