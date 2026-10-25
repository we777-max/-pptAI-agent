"""add multi-agent task observability and deck versions"""

import sqlalchemy as sa

from alembic import op

revision = "0005_multi_agent_orchestration"
down_revision = "0004_agent_plan_confirmation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    deck_columns = {column["name"] for column in inspector.get_columns("decks")}
    if "version" not in deck_columns:
        op.add_column(
            "decks",
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        )

    run_columns = {column["name"] for column in inspector.get_columns("agent_runs")}
    additions = [
        sa.Column("input_message_id", sa.String(length=36), nullable=True),
        sa.Column("intent", sa.String(length=32), nullable=True),
        sa.Column("edit_scope_json", sa.JSON(), nullable=True),
        sa.Column("brief_json", sa.JSON(), nullable=True),
        sa.Column("outline_json", sa.JSON(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column(
            "prompt_version",
            sa.String(length=32),
            nullable=False,
            server_default="multi-v1",
        ),
        sa.Column("token_budget", sa.Integer(), nullable=False, server_default="30000"),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost", sa.Float(), nullable=False, server_default="0"),
        sa.Column("review_round", sa.Integer(), nullable=False, server_default="0"),
    ]
    for column in additions:
        if column.name not in run_columns:
            op.add_column("agent_runs", column)
    run_indexes = {index["name"] for index in inspector.get_indexes("agent_runs")}
    if "ix_agent_runs_input_message_id" not in run_indexes:
        op.create_index(
            "ix_agent_runs_input_message_id", "agent_runs", ["input_message_id"]
        )
    # SQLite cannot ALTER an existing table to add a foreign key. The application
    # validates the binding there; PostgreSQL receives the database-level FK.
    if bind.dialect.name != "sqlite":
        op.create_foreign_key(
            "fk_agent_runs_input_message_id",
            "agent_runs",
            "agent_messages",
            ["input_message_id"],
            ["id"],
            ondelete="SET NULL",
        )

    tables = set(sa.inspect(bind).get_table_names())
    if "agent_tasks" not in tables:
        op.create_table(
            "agent_tasks",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("run_id", sa.String(length=36), nullable=False),
            sa.Column("agent_type", sa.String(length=48), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("depends_on_json", sa.JSON(), nullable=False),
            sa.Column("input_json", sa.JSON(), nullable=False),
            sa.Column("output_json", sa.JSON(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("attempt", sa.Integer(), nullable=False),
            sa.Column("model", sa.String(length=100), nullable=True),
            sa.Column("prompt_version", sa.String(length=32), nullable=False),
            sa.Column("input_tokens", sa.Integer(), nullable=False),
            sa.Column("output_tokens", sa.Integer(), nullable=False),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "run_id", "sequence", name="uq_agent_task_run_sequence"
            ),
        )
        op.create_index("ix_agent_tasks_run_id", "agent_tasks", ["run_id"])
        op.create_index("ix_agent_tasks_agent_type", "agent_tasks", ["agent_type"])
        op.create_index("ix_agent_tasks_status", "agent_tasks", ["status"])

    if "deck_versions" not in tables:
        op.create_table(
            "deck_versions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("deck_id", sa.String(length=36), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("brief_json", sa.JSON(), nullable=True),
            sa.Column("outline_json", sa.JSON(), nullable=True),
            sa.Column("content_json", sa.JSON(), nullable=True),
            sa.Column("visual_json", sa.JSON(), nullable=True),
            sa.Column("ir_json", sa.JSON(), nullable=False),
            sa.Column("created_by_run_id", sa.String(length=36), nullable=True),
            sa.Column("label", sa.String(length=160), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(["deck_id"], ["decks.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["created_by_run_id"], ["agent_runs.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("deck_id", "version", name="uq_deck_version_number"),
        )
        op.create_index("ix_deck_versions_deck_id", "deck_versions", ["deck_id"])
        op.create_index(
            "ix_deck_versions_created_by_run_id", "deck_versions", ["created_by_run_id"]
        )


def downgrade() -> None:
    op.drop_index("ix_deck_versions_created_by_run_id", table_name="deck_versions")
    op.drop_index("ix_deck_versions_deck_id", table_name="deck_versions")
    op.drop_table("deck_versions")
    op.drop_index("ix_agent_tasks_status", table_name="agent_tasks")
    op.drop_index("ix_agent_tasks_agent_type", table_name="agent_tasks")
    op.drop_index("ix_agent_tasks_run_id", table_name="agent_tasks")
    op.drop_table("agent_tasks")
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint(
            "fk_agent_runs_input_message_id", "agent_runs", type_="foreignkey"
        )
    op.drop_index("ix_agent_runs_input_message_id", table_name="agent_runs")
    for column in (
        "review_round",
        "estimated_cost",
        "tokens_used",
        "token_budget",
        "prompt_version",
        "provider",
        "result_json",
        "outline_json",
        "brief_json",
        "edit_scope_json",
        "intent",
        "input_message_id",
    ):
        op.drop_column("agent_runs", column)
    op.drop_column("decks", "version")
