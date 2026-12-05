"""Register, log in, who am I."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import CurrentUser, get_current_user
from app.api.schemas import Credentials, TokenResponse, UserOut
from app.auth import security
from app.auth.users import create_user, get_user_by_email
from app.config import Settings
from app.db import session_scope
from app.ratelimit import RateLimiter

router = APIRouter(prefix="/auth", tags=["auth"])

# Per email and per client address: 5 attempts at once, then one every 6 seconds.
_AUTH_RATE, _AUTH_BURST = 10 / 60, 5


def _throttle(request: Request, kind: str, who: str) -> None:
    limiter = RateLimiter(request.app.state.bucket, f"ratelimit:{kind}:{who}", _AUTH_RATE, _AUTH_BURST)
    wait = limiter.try_acquire()
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Try again shortly.",
            headers={"Retry-After": str(math.ceil(wait))},
        )


def _token_response(settings: Settings, user_id: int, email: str) -> TokenResponse:
    token = security.create_token(user_id, email, settings.require_jwt_secret(), settings.jwt_ttl_minutes)
    return TokenResponse(access_token=token, user=UserOut(id=user_id, email=email))


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(body: Credentials, request: Request) -> TokenResponse:
    settings: Settings = request.app.state.settings
    if not settings.allow_registration:
        raise HTTPException(status_code=403, detail="Registration is disabled")
    email = security.normalize_email(body.email)
    if not security.is_valid_email(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    _throttle(request, "register-ip", request.client.host if request.client else "unknown")
    with session_scope() as session:
        user = create_user(session, email, body.password)
    if user is None:
        raise HTTPException(status_code=409, detail="That email is already registered")
    return _token_response(settings, user.id, user.email)


@router.post("/login", response_model=TokenResponse)
def login(body: Credentials, request: Request) -> TokenResponse:
    settings: Settings = request.app.state.settings
    email = security.normalize_email(body.email)
    _throttle(request, "login-email", email)
    with session_scope() as session:
        user = get_user_by_email(session, email)
    # Same answer for "no such user" and "wrong password" so emails cannot be probed.
    if user is None or not user.is_active or not security.verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    return _token_response(settings, user.id, user.email)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser = Depends(get_current_user)) -> UserOut:
    return UserOut(id=user.id, email=user.email)
