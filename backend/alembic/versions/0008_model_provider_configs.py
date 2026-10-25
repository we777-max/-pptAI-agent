"""user-configurable model providers (OpenAI-compatible)"""

import sqlalchemy as sa

from alembic import op


revision = "0008_model_provider_configs"
down_revision = "0007_knowledge_memory_mcp_skills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_provider_configs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(48), nullable=False, unique=True),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("base_url", sa.String(300), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_model_provider_configs_enabled", "model_provider_configs", ["enabled"])
    op.create_index("ix_model_provider_configs_is_active", "model_provider_configs", ["is_active"])


def downgrade() -> None:
    op.drop_table("model_provider_configs")
