"""The table registry: one entry per synchronized table.

Each entry lists the columns the API returns, the columns a client may write, the parent
tables referenced by `*_uuid` columns, and who may read or write the table. Routes in
`features/records.py` and `features/sync.py` are generated from this registry, so adding
a table here exposes it with the same access rules everywhere.

Access levels:
  read  "owner"  — only rows whose owner column matches the signed-in account
        "public" — every row (reference data such as grading setups)
        "none"   — not readable through the API (insert-only tables)
  write "owner"  — the signed-in account writes its own rows
        "none"   — read-only through the API
        "insert" — insert-only (guests allowed), handled by a feature module
"""

from dataclasses import dataclass, field
from typing import Any, Callable

from logic.table_rules import check_class_time, check_work_item

# Columns the server owns. They are never accepted from a client.
SERVER_COLUMNS = frozenset({"id", "created_by", "student_uuid"})
TIMESTAMP_COLUMNS = ("created_at", "updated_at", "archived_at")


@dataclass(frozen=True)
class Parent:
    column: str
    table: str
    nullable: bool = False


@dataclass(frozen=True)
class TableSpec:
    name: str
    key: str
    data_columns: tuple[str, ...]
    read: str = "owner"
    write: str = "owner"
    owner_column: str | None = "student_uuid"
    parents: tuple[Parent, ...] = ()
    has_archives: bool = True
    server_only_columns: frozenset[str] = field(default_factory=frozenset)
    # Row rule checked on the row as it would be stored; raises a validation error.
    check: Callable[[dict[str, Any]], None] | None = None

    @property
    def owner_scoped(self) -> bool:
        return self.read == "owner"

    @property
    def returned_columns(self) -> tuple[str, ...]:
        """Every column the API returns. The surrogate `id` never leaves the server."""
        columns = [self.key]
        if self.owner_column and self.owner_column != self.key:
            columns.append(self.owner_column)
        columns.extend(self.data_columns)
        if self.owner_column:
            columns.append("created_by")
        columns.extend(
            c for c in TIMESTAMP_COLUMNS if c != "archived_at" or self.has_archives
        )
        return tuple(dict.fromkeys(columns))

    @property
    def writable_columns(self) -> frozenset[str]:
        """Columns a client may send in a push, besides the key."""
        columns = set(self.data_columns) | {"created_at", "updated_at"}
        if self.has_archives:
            columns.add("archived_at")
        return frozenset(columns - SERVER_COLUMNS - self.server_only_columns)

    @property
    def select(self) -> str:
        return ",".join(self.returned_columns)


TABLES: dict[str, TableSpec] = {
    spec.name: spec
    for spec in (
        TableSpec(
            "grading_setups",
            "setup_uuid",
            (
                "code", "name", "scale_min", "scale_max", "midterm_weight",
                "final_weight", "pass_grade", "drp_excluded_from_gwa",
                "inc_pending_in_gwa",
            ),
            read="public",
            write="none",
            owner_column=None,
        ),
        TableSpec(
            "grading_setup_grades",
            "grade_uuid",
            ("setup_uuid", "grade_value", "sort_rank"),
            read="public",
            write="none",
            owner_column=None,
            parents=(Parent("setup_uuid", "grading_setups"),),
        ),
        TableSpec(
            "student_profiles",
            "student_uuid",
            (
                "display_name", "timezone", "pomodoro_work_minutes",
                "pomodoro_break_minutes", "pomodoro_long_break_minutes",
            ),
        ),
        TableSpec(
            "terms",
            "term_uuid",
            ("setup_uuid", "name", "starts_on", "ends_on", "state", "is_current"),
            parents=(Parent("setup_uuid", "grading_setups"),),
        ),
        TableSpec(
            "subjects",
            "subject_uuid",
            ("term_uuid", "name", "code", "units", "position"),
            parents=(Parent("term_uuid", "terms"),),
        ),
        TableSpec(
            "subject_grades",
            "grade_uuid",
            (
                "subject_uuid", "grade_status", "midterm_grade", "final_grade",
                "midterm_weight", "final_weight", "inc_resolved_at",
                "inc_resolved_grade", "drp_at",
            ),
            parents=(Parent("subject_uuid", "subjects"),),
        ),
        TableSpec(
            "target_grade_plans",
            "plan_uuid",
            (
                "subject_uuid", "target_grade", "pass_grade", "current_grade",
                "required_grade", "result_state", "basis",
            ),
            parents=(Parent("subject_uuid", "subjects"),),
        ),
        TableSpec(
            "work_items",
            "work_uuid",
            (
                "subject_uuid", "item_type", "title", "description", "due_date",
                "due_at", "status", "completed_at", "end_date", "length_minutes",
            ),
            parents=(Parent("subject_uuid", "subjects", nullable=True),),
            check=check_work_item,
        ),
        TableSpec(
            "class_times",
            "class_uuid",
            (
                "subject_uuid", "days", "start_minute", "length_minutes", "room",
                "remind_minutes",
            ),
            parents=(Parent("subject_uuid", "subjects"),),
            check=check_class_time,
        ),
        TableSpec(
            "focus_sessions",
            "session_uuid",
            (
                "subject_uuid", "mode", "state", "current_phase", "work_seconds",
                "break_seconds", "target_seconds", "elapsed_seconds", "started_at",
                "paused_at", "ended_at",
            ),
            parents=(Parent("subject_uuid", "subjects", nullable=True),),
        ),
        TableSpec(
            "focus_session_intervals",
            "interval_uuid",
            ("session_uuid", "phase", "started_at", "ended_at", "elapsed_seconds"),
            parents=(Parent("session_uuid", "focus_sessions"),),
        ),
        TableSpec(
            "feedback_reports",
            "report_uuid",
            ("category", "title", "message", "contact_email", "status"),
            read="none",
            write="insert",
            has_archives=False,
            server_only_columns=frozenset({"status"}),
        ),
    )
}

# Tables a signed-in student pulls and pushes through /api/sync.
SYNC_TABLES = tuple(name for name, spec in TABLES.items() if spec.read != "none")


def get_table(name: str) -> TableSpec | None:
    return TABLES.get(name)


def public_row(spec: TableSpec, row: dict) -> dict:
    """Keep only the columns the API returns (drops the surrogate id)."""
    return {column: row[column] for column in spec.returned_columns if column in row}
