"""Who is calling: resolves the bearer token on every request, server side."""

import hmac
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from flask import current_app, g, request

from logic.codes import OP_CODES
from logic.errors import ApiError


@dataclass(frozen=True)
class Account:
    student_uuid: str
    is_admin: bool
    stub: bool = False


def bearer_token() -> str | None:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" and token else None


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", cache_keys=True,
                           lifespan=600, timeout=5)


def _signing_key(url: str, token: str):
    return _jwks(url).get_signing_key_from_jwt(token).key


def supabase_user(token: str | None) -> str | None:
    """Student UUID from a valid Supabase Auth access token, or None. Cached per request."""
    if "supabase_user" in g:
        return g.supabase_user
    g.supabase_user = None
    url = current_app.config.get("SUPABASE_URL", "").rstrip("/")
    if not token or not url or token.count(".") != 2:
        return None
    try:
        key = _signing_key(url, token)
    except jwt.PyJWKClientConnectionError as exc:
        raise ApiError(OP_CODES["service_unavailable"],
                       "Sign-in could not be checked right now. Try again shortly.", 503) from exc
    except jwt.PyJWTError:
        return None
    try:
        # Asymmetric keys only: a symmetric (HS256) token would need the project's shared secret.
        claims = jwt.decode(token, key, algorithms=["ES256", "RS256"], audience="authenticated",
                            issuer=f"{url}/auth/v1",
                            options={"require": ["exp", "sub", "iss", "aud"]})
        g.supabase_user = str(UUID(claims["sub"]))
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(OP_CODES["unauthorized"], "Your sign-in has expired. Sign in again.",
                       401) from exc
    except (jwt.PyJWTError, ValueError):
        return None
    return g.supabase_user


def current_account(required: bool = True) -> Account | None:
    token = bearer_token()
    student_uuid, stub = None, False
    if token:
        for configured, uuid in current_app.config["AUTH_STUB_TOKENS"].items():
            if hmac.compare_digest(token.encode(), configured.encode()):
                student_uuid = uuid
                break
        stub = student_uuid is not None
        if student_uuid is None:
            student_uuid = supabase_user(token)
    if student_uuid is None:
        if required:
            raise ApiError(OP_CODES["unauthorized"], "A valid bearer token is required.", 401)
        return None
    return Account(student_uuid, student_uuid in current_app.config["AUTH_ADMIN_UUIDS"], stub)


def require_admin() -> Account:
    account = current_account()
    assert account is not None
    if not account.is_admin:
        raise ApiError(OP_CODES["forbidden"], "This action is limited to administrators.", 403)
    return account
