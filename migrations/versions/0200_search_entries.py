"""Create C's incremental search entries."""

from pathlib import Path

from alembic import op

revision = "0200"
down_revision = None
branch_labels = ("search_index",)
depends_on = None


def upgrade() -> None:
    ddl = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "pyknora"
        / "rag"
        / "retrieval"
        / "ddl.sql"
    ).read_text(encoding="utf-8")
    for statement in ddl.split(";"):
        if statement.strip():
            op.execute(statement.strip())


def downgrade() -> None:
    op.drop_table("search_entries")
