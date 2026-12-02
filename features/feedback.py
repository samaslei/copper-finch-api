"""Feedback and bug reports. Guests may send; the API never returns stored reports."""

from typing import Any

from flask import Blueprint

from logic.access import current_account
from logic.context import store
from logic.envelope import success
from logic.registry import TABLES
from logic.validation import invalid, iso, json_object, now, parse_uuid

blueprint = Blueprint("feedback", __name__)

LIMITS = {"title": 200, "message": 2000, "contact_email": 254}


def _text(body: dict, name: str, required: bool) -> str | None:
    value = body.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise invalid(f"{name} is required.")
        return None
    if not isinstance(value, str) or len(value) > LIMITS[name]:
        raise invalid(f"{name} must be text of at most {LIMITS[name]} characters.")
    return value.strip()


@blueprint.post("/api/feedback")
def send_feedback() -> Any:
    account = current_account(required=False)
    body = json_object({"report_uuid", "category", "title", "message", "contact_email"})
    if body.get("category") not in {"feedback", "bug"}:
        raise invalid("category must be feedback or bug.")
    email = _text(body, "contact_email", required=False)
    if email is not None and "@" not in email:
        raise invalid("contact_email must be an email address.")
    stamp = iso(now())
    row = {
        "report_uuid": parse_uuid(body.get("report_uuid"), "report_uuid"),
        "category": body["category"],
        "title": _text(body, "title", required=True),
        "message": _text(body, "message", required=True),
        "contact_email": email,
        "student_uuid": account.student_uuid if account else None,
        "created_by": account.student_uuid if account else None,
        "created_at": stamp,
        "updated_at": stamp,
    }
    saved = store().insert(TABLES["feedback_reports"], [row], ignore_duplicates=True)
    message = (
        "Thank you, your report was received." if saved else "This report was already received."
    )
    return success({"reportUuid": row["report_uuid"], "received": True}, message)
