"""v8.11：考试/作业加班级标签（class_name）

Agent 产物同步进在线考试/作业练习时只带专业与课程，教师拿到的草稿分不清是哪
个班的卷子——同一门课三个班就得建三份同名草稿，靠标题手写班级。

**为什么是文本列而不是 `class_id` 外键**：本仓没有班级表（`agent/context.py`
模块说明里记了这条实测结论，学生归属一直靠「课程 + 可邀请名单」隐式表达）。
为这个标签新建一张班级主数据表，要连带做 CRUD、导入、权限与历史数据回填，
与「不大的更新」不相称；文本列先满足「教师能一眼分清」，将来真有班级主数据
时再加列迁移过去。

口径：可空、无默认、不参与判分/名单/权限/统计任何计算，只是教师侧的分类标签。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master，`sa.inspect` 判列存在性；
加可空列在 SQLite 与 PG 上都是 `ALTER TABLE ... ADD COLUMN`，无需
`batch_alter_table`（那是改约束/重建表才需要的）。

Revision ID: 0067_class_label
Revises: 0066_agent_governance
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from alembic import op

revision = '0067_class_label'
down_revision = '0066_agent_governance'
branch_labels = None
depends_on = None

_COLUMN = 'class_name'
_TABLES = ('exam', 'homework')


def _has_column(insp, table, column):
    return any(col.get('name') == column for col in insp.get_columns(table))


def upgrade():
    insp = sa.inspect(op.get_bind())
    for table in _TABLES:
        if not insp.has_table(table):
            print('[0067] 表 %s 缺失，跳过' % table)
            continue
        if _has_column(insp, table, _COLUMN):
            print('[0067] %s.%s 已存在，跳过' % (table, _COLUMN))
            continue
        op.add_column(table, sa.Column(_COLUMN, sa.String(length=50), nullable=True))
        print('[0067] %s.%s 已添加' % (table, _COLUMN))


def downgrade():
    insp = sa.inspect(op.get_bind())
    for table in _TABLES:
        if not insp.has_table(table) or not _has_column(insp, table, _COLUMN):
            continue
        with op.batch_alter_table(table) as batch:
            batch.drop_column(_COLUMN)
        print('[0067 downgrade] %s.%s 已删除' % (table, _COLUMN))
