"""Target planner: the final-term grade needed to pass or reach a chosen target."""

from typing import Any

from flask import Blueprint, request

from features.grades import latest_grade_rows, load_setups, not_found
from logic import grading
from logic.access import current_account
from logic.codes import OP_CODES
from logic.context import store
from logic.envelope import success
from logic.errors import ApiError
from logic.registry import TABLES
from logic.validation import parse_decimal, parse_uuid

blueprint = Blueprint("targets", __name__)


@blueprint.get("/api/subjects/<subject_uuid>/target")
def target(subject_uuid: str) -> Any:
    owner = current_account().student_uuid
    key = parse_uuid(subject_uuid, "subject_uuid")
    subjects = store().select(
        TABLES["subjects"], owner=owner, eq={"subject_uuid": key}, live_only=True, limit=1
    )
    if not subjects:
        raise not_found("subject")
    subject = subjects[0]
    terms = store().select(
        TABLES["terms"], owner=owner, eq={"term_uuid": subject["term_uuid"]}, live_only=True, limit=1
    )
    setups = load_setups({terms[0]["setup_uuid"]}) if terms else {}
    setup = setups.get(terms[0]["setup_uuid"]) if terms else None
    if setup is None:
        raise ApiError(
            OP_CODES["invalid_state"], "The subject's term or grading setup is not available.", 409
        )

    raw_target = request.args.get("target")
    target_grade = parse_decimal(raw_target, "target") if raw_target is not None else None
    if target_grade is not None and (
        target_grade not in setup.supported or target_grade > setup.pass_grade
    ):
        raise ApiError(
            OP_CODES["validation_error"], "target must be a supported passing grade.", 400
        )

    grade_rows = store().select(
        TABLES["subject_grades"], owner=owner, eq={"subject_uuid": key}, live_only=True, limit=10
    )
    grade_row = latest_grade_rows(grade_rows).get(key)
    status = grade_row["grade_status"] if grade_row else None
    if status in {"drp", "inc", "completed"}:
        raise ApiError(
            OP_CODES["invalid_state"], "A target applies only to a subject still in progress.", 409
        )
    midterm = grading.dec(grade_row.get("midterm_grade")) if grade_row else None
    midterm_weight, final_weight = grading.weights_for(grade_row, setup)

    data = {
        "subjectUuid": key,
        "midtermGrade": grading.text(midterm),
        "weights": {"midterm": str(midterm_weight), "final": str(final_weight)},
        "formula": "required_final = (target - midterm * midterm_weight) / final_weight",
        "toPass": grading.required_final(
            midterm, midterm_weight, final_weight, setup.pass_grade, setup
        ),
        "target": None,
        "toTarget": None,
        "basis": setup.basis(),
        "estimate": True,
    }
    if target_grade is not None:
        data["target"] = grading.text(target_grade)
        data["toTarget"] = grading.required_final(
            midterm, midterm_weight, final_weight, target_grade, setup
        )
    return success(data, "Target calculated.")
