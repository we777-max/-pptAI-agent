"""add per-slide editing, attachment storage, and run heartbeats"""

from alembic import op
import sqlalchemy as sa


revision = "0003_agent_editing_attachments"
down_revision = "0002_agent_phase1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_messages", sa.Column("target_slide_id", sa.String(length=64), nullable=True))

    op.add_column("agent_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "agent_runs",
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "attachments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=160), nullable=False, server_default="application/octet-stream"),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("parsed_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("attachments")
    op.drop_column("agent_runs", "cancel_requested")
    op.drop_column("agent_runs", "heartbeat_at")
    op.drop_column("agent_messages", "target_slide_id")
