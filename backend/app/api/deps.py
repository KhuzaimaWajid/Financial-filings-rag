"""FastAPI dependencies: shared objects live on app.state and are built once at startup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.security import InvalidToken, decode_token
from app.auth.users import get_user_by_id
from app.config import Settings
from app.db import session_scope
from app.search.retriever import Retriever

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    id: int
    email: str


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_retriever(request: Request) -> Retriever:
    return request.app.state.retriever  # type: ignore[no-any-return]


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> CurrentUser:
    """Resolve the Bearer token to an active user, or answer 401."""
    unauthorized = HTTPException(
        status_code=401, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise unauthorized
    settings: Settings = request.app.state.settings
    try:
        claims = decode_token(credentials.credentials, settings.require_jwt_secret())
        user_id = int(claims["sub"])
    except (InvalidToken, ValueError):
        raise unauthorized from None
    with session_scope() as session:
        user = get_user_by_id(session, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    return CurrentUser(user.id, user.email)
