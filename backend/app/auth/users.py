"""User persistence (plain SQL)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.security import hash_password

SQL_INSERT_USER = """
INSERT INTO users (email, password_hash) VALUES (:email, :password_hash)
ON CONFLICT (email) DO NOTHING
RETURNING id
"""
SQL_BY_EMAIL = "SELECT id, email, password_hash, is_active FROM users WHERE email = :email"
SQL_BY_ID = "SELECT id, email, password_hash, is_active FROM users WHERE id = :id"


@dataclass(frozen=True)
class UserRecord:
    id: int
    email: str
    password_hash: str
    is_active: bool


def _row(row: object) -> Optional[UserRecord]:
    if row is None:
        return None
    m = dict(row)  # type: ignore[call-overload]
    return UserRecord(int(m["id"]), m["email"], m["password_hash"], bool(m["is_active"]))


def create_user(session: Session, email: str, password: str) -> Optional[UserRecord]:
    """Returns None if the email is already registered."""
    new_id = session.execute(
        text(SQL_INSERT_USER), {"email": email, "password_hash": hash_password(password)}
    ).scalar_one_or_none()
    if new_id is None:
        return None
    return get_user_by_id(session, int(new_id))


def get_user_by_email(session: Session, email: str) -> Optional[UserRecord]:
    return _row(session.execute(text(SQL_BY_EMAIL), {"email": email}).mappings().first())


def get_user_by_id(session: Session, user_id: int) -> Optional[UserRecord]:
    return _row(session.execute(text(SQL_BY_ID), {"id": user_id}).mappings().first())
