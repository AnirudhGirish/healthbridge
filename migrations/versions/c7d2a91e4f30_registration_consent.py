"""Record Terms acceptance and explicit health-data consent at registration.

Revision ID: c7d2a91e4f30
Revises: b41c7e2d9a10
Create Date: 2026-11-28 04:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "c7d2a91e4f30"
down_revision = "b41c7e2d9a10"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("terms_accepted_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("terms_version", sa.String(length=20), nullable=True))
        b.add_column(sa.Column("health_consent_at", sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table("users") as b:
        b.drop_column("health_consent_at")
        b.drop_column("terms_version")
        b.drop_column("terms_accepted_at")
