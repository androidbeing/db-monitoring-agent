"""Auth and role checks enforced on every route (Security > Access to the agent)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from dbsentinel.api.state import AppState, User
from dbsentinel.core.security import decode_token
from dbsentinel.domain.models import Role

bearer = HTTPBearer(auto_error=False)


def get_state(request: Request) -> AppState:
    state: AppState = request.app.state.dbsentinel
    return state


StateDep = Annotated[AppState, Depends(get_state)]


def current_user(
    state: StateDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized
    try:
        claims = decode_token(
            creds.credentials,
            secret=state.settings.jwt_secret.get_secret_value(),
            expected_type="access",
        )
    except jwt.InvalidTokenError:
        raise unauthorized from None
    user = state.users.get(claims["sub"])
    if user is None:
        raise unauthorized
    return user


def require_role(minimum: Role) -> Callable[[User], User]:
    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role.rank < minimum.rank:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"Requires {minimum} role")
        return user

    return check


Viewer = Annotated[User, Depends(require_role(Role.VIEWER))]
Operator = Annotated[User, Depends(require_role(Role.OPERATOR))]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
