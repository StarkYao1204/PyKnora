"""Create C's incremental search entries."""

from alembic import op

revision = "0200"
down_revision = None
branch_labels = ("search_index",)
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE search_entries (
            workspace_id uuid NOT NULL,
            kb_id uuid NOT NULL,
            document_id uuid NOT NULL,
            version_id uuid NOT NULL,
            chunk_id uuid NOT NULL,
            embedding_config_id uuid NOT NULL,
            dimension integer NOT NULL CHECK (dimension > 0),
            embedding vector NOT NULL CHECK (vector_dims(embedding) = dimension),
            keyword_tokens text[] NOT NULL,
            keyword_terms tsvector NOT NULL,
            PRIMARY KEY (workspace_id, version_id, chunk_id, embedding_config_id)
        )
    """)
    op.execute(
        "CREATE INDEX search_entries_keywords_gin ON search_entries USING gin (keyword_terms)"
    )
    op.execute(
        "CREATE INDEX search_entries_scope_idx "
        "ON search_entries (workspace_id, kb_id, embedding_config_id, version_id)"
    )
    op.execute(
        "CREATE INDEX search_entries_version_idx "
        "ON search_entries (workspace_id, kb_id, document_id, version_id)"
    )


def downgrade() -> None:
    op.drop_table("search_entries")
