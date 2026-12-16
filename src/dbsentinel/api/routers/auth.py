"""Self-issued JWTs: short-lived access token plus refresh token (ADR 0005)."""

from __future__ import annotations

import jwt
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from dbsentinel.api.deps import StateDep
from dbsentinel.core.security import decode_token, issue_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105  # OAuth2 token type, not a secret
    expires_in: int


def _pair(state: StateDep, email: str) -> TokenPair:
    s = state.settings
    user = state.users[email]
    secret = s.jwt_secret.get_secret_value()
    return TokenPair(
        access_token=issue_token(
            subject=email,
            role=user.role,
            token_type="access",  # noqa: S106
            secret=secret,
            ttl_s=s.jwt_access_ttl_s,
        ),
        refresh_token=issue_token(
            subject=email,
            role=user.role,
            token_type="refresh",  # noqa: S106
            secret=secret,
            ttl_s=s.jwt_refresh_ttl_s,
        ),
        expires_in=s.jwt_access_ttl_s,
    )


@router.post("/token")
def login(body: LoginRequest, state: StateDep) -> TokenPair:
    user = state.users.get(body.email)
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return _pair(state, body.email)


@router.post("/refresh")
def refresh(body: RefreshRequest, state: StateDep) -> TokenPair:
    try:
        claims = decode_token(
            body.refresh_token,
            secret=state.settings.jwt_secret.get_secret_value(),
            expected_type="refresh",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from None
    if claims["sub"] not in state.users:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Unknown user")
    return _pair(state, claims["sub"])
