from dataclasses import dataclass
from typing import FrozenSet


@dataclass(frozen=True)
class Resource:
    name: str
    table: str
    key_column: str
    writable_fields: FrozenSet[str]
    owner_scoped: bool = True
    writable: bool = True
    has_archives: bool = True


RESOURCES = {
    "student_profiles": Resource(
        "student_profiles",
        "student_profiles",
        "student_uuid",
        frozenset(
            {
                "display_name",
                "timezone",
                "pomodoro_work_minutes",
                "pomodoro_break_minutes",
                "pomodoro_long_break_minutes",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "grading_setups": Resource(
        "grading_setups",
        "grading_setups",
        "setup_uuid",
        frozenset(),
        owner_scoped=False,
        writable=False,
    ),
    "grading_setup_grades": Resource(
        "grading_setup_grades",
        "grading_setup_grades",
        "grade_uuid",
        frozenset(),
        owner_scoped=False,
        writable=False,
    ),
    "terms": Resource(
        "terms",
        "terms",
        "term_uuid",
        frozenset(
            {
                "setup_uuid",
                "name",
                "starts_on",
                "ends_on",
                "state",
                "is_current",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "subjects": Resource(
        "subjects",
        "subjects",
        "subject_uuid",
        frozenset(
            {
                "term_uuid",
                "name",
                "code",
                "units",
                "position",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "subject_grades": Resource(
        "subject_grades",
        "subject_grades",
        "grade_uuid",
        frozenset(
            {
                "subject_uuid",
                "grade_status",
                "midterm_grade",
                "final_grade",
                "midterm_weight",
                "final_weight",
                "inc_resolved_at",
                "inc_resolved_grade",
                "drp_at",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "target_grade_plans": Resource(
        "target_grade_plans",
        "target_grade_plans",
        "plan_uuid",
        frozenset(
            {
                "subject_uuid",
                "target_grade",
                "pass_grade",
                "current_grade",
                "required_grade",
                "result_state",
                "basis",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "work_items": Resource(
        "work_items",
        "work_items",
        "work_uuid",
        frozenset(
            {
                "subject_uuid",
                "item_type",
                "title",
                "description",
                "due_date",
                "due_at",
                "status",
                "completed_at",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "focus_sessions": Resource(
        "focus_sessions",
        "focus_sessions",
        "session_uuid",
        frozenset(
            {
                "subject_uuid",
                "mode",
                "state",
                "current_phase",
                "work_seconds",
                "break_seconds",
                "target_seconds",
                "elapsed_seconds",
                "started_at",
                "paused_at",
                "ended_at",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "focus_session_intervals": Resource(
        "focus_session_intervals",
        "focus_session_intervals",
        "interval_uuid",
        frozenset(
            {
                "session_uuid",
                "phase",
                "started_at",
                "ended_at",
                "elapsed_seconds",
                "created_at",
                "updated_at",
                "archived_at",
            }
        ),
    ),
    "feedback_reports": Resource(
        "feedback_reports",
        "feedback_reports",
        "report_uuid",
        frozenset(
            {
                "category",
                "title",
                "message",
                "contact_email",
                "created_at",
                "updated_at",
            }
        ),
        has_archives=False,
    ),
}


def get_resource(name: str) -> Resource | None:
    return RESOURCES.get(name)
