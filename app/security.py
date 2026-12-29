import hashlib
import secrets
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from time import monotonic

import jwt
from fastapi import Depends, Header, HTTPException, status
from jwt import PyJWKClient
from redis import Redis
from redis.exceptions import RedisError

from app.config import get_settings


@dataclass(frozen=True)
class Principal:
    subject: str
    organization_id: str
    roles: frozenset[str]


_local_hits: dict[str, list[float]] = {}
_local_hits_lock = Lock()


@lru_cache(maxsize=8)
def _jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(url, cache_keys=True)


@lru_cache(maxsize=8)
def _redis_client(url: str) -> Redis:
    return Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)


def _enforce_rate_limit(principal: Principal, settings) -> None:
    identity = hashlib.sha256(
        f"{principal.organization_id}\0{principal.subject}".encode()
    ).hexdigest()
    if settings.app_env.lower() in {"production", "staging"}:
        try:
            client = _redis_client(settings.redis_url)
            key = f"rate-limit:{identity}"
            count = client.eval(
                "local n = redis.call('INCR', KEYS[1]); "
                "if n == 1 then redis.call('EXPIRE', KEYS[1], 60) end; return n",
                1,
                key,
            )
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Request limiter is unavailable") from exc
    else:
        now = monotonic()
        with _local_hits_lock:
            hits = [stamp for stamp in _local_hits.get(identity, []) if now - stamp < 60]
            hits.append(now)
            _local_hits[identity] = hits
            count = len(hits)
    if count > settings.rate_limit_per_minute:
        raise HTTPException(
            status_code=429,
            detail="Request limit exceeded",
            headers={"Retry-After": "60"},
        )


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_principal(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> Principal:
    settings = get_settings()
    if settings.oidc_issuer and authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise _unauthorized()
        try:
            signing_key = _jwks_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=settings.oidc_audience,
                issuer=settings.oidc_issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
            organization_id = claims.get(settings.oidc_organization_claim)
            roles = claims.get(settings.oidc_roles_claim, [])
            if not isinstance(organization_id, str) or not organization_id.strip():
                raise _unauthorized()
            if (settings.oidc_organization_id
                    and organization_id != settings.oidc_organization_id):
                raise _unauthorized()
            if isinstance(roles, str):
                roles = [roles]
            if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
                raise _unauthorized()
            principal = Principal(claims["sub"], organization_id, frozenset(roles))
            _enforce_rate_limit(principal, settings)
            return principal
        except HTTPException:
            raise
        except (jwt.PyJWTError, ValueError, TypeError) as exc:
            raise _unauthorized() from exc

    if settings.app_env.lower() in {"production", "staging"}:
        raise _unauthorized()
    if not x_api_key or not secrets.compare_digest(x_api_key, settings.api_key):
        raise _unauthorized()
    principal = Principal("local-api-key", "local", frozenset({"admin", "analyst", "auditor"}))
    _enforce_rate_limit(principal, settings)
    return principal


async def require_api_key(
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    """Compatibility name for routes that require an authenticated principal."""
    return principal


def require_roles(*allowed_roles: str):
    async def dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.roles.intersection(allowed_roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return principal

    return dependency

