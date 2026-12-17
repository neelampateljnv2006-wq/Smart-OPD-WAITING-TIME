"""add_email_to_user_accounts

Revision ID: 6b1e2f9a4c10
Revises: 497d115f7d3e
Create Date: 2026-12-16 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "6b1e2f9a4c10"
down_revision: Union[str, Sequence[str], None] = "497d115f7d3e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("user_accounts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("email", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("user_accounts", schema=None) as batch_op:
        batch_op.drop_column("email")
