"""Store whether a member can access their workspace."""

import sqlalchemy as sa
from alembic import op

revision = "0321"
down_revision = "0301"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_members",
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("workspace_members", "enabled")
