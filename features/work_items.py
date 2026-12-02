"""Work items: complete a task or deadline anytime; an exam or quiz only once it is due."""

from datetime import date
from typing import Any

from flask import Blueprint

from features.grades import not_found
from logic.access import current_account
from logic.codes import OP_CODES
from logic.context import store
from logic.envelope import success
from logic.errors import ApiError
from logic.registry import TABLES, public_row
from logic.validation import iso, now, parse_timestamp, parse_uuid

blueprint = Blueprint("work_items", __name__)


def event_has_started(item: dict) -> bool:
    moment = now()
    if item.get("due_at"):
        return parse_timestamp(item["due_at"], "due_at") <= moment
    # Date-only events compare in UTC, matching the database check constraint.
    return date.fromisoformat(item["due_date"]) <= moment.date()


@blueprint.post("/api/work_items/<work_uuid>/complete")
def complete(work_uuid: str) -> Any:
    owner = current_account().student_uuid
    spec = TABLES["work_items"]
    key = parse_uuid(work_uuid, "work_uuid")
    rows = store().select(spec, owner=owner, eq={"work_uuid": key}, live_only=True, limit=1)
    if not rows:
        raise not_found("work item")
    item = rows[0]
    if item["status"] == "completed":
        return success(public_row(spec, item), "Already completed.")
    if item["status"] == "cancelled":
        raise ApiError(OP_CODES["invalid_state"], "A cancelled item cannot be completed.", 409)
    if item["item_type"] in {"exam", "quiz"} and not event_has_started(item):
        raise ApiError(
            OP_CODES["event_not_due"],
            "An exam or quiz can be marked done only after its scheduled time.",
            409,
        )
    stamp = iso(now())
    updated = store().update(
        spec, owner=owner, eq={"work_uuid": key, "status": item["status"]},
        changes={"status": "completed", "completed_at": stamp, "updated_at": stamp},
    )
    if not updated:
        raise ApiError(OP_CODES["conflict"], "The item changed; reload and try again.", 409)
    return success(public_row(spec, updated[0]), "Item completed.")
