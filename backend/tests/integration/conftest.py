"""Integration tests need Postgres with pgvector (schema applied with `alembic upgrade head`)
and Redis. They are skipped unless TEST_DATABASE_URL is set; CI provides both as services.

    TEST_DATABASE_URL=postgresql+psycopg://finrag:finrag@localhost:5432/finrag
    TEST_REDIS_URL=redis://localhost:6379/15
"""

import os

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("psycopg")
pytest.importorskip("pgvector")

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")


def pytest_collection_modifyitems(items):
    for item in items:
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def db_url() -> str:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    return TEST_DATABASE_URL


@pytest.fixture()
def session(db_url):
    """A session on a clean database. Each test commits for real, so tables are truncated first."""
    from sqlalchemy import text

    from app.db import session_scope

    with session_scope(db_url) as s:
        s.execute(
            text(
                "TRUNCATE chunks, ingest_jobs, queries, eval_questions, filings, companies, users RESTART IDENTITY CASCADE"
            )
        )
    with session_scope(db_url) as s:
        yield s


@pytest.fixture()
def redis_client():
    if not TEST_REDIS_URL:
        pytest.skip("TEST_REDIS_URL not set")
    import redis

    client = redis.Redis.from_url(TEST_REDIS_URL)
    client.flushdb()
    yield client
    client.flushdb()
