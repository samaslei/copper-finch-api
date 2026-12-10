"""Shared-key handshake between the web front-end proxy and this API.

The web proxy sends X-Copper-Finch-Web-Proxy-Key on every request; this API refuses
web-only routes without it. It stamps X-Copper-Finch-Api-Proxy-Key only on responses
to requests that carried the web key, so only the proxy learns it and can confirm it
is talking to the real back-end.

Requests without the web key (the Android app) pass only with a valid Supabase Auth
access token; they never receive the API key.
"""

import hmac
import os
from typing import Any

from flask import Flask, current_app, g, request

from logic.access import bearer_token, supabase_user
from logic.codes import OP_CODES
from logic.envelope import failure
from logic.errors import ApiError

WEB_KEY_HEADER = "X-Copper-Finch-Web-Proxy-Key"
API_KEY_HEADER = "X-Copper-Finch-Api-Proxy-Key"
# Routes reachable without the web key (everything else is web-only for now).
OPEN_PATHS = frozenset({"/api/health"})


def register_proxy_guard(app: Flask) -> None:
    app.config.setdefault(
        "COPPER_FINCH_WEB_PROXY_KEY", os.environ.get("COPPER_FINCH_WEB_PROXY_KEY", "")
    )
    app.config.setdefault(
        "COPPER_FINCH_API_PROXY_KEY", os.environ.get("COPPER_FINCH_API_PROXY_KEY", "")
    )
    app.config.setdefault("ON_VERCEL", bool(os.environ.get("VERCEL_ENV")))

    @app.before_request
    def require_web_proxy_key() -> Any:
        g.from_web_proxy = _from_web_proxy()
        if request.method == "OPTIONS" or request.path in OPEN_PATHS:
            return None
        if g.from_web_proxy:
            return None
        try:
            if supabase_user(bearer_token()):
                return None
        except ApiError as error:  # expired token (401) or keys unreachable (503)
            return failure(error.op_code, error.public_message, error.status_code)
        return _refused()

    @app.after_request
    def add_api_proxy_key(response: Any) -> Any:
        # Only the web proxy may learn the API key. Sending it to direct callers (or on
        # refusals) would let anyone copy it and impersonate this back-end to the proxy.
        api_key = current_app.config["COPPER_FINCH_API_PROXY_KEY"]
        verified = g.get("from_web_proxy")
        if verified is None:
            verified = _from_web_proxy()
        if api_key and verified:
            response.headers[API_KEY_HEADER] = api_key
        return response


def _from_web_proxy() -> bool:
    """True when the request carries the right web key (or no key is configured locally)."""
    expected = current_app.config["COPPER_FINCH_WEB_PROXY_KEY"]
    if not expected:
        # Unset key: closed on Vercel, open for local development.
        return not current_app.config["ON_VERCEL"]
    supplied = request.headers.get(WEB_KEY_HEADER, "")
    return hmac.compare_digest(supplied.encode(), expected.encode())


def _refused() -> Any:
    # 403, not 401: the web app must not treat this as a sign-in failure.
    return failure(
        OP_CODES["forbidden"],
        "This request must come through the Copper Finch website.",
        403,
    )
