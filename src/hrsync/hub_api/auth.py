"""Bearer-token auth: token -> User(role, store). Tokens come from settings (.env)."""

import hmac
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hrsync.domain.enums import UserRole

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class User:
    role: UserRole
    store_id: str | None = None


def parse_tokens(spec: str) -> dict[str, User]:
    """Parse 'token:role[:store_id],token2:role2' into {token: User}."""
    users: dict[str, User] = {}
    for item in filter(None, (part.strip() for part in spec.split(","))):
        token, role, *rest = item.split(":")
        user = User(UserRole(role), rest[0] if rest else None)
        if user.role is UserRole.STORE_MANAGER and user.store_id is None:
            raise ValueError("store_manager token needs a store id")
        users[token] = user
    return users


def current_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if creds is None:
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    found: User | None = None
    for token, user in request.app.state.tokens.items():
        if hmac.compare_digest(token.encode(), creds.credentials.encode()):
            found = user
    if found is None:
        raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer"})
    return found


def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role is not UserRole.HR_ADMIN:
        raise HTTPException(403, "hr_admin only")
    return user
