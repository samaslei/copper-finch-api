from __future__ import annotations

import os
from functools import wraps
from typing import Any, Callable

from flask import Flask, current_app, request
from werkzeug.exceptions import HTTPException

from logic.auth import authenticate_bearer_token
from logic.codes import OP_CODES
from logic.database import SupabaseStore
from logic.envelope import failure, success
from logic.errors import ApiError
from logic.proxy_guard import register_proxy_guard
from logic.resources import get_resource
from logic.settings import parse_allowed_origins, parse_stub_tokens

def create_app(
    test_config: dict[str, Any] | None = None,
    store: Any | None = None,
) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=1_000_000,
        CORS_ALLOWED_ORIGINS=parse_allowed_origins(
            os.environ.get("CORS_ALLOWED_ORIGINS", "")
        ),
        AUTH_STUB_TOKENS=parse_stub_tokens(
            os.environ.get("AUTH_STUB_TOKENS", "")
        ),
    )
    if test_config:
        app.config.update(test_config)
    if isinstance(app.config["CORS_ALLOWED_ORIGINS"], str):
        app.config["CORS_ALLOWED_ORIGINS"] = parse_allowed_origins(
            app.config["CORS_ALLOWED_ORIGINS"]
        )
    if isinstance(app.config["AUTH_STUB_TOKENS"], str):
        app.config["AUTH_STUB_TOKENS"] = parse_stub_tokens(
            app.config["AUTH_STUB_TOKENS"]
        )

    register_proxy_guard(app)

    app.extensions["copper_finch_store"] = (
        store if store is not None else SupabaseStore()
    )

    def authenticated(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            student_uuid = authenticate_bearer_token(
                request.headers.get("Authorization"),
                current_app.config["AUTH_STUB_TOKENS"],
            )
            if student_uuid is None:
                raise ApiError(
                    OP_CODES["unauthorized"],
                    "A valid bearer token is required.",
                    401,
                )
            request.environ["copper_finch.student_uuid"] = student_uuid
            return view(*args, **kwargs)

        return wrapped

    @app.before_request
    def options_envelope() -> Any:
        if request.method == "OPTIONS":
            return success({"status": "ok"}, "Preflight request accepted.")
        return None

    @app.after_request
    def cors_headers(response: Any) -> Any:
        origin = request.headers.get("Origin")
        allowed = current_app.config["CORS_ALLOWED_ORIGINS"]
        response.vary.add("Origin")
        if origin and origin in allowed:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = (
                "Authorization, Content-Type"
            )
            response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError) -> Any:
        if error.status_code >= 500:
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
        return failure(
            OP_CODES["internal_error"],
            "The request could not be completed.",
            500,
        )

    @app.get("/api/health")
    def health() -> Any:
        current_app.extensions["copper_finch_store"].ping()
        return success({"status": "ok", "database": "ok"}, "Service is healthy.")

    @app.get("/api/session")
    @authenticated
    def session() -> Any:
        return success(
            {
                "authenticated": True,
                "studentUuid": request.environ["copper_finch.student_uuid"],
                "stub": True,
            },
            "Session is valid.",
        )

    @app.get("/api/<resource_name>")
    def list_records(resource_name: str) -> Any:
        resource = get_resource(resource_name)
        if resource is None:
            raise ApiError(
                OP_CODES["not_found"], "The requested resource was not found.", 404
            )

        student_uuid = None
        if resource.owner_scoped:
            student_uuid = authenticate_bearer_token(
                request.headers.get("Authorization"),
                current_app.config["AUTH_STUB_TOKENS"],
            )
            if student_uuid is None:
                raise ApiError(
                    OP_CODES["unauthorized"],
                    "A valid bearer token is required.",
                    401,
                )

        limit = _query_integer("limit", default=50, minimum=1, maximum=100)
        offset = _query_integer("offset", default=0, minimum=0, maximum=10_000)
        archived_value = request.args.get("includeArchived", "false").lower()
        if archived_value not in {"true", "false"}:
            raise ApiError(
                OP_CODES["validation_error"],
                "includeArchived must be true or false.",
                400,
            )
        include_archived = archived_value == "true"

        rows, has_more = current_app.extensions["copper_finch_store"].list_records(
            resource,
            student_uuid,
            limit + 1,
            offset,
            include_archived,
        )
        items = rows[:limit]
        return success(
            {
                "items": items,
                "page": {
                    "limit": limit,
                    "offset": offset,
                    "hasMore": has_more or len(rows) > limit,
                },
            },
            "Records retrieved.",
        )

    @app.post("/api/<resource_name>/batch")
    @authenticated
    def batch_write(resource_name: str) -> Any:
        resource = get_resource(resource_name)
        if resource is None or not resource.writable:
            raise ApiError(
                OP_CODES["not_found"], "The requested resource was not found.", 404
            )

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) != {"items"}:
            raise ApiError(
                OP_CODES["validation_error"],
                "The request body must contain an items array.",
                400,
            )
        items = payload["items"]
        if not isinstance(items, list) or not items or len(items) > 100:
            raise ApiError(
                OP_CODES["validation_error"],
                "items must contain between 1 and 100 records.",
                400,
            )

        student_uuid = request.environ["copper_finch.student_uuid"]
        normalized_items = [
            _validate_item(resource, item, student_uuid) for item in items
        ]
        keys = [item[resource.key_column] for item in normalized_items]
        if len(set(keys)) != len(keys):
            raise ApiError(
                OP_CODES["validation_error"],
                "Each record in a batch must have a unique identifier.",
                400,
            )

        for item in normalized_items:
            if resource.owner_scoped:
                item["student_uuid"] = student_uuid
                item["created_by"] = student_uuid
        written = current_app.extensions["copper_finch_store"].batch_upsert(
            resource,
            student_uuid,
            normalized_items,
        )
        return success(
            {"items": written, "count": len(written)},
            "Batch saved.",
            status=200,
            op_code=OP_CODES["success"],
        )

    return app


