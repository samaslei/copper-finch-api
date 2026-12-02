"""Who is calling: resolves the bearer token on every request, server side."""

import hmac
from dataclasses import dataclass

from flask import current_app, request

from logic.codes import OP_CODES
from logic.errors import ApiError


@dataclass(frozen=True)
class Account:
    student_uuid: str
    is_admin: bool


def current_account(required: bool = True) -> Account | None:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    student_uuid = None
    if scheme.lower() == "bearer" and token:
        for configured, uuid in current_app.config["AUTH_STUB_TOKENS"].items():
            if hmac.compare_digest(token.encode(), configured.encode()):
                student_uuid = uuid
                break
    if student_uuid is None:
        if required:
            raise ApiError(OP_CODES["unauthorized"], "A valid bearer token is required.", 401)
        return None
    return Account(student_uuid, student_uuid in current_app.config["AUTH_ADMIN_UUIDS"])


def require_admin() -> Account:
    account = current_account()
    assert account is not None
    if not account.is_admin:
        raise ApiError(OP_CODES["forbidden"], "This action is limited to administrators.", 403)
    return account
