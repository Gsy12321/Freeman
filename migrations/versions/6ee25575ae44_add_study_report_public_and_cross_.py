"""add study_report_public and cross_module hooks

Revision ID: 6ee25575ae44
Revises: 55c0d25c64f6
Create Date: 2026-11-11 16:11:54.138082

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '6ee25575ae44'
down_revision = '55c0d25c64f6'
branch_labels = None
depends_on = None


def upgrade():
    # server_default=false 让存量用户行回填为"不公开"（PG 不允许无默认值直接加 NOT NULL 列）
    # 先判列存在：启动路径是 create_all() + upgrade()，列可能已随模型建表存在，
    # 无条件 batch 加列会在重建时把已存在的列名再排一次序，抛 CircularDependencyError
    insp = sa.inspect(op.get_bind())
    if any(c['name'] == 'is_study_report_public' for c in insp.get_columns('user')):
        print('[6ee2] user.is_study_report_public 已存在，跳过')
        return
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('is_study_report_public', sa.Boolean(),
                                      server_default=sa.false(), nullable=False))


def downgrade():
    insp = sa.inspect(op.get_bind())
    if not any(c['name'] == 'is_study_report_public' for c in insp.get_columns('user')):
        print('[6ee2 downgrade] user.is_study_report_public 不存在，跳过')
        return
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_column('is_study_report_public')
