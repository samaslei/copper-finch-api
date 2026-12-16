"""Per-table row rules, checked in a sync push before a row is written.

Each rule gets the row as it would be stored (a partial push merged with the stored copy)
and raises a validation error for a row that breaks it, so the push reports that row as
`invalid` instead of the whole batch failing on a database check. The database has the
same rules as check constraints (copper-finch-specs Design/db-schema/v1.0.3.sql).
"""

from datetime import date, timedelta, timezone
from typing import Any

from logic.validation import invalid, parse_timestamp

MINUTES_PER_DAY = 1440


def _int_or_none(row: dict[str, Any], column: str, low: int, high: int) -> int | None:
    value = row.get(column)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise invalid(f"{column} must be a whole number from {low} to {high}.")
    return value


def _date(value: Any, column: str) -> date:
    if not isinstance(value, str):
        raise invalid(f"{column} must be a date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise invalid(f"{column} must be a date (YYYY-MM-DD).") from exc


def check_work_item(row: dict[str, Any]) -> None:
    """end_date: tasks and deadlines, after the due day. length_minutes: timed tasks."""
    item_type = row.get("item_type")

    if row.get("end_date") is not None:
        end_date = _date(row["end_date"], "end_date")
        if item_type not in {"task", "deadline"}:
            raise invalid("end_date is only for tasks and deadlines.")
        if row.get("due_date") is not None and end_date <= _date(row["due_date"], "due_date"):
            raise invalid("end_date must be after the due day.")
        if row.get("due_at") is not None:
            # The server can't know the device's time zone, so it compares with the
            # earliest day due_at falls on anywhere (UTC-12), like the database check.
            due_at = parse_timestamp(row["due_at"], "due_at")
            earliest_day = (due_at.astimezone(timezone.utc) - timedelta(hours=12)).date()
            if end_date <= earliest_day:
                raise invalid("end_date must be after the due day.")

    if _int_or_none(row, "length_minutes", 1, MINUTES_PER_DAY) is not None:
        if item_type != "task" or row.get("due_at") is None:
            raise invalid("length_minutes is only for tasks with a due time.")


def check_class_time(row: dict[str, Any]) -> None:
    """A weekly class: ISO weekdays, local start minute and length, optional room and reminder."""
    if row.get("subject_uuid") is None:
        raise invalid("subject_uuid is required.")

    days = row.get("days")
    if (
        not isinstance(days, list)
        or not days
        or any(isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 7 for d in days)
        or len(set(days)) != len(days)
    ):
        raise invalid("days must list weekdays 1 (Monday) to 7 (Sunday), at least one, no repeats.")

    start = _int_or_none(row, "start_minute", 0, MINUTES_PER_DAY - 1)
    length = _int_or_none(row, "length_minutes", 15, MINUTES_PER_DAY)
    if start is None:
        raise invalid("start_minute is required.")
    if length is None:
        raise invalid("length_minutes is required.")
    if start + length > MINUTES_PER_DAY:
        raise invalid("A class must end by midnight.")

    room = row.get("room")
    if room is not None and (not isinstance(room, str) or len(room) > 80):
        raise invalid("room must be text of at most 80 characters.")

    _int_or_none(row, "remind_minutes", 0, 120)
