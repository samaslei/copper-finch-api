"""Account: a student deletes their own account and every record they own."""

from typing import Any

from flask import Blueprint, request

from logic.access import current_account
from logic.codes import OP_CODES
from logic.context import store
from logic.envelope import success
from logic.errors import ApiError

blueprint = Blueprint("account", __name__)


@blueprint.post("/api/account/delete")
def delete_account() -> Any:
    owner = current_account().student_uuid
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirm") is not True:
        raise ApiError(OP_CODES["validation_error"],
                       'Send {"confirm": true} to delete the account.', 400)
    if not store().delete_user(owner):
        raise ApiError(OP_CODES["not_found"], "There is no account to delete.", 404)
    return success({"deleted": True}, "Your account and all of its data were deleted.")
