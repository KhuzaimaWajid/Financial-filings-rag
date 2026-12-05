"""The ORM models and the SQL migration describe the same schema (guards against drift)."""

from sqlalchemy import inspect

from app.db import get_engine
from app.models import Base


def test_every_model_column_exists_in_the_migrated_database(db_url):
    inspector = inspect(get_engine(db_url))
    for table in Base.metadata.sorted_tables:
        assert inspector.has_table(table.name), f"missing table {table.name}"
        db_columns = {c["name"] for c in inspector.get_columns(table.name)}
        model_columns = {c.name for c in table.columns}
        assert model_columns == db_columns, f"{table.name}: model {model_columns ^ db_columns} differ from database"


def test_expected_indexes_exist(db_url):
    inspector = inspect(get_engine(db_url))
    names = {i["name"] for i in inspector.get_indexes("chunks")}
    assert {"ix_chunks_tsv", "ix_chunks_embedding_hnsw"} <= names
    assert any(u["name"] == "uq_chunks_filing_ordinal" for u in inspector.get_unique_constraints("chunks"))
    assert any(u["name"] == "uq_ingest_jobs_filing_step" for u in inspector.get_unique_constraints("ingest_jobs"))
