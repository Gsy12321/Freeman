"""notebook_path_and_team_streak

学习路径节点挂配套代码笔记本（learning_path_node.notebook_id），团队补共享连续
学习天数（team.shared_streak_days / last_sync_date）。

⚠️ 幂等 + 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master，一律 `sa.inspect` 判
存在性再改。这两处扩列都是**同一条迁移重复执行**会撞的典型：
`bootstrap.init_database()` 先 `db.create_all()` 再 `alembic upgrade()`，而 SQLite
的 ALTER 是隐式提交的——上一次在加列后被中断（版本号还是旧值）会留下「列已存在、
alembic_version 未前进」的库；此时再无条件 `add_column` 会进入 batch 重建，
`add_col_ordering` 追加的 (末列, notebook_id) 与反射出的列顺序
notebook_id→title→…→file_size 首尾相接，sqlalchemy 的拓扑排序直接抛
CircularDependencyError，而不是通常的 duplicate column。

因此这里按列判重、缺什么补什么：
- 可空列在 SQLite/PG 上都是 `ALTER TABLE ... ADD COLUMN`，不需要 batch_alter_table
  （那是改约束/重建表才需要的，见 0067 的口径）；
- 外键只在 PG 上补（SQLite 不支持 ADD CONSTRAINT）。既有库该外键早已随
  `db.create_all()` 建于建表语句里；纯迁移建出的 SQLite 库与 0052 给同一张表补
  `course_id` 同口径——本地开发库不强制外键，模型侧关系照常可用。

Revision ID: 55c0d25c64f6
Revises: 0046_answer_oj_status
Create Date: 2026-11-11 16:03:51.888343

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '55c0d25c64f6'
down_revision = '0046_answer_oj_status'
branch_labels = None
depends_on = None

_NODE_TABLE = 'learning_path_node'
_NODE_COLUMN = 'notebook_id'
_NODE_FK = 'fk_learning_path_node_notebook_id'
_TEAM_TABLE = 'team'
_TEAM_COLUMNS = (
    ('shared_streak_days', sa.Column('shared_streak_days', sa.Integer(), nullable=True)),
    ('last_sync_date', sa.Column('last_sync_date', sa.Date(), nullable=True)),
)


def _columns(insp, table):
    return {c['name'] for c in insp.get_columns(table)}


def _has_fk(insp, table, column):
    """该列上是否已存在指向外键（按 constrained_columns 判，反射不一定带约束名）。"""
    return any(fk.get('constrained_columns') == [column]
               for fk in insp.get_foreign_keys(table))


def _add_missing_columns(insp, table, columns):
    """逐列判重后补列；已存在的列原样保留（重复执行安全）。"""
    if not insp.has_table(table):
        print('[55c0] 表 %s 缺失，跳过扩列' % table)
        return
    have = _columns(insp, table)
    added = []
    for name, col in columns:
        if name in have:
            continue
        op.add_column(table, col)
        added.append(name)
    print('[55c0] %s 扩列：%s' % (
        table, ', '.join(added) or '无（已存在，幂等跳过）'))


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # ── 1. learning_path_node.notebook_id ──────────────────────
    _add_missing_columns(
        insp, _NODE_TABLE,
        ((_NODE_COLUMN, sa.Column(_NODE_COLUMN, sa.Integer(), nullable=True)),))

    # ── 2. notebook 外键：仅 PG 能 ALTER 补 ─────────────────────
    if bind.dialect.name == 'postgresql' and insp.has_table(_NODE_TABLE):
        insp = sa.inspect(bind)  # 上面可能刚加过列，刷新反射
        if _has_fk(insp, _NODE_TABLE, _NODE_COLUMN):
            print('[55c0] %s.%s 外键已存在，跳过' % (_NODE_TABLE, _NODE_COLUMN))
        else:
            op.create_foreign_key(_NODE_FK, _NODE_TABLE, 'notebook',
                                  [_NODE_COLUMN], ['id'])
            print('[55c0] %s.%s 外键已创建' % (_NODE_TABLE, _NODE_COLUMN))
    elif insp.has_table(_NODE_TABLE):
        print('[55c0] %s 不支持 ADD CONSTRAINT，外键仅 PG 补（本地库由建表语句或既有表承担）'
              % bind.dialect.name)

    # ── 3. team 共享连续天数 ───────────────────────────────────
    _add_missing_columns(insp, _TEAM_TABLE, _TEAM_COLUMNS)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(_TEAM_TABLE):
        have = _columns(insp, _TEAM_TABLE)
        for name, _col in reversed(_TEAM_COLUMNS):
            if name in have:
                op.drop_column(_TEAM_TABLE, name)
                print('[55c0 downgrade] %s.%s 已删除' % (_TEAM_TABLE, name))
            else:
                print('[55c0 downgrade] %s.%s 不存在，跳过' % (_TEAM_TABLE, name))

    if insp.has_table(_NODE_TABLE) and _NODE_COLUMN in _columns(insp, _NODE_TABLE):
        if bind.dialect.name == 'postgresql':
            insp = sa.inspect(bind)
            for fk in insp.get_foreign_keys(_NODE_TABLE):
                if fk.get('constrained_columns') == [_NODE_COLUMN] and fk.get('name'):
                    op.drop_constraint(fk['name'], _NODE_TABLE, type_='foreignkey')
                    print('[55c0 downgrade] 外键 %s 已删除' % fk['name'])
            op.drop_column(_NODE_TABLE, _NODE_COLUMN)
        else:
            # SQLite 摘带外键的列只能整表重建，外键随列一起消失
            with op.batch_alter_table(_NODE_TABLE) as batch:
                batch.drop_column(_NODE_COLUMN)
        print('[55c0 downgrade] %s.%s 已删除' % (_NODE_TABLE, _NODE_COLUMN))
    else:
        print('[55c0 downgrade] %s.%s 不存在，跳过' % (_NODE_TABLE, _NODE_COLUMN))
