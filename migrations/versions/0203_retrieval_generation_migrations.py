"""Record generation activation and rollback in the transition transaction."""

import sqlalchemy as sa
from alembic import op

revision = "0203"
down_revision = "0202"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generation_migrations",
        sa.Column("migration_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kb_id", sa.Uuid(), nullable=False),
        sa.Column("from_generation_id", sa.Uuid(), nullable=False),
        sa.Column("to_generation_id", sa.Uuid(), nullable=False),
        sa.Column("from_fingerprint", sa.JSON(), nullable=False),
        sa.Column("to_fingerprint", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_documents", sa.Integer(), nullable=False),
        sa.Column("validation", sa.JSON(), nullable=False),
        sa.Column("operator_id", sa.Uuid(), nullable=False),
        sa.Column("rollback_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id", "kb_id", "from_generation_id"],
            ["index_generations.workspace_id", "index_generations.kb_id", "index_generations.id"],
            name="fk_generation_migrations_from_scope",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "kb_id", "to_generation_id"],
            ["index_generations.workspace_id", "index_generations.kb_id", "index_generations.id"],
            name="fk_generation_migrations_to_scope",
        ),
        sa.CheckConstraint("processed_documents >= 0", name="nonnegative_documents"),
    )
    op.create_index(
        "ix_generation_migrations_scope_finished",
        "generation_migrations",
        ["workspace_id", "kb_id", "finished_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_generation_migrations_scope_finished", table_name="generation_migrations")
    op.drop_table("generation_migrations")
