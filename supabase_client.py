"""The single entry point for every Supabase database call.

`get_supabase()` returns a cached client per (URL, key). `run_read()` and `run_write()`
send a PostgREST query through a shared gate that allows six requests at a time over
HTTP/1.1. A read whose connection drops is retried once; a write is never retried.
"""

from __future__ import annotations

import base64
import json
import os
import threading
from typing import Any

import httpx
from dotenv import load_dotenv
from supabase import Client, create_client
from supabase.lib.client_options import SyncClientOptions

from logic.codes import OP_CODES
from logic.errors import ApiError

load_dotenv()

MAX_CONCURRENT_REQUESTS = 6
GATE_WAIT_SECONDS = 4.0
REQUEST_TIMEOUT = httpx.Timeout(4.0, connect=2.0)
DROPPED_CONNECTION_ERRORS = (httpx.NetworkError, httpx.RemoteProtocolError)

_gate = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
_clients: dict[tuple[str, str], Client] = {}
_clients_lock = threading.Lock()


class SupabaseConfigError(ApiError):
    """Raised when the Supabase variables are missing or the key is not allowed."""

    def __init__(self, detail: str) -> None:
        super().__init__(
            OP_CODES["service_unavailable"],
            "The data service is not configured.",
            503,
        )
        self.args = (detail,)


class SupabaseUnavailableError(ApiError):
    """Raised when Supabase cannot be reached or rejects a request."""

    def __init__(self, detail: str = "Supabase request failed.") -> None:
        super().__init__(
            OP_CODES["service_unavailable"],
            "The data service is temporarily unavailable.",
            503,
        )
        self.args = (detail,)


def get_supabase(require_server_key: bool = False) -> Client:
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_KEY", "").strip()
    if not url:
        raise SupabaseConfigError("SUPABASE_URL is not set.")
    if not key:
        raise SupabaseConfigError("SUPABASE_KEY is not set.")
    if require_server_key and not is_server_key(key):
        raise SupabaseConfigError(
            "SUPABASE_KEY must be a secret or service_role key, not a publishable key."
        )

    cache_key = (url, key)
    with _clients_lock:
        client = _clients.get(cache_key)
        if client is None:
            options = SyncClientOptions(
                httpx_client=_build_http_client(),
                postgrest_client_retry=False,
                auto_refresh_token=False,
                persist_session=False,
            )
            client = create_client(url, key, options=options)
            _clients[cache_key] = client
        return client


def is_server_key(key: str) -> bool:
    if key.startswith("sb_secret_"):
        return True
    if key.startswith("sb_publishable_"):
        return False
    return _jwt_role(key) == "service_role"


def run_read(query: Any) -> Any:
    """Execute a read query; retry once if the connection dropped."""
    with _gated():
        try:
            return _execute(query)
        except DROPPED_CONNECTION_ERRORS:
            pass
        try:
            return _execute(query)
        except DROPPED_CONNECTION_ERRORS as exc:
            raise SupabaseUnavailableError(str(exc)) from exc


def run_write(query: Any) -> Any:
    """Execute a write query exactly once."""
    with _gated():
        try:
            return _execute(query)
        except DROPPED_CONNECTION_ERRORS as exc:
            raise SupabaseUnavailableError(str(exc)) from exc


def delete_auth_user(student_uuid: str) -> bool:
    """Hard-delete a Supabase Auth user; False when there is no such user.

    The schema's on_auth_user_deleted trigger and the student_profiles cascade remove the
    student's rows in the same transaction. Never retried: a timeout may still have deleted.
    """
    from supabase_auth.errors import AuthApiError

    client = get_supabase(require_server_key=True)
    with _gated():
        try:
            client.auth.admin.delete_user(student_uuid)
        except AuthApiError as exc:
            if exc.status == 404:
                return False
            raise SupabaseUnavailableError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise SupabaseUnavailableError(str(exc)) from exc
    return True


def reset_clients() -> None:
    """Close and forget cached clients (used by tests)."""
    with _clients_lock:
        for client in _clients.values():
            http_client = client.options.httpx_client
            if http_client is not None:
                http_client.close()
        _clients.clear()


def _build_http_client() -> httpx.Client:
    return httpx.Client(
        http1=True,
        http2=False,
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
        limits=httpx.Limits(
            max_connections=MAX_CONCURRENT_REQUESTS,
            max_keepalive_connections=MAX_CONCURRENT_REQUESTS,
        ),
    )


class DataRuleError(ApiError):
    """Raised when Postgres rejects a row (check, unique, or bad-value error)."""

    def __init__(self, detail: str) -> None:
        super().__init__(
            OP_CODES["validation_error"],
            "A record breaks a data rule and was not saved.",
            422,
        )
        self.args = (detail,)


def _execute(query: Any) -> Any:
    from postgrest.exceptions import APIError as PostgrestError

    try:
        return query.execute()
    except DROPPED_CONNECTION_ERRORS:
        raise
    except PostgrestError as exc:
        # SQLSTATE class 22 (data exception) and 23 (integrity constraint) are the
        # caller's fault; everything else means the data service failed.
        code = str(getattr(exc, "code", "") or "")
        if code[:2] in {"22", "23"}:
            raise DataRuleError(str(exc)) from exc
        raise SupabaseUnavailableError(str(exc)) from exc
    except httpx.HTTPError as exc:
        raise SupabaseUnavailableError(str(exc)) from exc


class _gated:
    def __enter__(self) -> None:
        if not _gate.acquire(timeout=GATE_WAIT_SECONDS):
            raise SupabaseUnavailableError("Database gate is busy.")

    def __exit__(self, *exc_info: Any) -> None:
        _gate.release()


def _jwt_role(key: str) -> str | None:
    parts = key.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    role = claims.get("role") if isinstance(claims, dict) else None
    return role if isinstance(role, str) else None
