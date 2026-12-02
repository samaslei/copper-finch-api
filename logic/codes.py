"""Operation-code registry. Every response's feedback.opCode comes from here."""

OP_CODES = {
    # Success
    "success": "SUCCESS",
    "partial_success": "PARTIAL_SUCCESS",
    # Request problems
    "validation_error": "VALIDATION_ERROR",
    "unauthorized": "UNAUTHORIZED",
    "forbidden": "FORBIDDEN",
    "not_found": "NOT_FOUND",
    "method_not_allowed": "METHOD_NOT_ALLOWED",
    "payload_too_large": "PAYLOAD_TOO_LARGE",
    "conflict": "CONFLICT",
    "request_error": "REQUEST_ERROR",
    # Business rules
    "event_not_due": "EVENT_NOT_DUE",
    "invalid_state": "INVALID_STATE",
    "inc_already_resolved": "INC_ALREADY_RESOLVED",
    # Server problems
    "service_unavailable": "SERVICE_UNAVAILABLE",
    "internal_error": "INTERNAL_ERROR",
}

# Per-row outcomes reported by POST /api/sync/<table>.
ROW_STATUSES = (
    "applied",    # inserted or updated
    "unchanged",  # stored row is the same age or newer (also covers repeats); stored row returned
    "orphan",     # a parent row has not arrived yet; skipped, retry on a later push
    "forbidden",  # the uuid belongs to another account
    "invalid",    # the row failed validation
)
