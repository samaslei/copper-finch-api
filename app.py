from __future__ import annotations

import os
from typing import Any

from flask import Flask, current_app, request
from werkzeug.exceptions import HTTPException

from features import register_features
from logic.access import current_account
from logic.codes import OP_CODES
from logic.database import SupabaseStore
from logic.envelope import failure, success
from logic.errors import ApiError
from logic.proxy_guard import register_proxy_guard
from logic.settings import parse_admin_uuids, parse_allowed_origins, parse_stub_tokens


def create_app(
    test_config: dict[str, Any] | None = None,
    store: Any | None = None,
) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=1_000_000,
        CORS_ALLOWED_ORIGINS=os.environ.get("CORS_ALLOWED_ORIGINS", ""),
        AUTH_STUB_TOKENS=os.environ.get("AUTH_STUB_TOKENS", ""),
        AUTH_ADMIN_UUIDS=os.environ.get("AUTH_ADMIN_UUIDS", ""),
        SUPABASE_URL=os.environ.get("SUPABASE_URL", ""),
    )
    if test_config:
        app.config.update(test_config)
    for name, parse in (
        ("CORS_ALLOWED_ORIGINS", parse_allowed_origins),
        ("AUTH_STUB_TOKENS", parse_stub_tokens),
        ("AUTH_ADMIN_UUIDS", parse_admin_uuids),
    ):
        if isinstance(app.config[name], str):
            app.config[name] = parse(app.config[name])

    register_proxy_guard(app)
    app.extensions["copper_finch_store"] = store if store is not None else SupabaseStore()

    @app.before_request
    def options_envelope() -> Any:
        if request.method == "OPTIONS":
            return success({"status": "ok"}, "Preflight request accepted.")
        return None

    @app.after_request
    def cors_headers(response: Any) -> Any:
        origin = request.headers.get("Origin")
        response.vary.add("Origin")
        if origin and origin in current_app.config["CORS_ALLOWED_ORIGINS"]:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError) -> Any:
        if error.status_code >= 500 or error.status_code == 422:
            current_app.logger.error("Data service error: %s", error.args[0])
        return failure(error.op_code, error.public_message, error.status_code)

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException) -> Any:
        status = error.code or 500
        if status == 404:
            code, message = OP_CODES["not_found"], "The requested resource was not found."
        elif status == 405:
            code, message = OP_CODES["method_not_allowed"], "The method is not allowed."
        elif status == 413:
            code, message = OP_CODES["payload_too_large"], "The request body is too large."
        else:
            code, message = OP_CODES["request_error"], "The request could not be completed."
        return failure(code, message, status)

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception) -> Any:
        current_app.logger.exception("Unhandled API exception")
        return failure(OP_CODES["internal_error"], "The request could not be completed.", 500)

    @app.get("/api/health")
    def health() -> Any:
        current_app.extensions["copper_finch_store"].ping()
        return success({"status": "ok", "database": "ok"}, "Service is healthy.")

    @app.get("/api/session")
    def session() -> Any:
        account = current_account()
        return success(
            {
                "authenticated": True,
                "studentUuid": account.student_uuid,
                "isAdmin": account.is_admin,
                "stub": account.stub,
            },
            "Session is valid.",
        )

    register_features(app)
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
