"""Synchronization routes: scoped pull, push, counts, and admin-only full sync."""

from typing import Any

from flask import Blueprint

from logic import sync as rules
from logic.access import current_account, require_admin
from logic.codes import OP_CODES
from logic.context import store
from logic.envelope import success
from logic.errors import ApiError
from logic.registry import TABLES, get_table
from logic.validation import json_object, query_int
from flask import request

blueprint = Blueprint("sync", __name__)


def _sync_table(name: str):
    spec = get_table(name)
    if spec is None or spec.read == "none":
        raise ApiError(OP_CODES["not_found"], "The requested resource was not found.", 404)
    return spec


@blueprint.get("/api/sync/counts")
def counts() -> Any:
    account = current_account()
    return success({"tables": rules.counts(store(), account)}, "Row counts retrieved.")


@blueprint.get("/api/sync/<table>")
def pull(table: str) -> Any:
    spec = _sync_table(table)
    owner = None
    if spec.owner_scoped:
        owner = current_account().student_uuid
    data = rules.pull(
        store(),
        spec,
        owner,
        request.args.get("since"),
        request.args.get("after"),
        query_int("limit", rules.MAX_PULL_ROWS, 1, rules.MAX_PULL_ROWS),
    )
    return success(data, "Changes retrieved.")


@blueprint.post("/api/sync/<table>")
def push(table: str) -> Any:
    spec = _sync_table(table)
    account = current_account()
    body = json_object({"rows"})
    data = rules.push(store(), spec, account, body.get("rows"))
    op_code, message = rules.push_feedback(data["summary"])
    return success(data, message, op_code=op_code)


@blueprint.get("/api/admin/sync/<table>")
def admin_pull(table: str) -> Any:
    require_admin()
    spec = TABLES.get(table)
    if spec is None:
        raise ApiError(OP_CODES["not_found"], "The requested resource was not found.", 404)
    data = rules.pull(
        store(),
        spec,
        None,
        request.args.get("since"),
        request.args.get("after"),
        query_int("limit", rules.MAX_PULL_ROWS, 1, rules.MAX_PULL_ROWS),
    )
    return success(data, "Changes retrieved.")
