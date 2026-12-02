import json
from uuid import UUID
from urllib.parse import urlsplit


def parse_allowed_origins(value: str) -> frozenset[str]:
    origins = frozenset(origin.strip().rstrip("/") for origin in value.split(",") if origin.strip())
    for origin in origins:
        parsed = urlsplit(origin)
        if (
            origin == "*"
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("CORS_ALLOWED_ORIGINS must contain exact HTTP(S) origins.")
    return origins


def parse_stub_tokens(value: str) -> dict[str, str]:
    if not value.strip():
        return {}
    try:
        tokens = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("AUTH_STUB_TOKENS must be a JSON object.") from exc
    if not isinstance(tokens, dict):
        raise ValueError("AUTH_STUB_TOKENS must be a JSON object.")

    parsed: dict[str, str] = {}
    for token, student_uuid in tokens.items():
        if not isinstance(token, str) or not token.strip():
            raise ValueError("AUTH_STUB_TOKENS contains an invalid token.")
        if not isinstance(student_uuid, str):
            raise ValueError("AUTH_STUB_TOKENS values must be student UUIDs.")
        try:
            parsed[token] = str(UUID(student_uuid))
        except ValueError as exc:
            raise ValueError("AUTH_STUB_TOKENS values must be student UUIDs.") from exc
    return parsed


def parse_admin_uuids(value: str) -> frozenset[str]:
    """Comma-separated student UUIDs allowed to use admin-only routes."""
    admins = set()
    for item in value.split(","):
        if item.strip():
            try:
                admins.add(str(UUID(item.strip())))
            except ValueError as exc:
                raise ValueError("AUTH_ADMIN_UUIDS must contain UUIDs.") from exc
    return frozenset(admins)
