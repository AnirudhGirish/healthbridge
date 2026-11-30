"""Nearest-hospital SOS routing: hospital map positions and per-request routing/escalation state.

Revision ID: e5f1a3c8b902
Revises: c7d2a91e4f30
Create Date: 2026-11-30 10:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "e5f1a3c8b902"
down_revision = "c7d2a91e4f30"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("hospital_profiles") as b:
        b.add_column(sa.Column("latitude", sa.Numeric(9, 6), nullable=True))
        b.add_column(sa.Column("longitude", sa.Numeric(9, 6), nullable=True))
        b.add_column(sa.Column("location_source", sa.String(length=20), nullable=True))
        b.add_column(sa.Column("location_label", sa.String(length=300), nullable=True))
    with op.batch_alter_table("emergency_requests") as b:
        b.add_column(sa.Column("routing", sa.JSON(), nullable=True))
        b.add_column(sa.Column("alert_level", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("emergency_requests") as b:
        b.drop_column("alert_level")
        b.drop_column("routing")
    with op.batch_alter_table("hospital_profiles") as b:
        b.drop_column("location_label")
        b.drop_column("location_source")
        b.drop_column("longitude")
        b.drop_column("latitude")
