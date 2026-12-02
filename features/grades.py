"""Grades: term summary with subject standing and GWA, cumulative GWA, INC resolution."""

from typing import Any

from flask import Blueprint

from logic import grading
from logic.access import current_account
from logic.codes import OP_CODES
from logic.context import store
from logic.database import MAX_CALCULATION_ROWS
from logic.envelope import success
from logic.errors import ApiError
from logic.registry import TABLES, public_row
from logic.validation import iso, json_object, now, parse_decimal, parse_uuid

blueprint = Blueprint("grades", __name__)


def not_found(what: str = "record") -> ApiError:
    return ApiError(OP_CODES["not_found"], f"The {what} was not found.", 404)


def load_setups(setup_uuids: set[str]) -> dict[str, grading.Setup]:
    if not setup_uuids:
        return {}
    setups = store().select(
        TABLES["grading_setups"], in_={"setup_uuid": sorted(setup_uuids)}, limit=len(setup_uuids)
    )
    grade_rows = store().select(
        TABLES["grading_setup_grades"],
        in_={"setup_uuid": sorted(setup_uuids)},
        live_only=True,
        limit=MAX_CALCULATION_ROWS,
    )
    return {
        s["setup_uuid"]: grading.Setup.from_rows(
            s, [g for g in grade_rows if g["setup_uuid"] == s["setup_uuid"]]
        )
        for s in setups
    }


def owned_term(term_uuid: str, owner: str) -> dict:
    rows = store().select(
        TABLES["terms"], owner=owner, eq={"term_uuid": term_uuid}, live_only=True, limit=1
    )
    if not rows:
        raise not_found("term")
    return rows[0]


def latest_grade_rows(rows: list[dict]) -> dict[str, dict]:
    """One live grade row per subject (the newest if several exist)."""
    by_subject: dict[str, dict] = {}
    for row in sorted(rows, key=lambda r: r["updated_at"]):
        by_subject[row["subject_uuid"]] = row
    return by_subject


def standings_for(subjects: list[dict], grade_rows: list[dict], setups: dict, terms: dict) -> list[dict]:
    by_subject = latest_grade_rows(grade_rows)
    result = []
    for subject in sorted(subjects, key=lambda s: (s.get("position") or 0, s.get("name") or "")):
        term = terms.get(subject["term_uuid"])
        setup = setups.get(term["setup_uuid"]) if term else None
        if setup is None:
            continue  # orphan subject or unknown setup: cannot be calculated
        result.append(grading.subject_standing(subject, by_subject.get(subject["subject_uuid"]), setup))
    return result


@blueprint.get("/api/terms/<term_uuid>/summary")
def term_summary(term_uuid: str) -> Any:
    owner = current_account().student_uuid
    term = owned_term(parse_uuid(term_uuid, "term_uuid"), owner)
    setups = load_setups({term["setup_uuid"]})
    if term["setup_uuid"] not in setups:
        raise ApiError(OP_CODES["invalid_state"], "The term's grading setup is not available.", 409)
    subjects = store().select(
        TABLES["subjects"], owner=owner, eq={"term_uuid": term["term_uuid"]},
        live_only=True, limit=MAX_CALCULATION_ROWS,
    )
    grade_rows = store().select(
        TABLES["subject_grades"], owner=owner,
        in_={"subject_uuid": [s["subject_uuid"] for s in subjects]},
        live_only=True, limit=MAX_CALCULATION_ROWS,
    ) if subjects else []
    standings = standings_for(subjects, grade_rows, setups, {term["term_uuid"]: term})
    return success(
        {
            "term": public_row(TABLES["terms"], term),
            "subjects": [grading.strip_private(s) for s in standings],
            **grading.gwa(standings),
            "basis": setups[term["setup_uuid"]].basis(),
            "estimate": True,
        },
        "Term summary calculated.",
    )


@blueprint.get("/api/gwa")
def cumulative_gwa() -> Any:
    owner = current_account().student_uuid
    terms = store().select(TABLES["terms"], owner=owner, live_only=True, limit=MAX_CALCULATION_ROWS)
    subjects = store().select(TABLES["subjects"], owner=owner, live_only=True, limit=MAX_CALCULATION_ROWS)
    grade_rows = store().select(
        TABLES["subject_grades"], owner=owner, live_only=True, limit=MAX_CALCULATION_ROWS
    )
    terms_by_uuid = {t["term_uuid"]: t for t in terms}
    setups = load_setups({t["setup_uuid"] for t in terms})
    standings = standings_for(subjects, grade_rows, setups, terms_by_uuid)
    per_term = []
    for term in sorted(terms, key=lambda t: (t.get("starts_on") or "", t["name"])):
        in_term = [s for s in standings if s["termUuid"] == term["term_uuid"]]
        per_term.append({"termUuid": term["term_uuid"], "name": term["name"], **grading.gwa(in_term)})
    return success(
        {
            "cumulative": grading.gwa(standings),
            "terms": per_term,
            "estimate": True,
        },
        "GWA calculated.",
    )


@blueprint.post("/api/subject_grades/<grade_uuid>/resolve-inc")
def resolve_inc(grade_uuid: str) -> Any:
    owner = current_account().student_uuid
    key = parse_uuid(grade_uuid, "grade_uuid")
    body = json_object({"grade"})
    grade = parse_decimal(body.get("grade"), "grade")
    spec = TABLES["subject_grades"]
    rows = store().select(spec, owner=owner, eq={"grade_uuid": key}, live_only=True, limit=1)
    if not rows:
        raise not_found("grade")
    row = rows[0]
    if row["grade_status"] != "inc":
        raise ApiError(OP_CODES["invalid_state"], "Only an INC grade can be resolved.", 409)
    if row.get("inc_resolved_grade") is not None:
        if grading.dec(row["inc_resolved_grade"]) == grade:
            return success(public_row(spec, row), "INC is already resolved to this grade.")
        raise ApiError(OP_CODES["inc_already_resolved"], "This INC has already been resolved.", 409)

    subject = store().select(TABLES["subjects"], owner=owner, eq={"subject_uuid": row["subject_uuid"]}, limit=1)
    term = store().select(TABLES["terms"], owner=owner, eq={"term_uuid": subject[0]["term_uuid"]}, limit=1) if subject else []
    setups = load_setups({term[0]["setup_uuid"]}) if term else {}
    setup = setups.get(term[0]["setup_uuid"]) if term else None
    if setup is None:
        raise ApiError(OP_CODES["invalid_state"], "The grade's subject or term is not available.", 409)
    if grade not in setup.supported:
        raise ApiError(OP_CODES["validation_error"], "grade must be a supported grade.", 400)

    stamp = iso(now())
    # Conditional on still being unresolved, so concurrent requests resolve it once.
    updated = store().update(
        spec,
        owner=owner,
        eq={"grade_uuid": key},
        null=("inc_resolved_grade",),
        changes={"inc_resolved_grade": str(grade), "inc_resolved_at": stamp, "updated_at": stamp},
    )
    if not updated:
        raise ApiError(OP_CODES["inc_already_resolved"], "This INC has already been resolved.", 409)
    return success(public_row(spec, updated[0]), "INC resolved.")
