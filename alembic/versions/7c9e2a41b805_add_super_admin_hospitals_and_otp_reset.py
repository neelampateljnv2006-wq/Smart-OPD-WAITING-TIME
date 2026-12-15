"""add_super_admin_hospitals_and_otp_reset

Revision ID: 7c9e2a41b805
Revises: 497d115f7d3e
Create Date: 2026-12-15 15:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7c9e2a41b805"
down_revision: Union[str, Sequence[str], None] = "497d115f7d3e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hospitals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("hospital_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), server_default=sa.text("'Main Campus'"), nullable=True),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("created_by", sa.Text(), server_default=sa.text("'system'"), nullable=True),
        sa.Column("created_at", sa.Text(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_hospitals_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hospital_id"),
        sa.UniqueConstraint("code"),
    )

    with op.batch_alter_table("departments", schema=None) as batch_op:
        batch_op.add_column(sa.Column("hospital_id", sa.Text(), server_default=sa.text("'HOSP-001'"), nullable=False))

    with op.batch_alter_table("doctors", schema=None) as batch_op:
        batch_op.add_column(sa.Column("hospital_id", sa.Text(), server_default=sa.text("'HOSP-001'"), nullable=False))
        batch_op.add_column(sa.Column("account_status", sa.Text(), server_default=sa.text("'active'"), nullable=False))
        batch_op.add_column(sa.Column("created_by", sa.Text(), nullable=True))

    with op.batch_alter_table("patients", schema=None) as batch_op:
        batch_op.add_column(sa.Column("hospital_id", sa.Text(), server_default=sa.text("'HOSP-001'"), nullable=False))

    with op.batch_alter_table("password_reset_tokens", schema=None) as batch_op:
        batch_op.add_column(sa.Column("otp_hash", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("verification_channel", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("request_type", sa.Text(), server_default=sa.text("'admin_token'"), nullable=False))
        batch_op.add_column(sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False))
        batch_op.add_column(sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False))
        batch_op.add_column(sa.Column("verified_at", sa.Text(), nullable=True))

    with op.batch_alter_table("user_accounts", schema=None) as batch_op:
        try:
            batch_op.drop_constraint("ck_ua_role", type_="check")
        except Exception:
            pass
        batch_op.add_column(sa.Column("hospital_id", sa.Text(), server_default=sa.text("'HOSP-001'"), nullable=False))
        batch_op.add_column(sa.Column("email", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("mobile", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("is_active", sa.Integer(), server_default=sa.text("1"), nullable=False))
        batch_op.add_column(sa.Column("account_status", sa.Text(), server_default=sa.text("'active'"), nullable=False))
        batch_op.add_column(sa.Column("session_version", sa.Integer(), server_default=sa.text("1"), nullable=False))
        batch_op.add_column(sa.Column("created_by", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("created_at", sa.Text(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False))
        batch_op.add_column(sa.Column("approved_by", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("approved_at", sa.Text(), nullable=True))
        batch_op.create_check_constraint(
            "ck_ua_role",
            "role IN ('super_admin', 'admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')",
        )
        batch_op.create_check_constraint("ck_ua_active", "is_active IN (0, 1)")
        batch_op.create_check_constraint(
            "ck_ua_status",
            "account_status IN ('pending', 'active', 'deactivated', 'suspended')",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_accounts", schema=None) as batch_op:
        for cname in ("ck_ua_status", "ck_ua_active", "ck_ua_role"):
            try:
                batch_op.drop_constraint(cname, type_="check")
            except Exception:
                pass
        for col in ("approved_at", "approved_by", "created_at", "created_by", "session_version", "account_status", "is_active", "mobile", "email", "hospital_id"):
            batch_op.drop_column(col)
        batch_op.create_check_constraint(
            "ck_ua_role",
            "role IN ('admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')",
        )

    with op.batch_alter_table("password_reset_tokens", schema=None) as batch_op:
        for col in ("verified_at", "max_attempts", "attempts", "request_type", "verification_channel", "otp_hash"):
            batch_op.drop_column(col)

    with op.batch_alter_table("patients", schema=None) as batch_op:
        batch_op.drop_column("hospital_id")

    with op.batch_alter_table("doctors", schema=None) as batch_op:
        for col in ("created_by", "account_status", "hospital_id"):
            batch_op.drop_column(col)

    with op.batch_alter_table("departments", schema=None) as batch_op:
        batch_op.drop_column("hospital_id")

    op.drop_table("hospitals")
