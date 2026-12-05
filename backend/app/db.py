"""Database engine and session helpers (SQLAlchemy 2.0, psycopg 3)."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


@lru_cache(maxsize=4)
def _engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10, future=True)


def get_engine(url: Optional[str] = None) -> Engine:
    return _engine_for(url or get_settings().database_url)


def get_sessionmaker(url: Optional[str] = None) -> "sessionmaker[Session]":
    return sessionmaker(bind=get_engine(url), expire_on_commit=False, future=True)


@contextmanager
def session_scope(url: Optional[str] = None) -> Iterator[Session]:
    """Commit on success, roll back on any exception, always close."""
    session = get_sessionmaker(url)()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
