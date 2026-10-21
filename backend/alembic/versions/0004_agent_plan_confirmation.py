"""add plan confirmation stage for agent runs"""

from alembic import op
import sqlalchemy as sa


revision = "0004_agent_plan_confirmation"
down_revision = "0003_agent_editing_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="apply"),
    )
    op.add_column("agent_runs", sa.Column("plan_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "plan_json")
    op.drop_column("agent_runs", "mode")
