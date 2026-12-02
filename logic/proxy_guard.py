"""Shared-key handshake between the web front-end proxy and this API.

The web proxy sends X-Copper-Finch-Web-Proxy-Key on every request; this API refuses
web-only routes without it and stamps X-Copper-Finch-Api-Proxy-Key on every response
so the proxy can confirm it is talking to the real back-end.
"""

import hmac
import os
from typing import Any

from flask import Flask, current_app, request

from logic.codes import OP_CODES
from logic.envelope import failure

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
        if request.method == "OPTIONS" or request.path in OPEN_PATHS:
            return None
        expected = current_app.config["COPPER_FINCH_WEB_PROXY_KEY"]
        if not expected:
            if current_app.config["ON_VERCEL"]:
                return _refused()
            return None  # Local development without a key stays open.
        supplied = request.headers.get(WEB_KEY_HEADER, "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            return _refused()
        return None

    @app.after_request
    def add_api_proxy_key(response: Any) -> Any:
        api_key = current_app.config["COPPER_FINCH_API_PROXY_KEY"]
        if api_key:
            response.headers[API_KEY_HEADER] = api_key
        return response


def _refused() -> Any:
    # 403, not 401: the web app must not treat this as a sign-in failure.
    return failure(
        OP_CODES["forbidden"],
        "This request must come through the Copper Finch website.",
        403,
    )
