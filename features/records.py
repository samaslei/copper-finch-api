"""Generated read routes for every readable table in the registry."""

from typing import Any

from flask import Blueprint

from logic.access import current_account
from logic.codes import OP_CODES
from logic.context import store
from logic.envelope import success
from logic.errors import ApiError
from logic.registry import TableSpec, get_table, public_row
from logic.validation import parse_uuid, query_bool, query_int

blueprint = Blueprint("records", __name__)


def readable_table(name: str) -> tuple[TableSpec, str | None]:
    """The table spec and the owner filter for this request, checked on the server."""
    spec = get_table(name)
    if spec is None or spec.read == "none":
        raise ApiError(OP_CODES["not_found"], "The requested resource was not found.", 404)
    if spec.read == "public":
        return spec, None
    account = current_account()
    return spec, account.student_uuid


@blueprint.get("/api/<table>")
def list_rows(table: str) -> Any:
    spec, owner = readable_table(table)
    limit = query_int("limit", 50, 1, 100)
    offset = query_int("offset", 0, 0, 10_000)
    include_archived = query_bool("includeArchived")
    rows = store().select(
        spec, owner=owner, live_only=not include_archived, limit=limit + 1, offset=offset
    )
    return success(
        {
            "items": [public_row(spec, r) for r in rows[:limit]],
            "page": {"limit": limit, "offset": offset, "hasMore": len(rows) > limit},
        },
        "Records retrieved.",
    )


@blueprint.get("/api/<table>/<row_uuid>")
def get_row(table: str, row_uuid: str) -> Any:
    spec, owner = readable_table(table)
    key = parse_uuid(row_uuid, spec.key)
    rows = store().select(spec, owner=owner, eq={spec.key: key}, limit=1)
    if not rows:
        raise ApiError(OP_CODES["not_found"], "The record was not found.", 404)
    return success(public_row(spec, rows[0]), "Record retrieved.")