def _query_integer(name: str, default: int, minimum: int, maximum: int) -> int:
    raw_value = request.args.get(name)
    if raw_value is None:
        return default
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ApiError(
            OP_CODES["validation_error"],
            f"{name} must be an integer.",
            400,
        ) from exc
    if value < minimum or value > maximum:
        raise ApiError(
            OP_CODES["validation_error"],
            f"{name} must be between {minimum} and {maximum}.",
            400,
        )
    return value


def _validate_item(resource: Any, item: Any, student_uuid: str) -> dict[str, Any]:
    from uuid import UUID

    if not isinstance(item, dict):
        raise ApiError(
            OP_CODES["validation_error"], "Each item must be an object.", 400
        )

    allowed_fields = resource.writable_fields
    permitted_fields = allowed_fields | {resource.key_column}
    unknown_fields = set(item) - permitted_fields - {
        "id",
        "created_by",
        "student_uuid",
    }
    if unknown_fields:
        raise ApiError(
            OP_CODES["validation_error"],
            "A record contains unsupported fields.",
            400,
        )

    normalized = {key: value for key, value in item.items() if key in permitted_fields}
    if resource.owner_scoped:
        normalized.pop("student_uuid", None)
        if resource.key_column == "student_uuid":
            normalized[resource.key_column] = student_uuid
    identifier = normalized.get(resource.key_column)
    if not isinstance(identifier, str):
        raise ApiError(
            OP_CODES["validation_error"],
            f"Each item must include a valid {resource.key_column}.",
            400,
        )
    try:
        normalized[resource.key_column] = str(UUID(identifier))
    except ValueError as exc:
        raise ApiError(
            OP_CODES["validation_error"],
            f"Each item must include a valid {resource.key_column}.",
            400,
        ) from exc
    return normalized


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
