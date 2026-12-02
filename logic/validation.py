"""Parsing and validation shared by every feature module."""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from flask import request

from logic.codes import OP_CODES
from logic.errors import ApiError


def invalid(message: str) -> ApiError:
    return ApiError(OP_CODES["validation_error"], message, 400)


def parse_uuid(value: Any, name: str = "id") -> str:
    if not isinstance(value, str):
        raise invalid(f"{name} must be a UUID.")
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise invalid(f"{name} must be a UUID.") from exc


def parse_timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise invalid(f"{name} must be an ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise invalid(f"{name} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def now() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return now().date()


def parse_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise invalid(f"{name} must be a number.")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise invalid(f"{name} must be a number.") from exc
    if not number.is_finite():
        raise invalid(f"{name} must be a number.")
    return number


def query_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise invalid(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise invalid(f"{name} must be between {minimum} and {maximum}.")
    return value


def query_bool(name: str, default: bool = False) -> bool:
    raw = request.args.get(name)
    if raw is None:
        return default
    if raw.lower() not in {"true", "false"}:
        raise invalid(f"{name} must be true or false.")
    return raw.lower() == "true"


def json_object(allowed_keys: set[str] | None = None) -> dict[str, Any]:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise invalid("The request body must be a JSON object.")
    if allowed_keys is not None and set(body) - allowed_keys:
        raise invalid("The request body contains unsupported fields.")
    return body
