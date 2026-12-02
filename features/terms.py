"""Terms: mark one term as the student's current term."""

from typing import Any

from flask import Blueprint

from features.grades import owned_term
from logic.access import current_account
from logic.context import store
from logic.envelope import success
from logic.registry import TABLES, public_row
from logic.validation import iso, now, parse_uuid

blueprint = Blueprint("terms", __name__)


@blueprint.post("/api/terms/<term_uuid>/set-current")
def set_current(term_uuid: str) -> Any:
    owner = current_account().student_uuid
    spec = TABLES["terms"]
    term = owned_term(parse_uuid(term_uuid, "term_uuid"), owner)
    if term["is_current"]:
        return success(public_row(spec, term), "Term is already current.")
    stamp = iso(now())
    # Clear the old current term first: a unique index allows one current term per student.
    store().update(
        spec, owner=owner, eq={"is_current": True},
        changes={"is_current": False, "updated_at": stamp},
    )
    updated = store().update(
        spec, owner=owner, eq={"term_uuid": term["term_uuid"]},
        changes={"is_current": True, "updated_at": stamp},
    )
    return success(public_row(spec, updated[0]), "Current term updated.")
