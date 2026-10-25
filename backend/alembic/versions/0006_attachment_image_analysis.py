"""store structured image analysis for uploaded attachments"""

import sqlalchemy as sa

from alembic import op


revision = "0006_attachment_image_analysis"
down_revision = "0005_multi_agent_orchestration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("attachments")}
    if "image_analysis_json" not in columns:
        op.add_column("attachments", sa.Column("image_analysis_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("attachments")}
    if "image_analysis_json" in columns:
        op.drop_column("attachments", "image_analysis_json")
