"""Report intelligence (dates, review notes, per-row review reasons, sections, sources),
storage backend per report, and Supabase Data-API lockdown (RLS on every table).

Revision ID: b41c7e2d9a10
Revises: 9f30742aa06a
Create Date: 2026-11-27 23:30:00
"""
from alembic import op
import sqlalchemy as sa

revision = "b41c7e2d9a10"
down_revision = "9f30742aa06a"
branch_labels = None
depends_on = None

LOCKDOWN = """
DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.tablename);
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon', t.tablename);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM authenticated', t.tablename);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM authenticated;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM authenticated;
  END IF;
END $$;
"""


def upgrade():
    with op.batch_alter_table("medical_reports") as b:
        b.add_column(sa.Column("storage_backend", sa.String(length=20), nullable=False, server_default="local"))
        b.add_column(sa.Column("report_date", sa.Date(), nullable=True))
        b.add_column(sa.Column("report_date_text", sa.String(length=60), nullable=True))
        b.add_column(sa.Column("ai_assisted", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("review_notes", sa.JSON(), nullable=True))
        b.create_index("ix_medical_reports_user_category", ["user_id", "category"], unique=False)
    with op.batch_alter_table("ocr_extraction_results") as b:
        b.add_column(sa.Column("review_reason", sa.String(length=200), nullable=True))
        b.add_column(sa.Column("section", sa.String(length=30), nullable=True))
        b.add_column(sa.Column("source", sa.String(length=10), nullable=False, server_default="ocr"))
    if op.get_bind().dialect.name == "postgresql":
        # The app connects as the database owner (bypasses RLS). Supabase's public Data API roles
        # (anon / authenticated) must never read these tables directly.
        op.execute(LOCKDOWN)


def downgrade():
    with op.batch_alter_table("ocr_extraction_results") as b:
        b.drop_column("source")
        b.drop_column("section")
        b.drop_column("review_reason")
    with op.batch_alter_table("medical_reports") as b:
        b.drop_index("ix_medical_reports_user_category")
        b.drop_column("review_notes")
        b.drop_column("ai_assisted")
        b.drop_column("report_date_text")
        b.drop_column("report_date")
        b.drop_column("storage_backend")
