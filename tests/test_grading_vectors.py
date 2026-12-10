"""Shared grading vectors from copper-finch-specs Testing/grading-vectors (business rule 5).

The JSON files are copies; update them from specs, never by hand here.
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from logic import grading

VECTORS = Path(__file__).parent / "grading_vectors"
SUPPORTED = tuple(Decimal(g) for g in
                  ["1.00", "1.25", "1.50", "1.75", "2.00", "2.25", "2.50", "2.75", "3.00", "5.00"])


def load(name):
    return [pytest.param(v, id=v["id"]) for v in json.loads((VECTORS / name).read_text("utf-8"))]


def setup(v):
    return grading.Setup("s", "PH_STANDARD_1_5", Decimal("1.00"), Decimal("5.00"),
                         Decimal(v["midterm_weight"]) / 100, Decimal(v["final_weight"]) / 100,
                         Decimal(v["passing_grade"]), SUPPORTED)


@pytest.mark.parametrize("v", load("subject_grades.json"))
def test_subject_grades(v):
    if v.get("lapse"):
        pytest.skip("INC lapse has no approved rule yet (Android baseline D9)")
    inc = v["midterm_is_inc"] or v["final_is_inc"] or v.get("midterm_resolved_from_inc") \
        or v.get("final_resolved_from_inc")
    row = {"grade_status": "inc" if inc else "in_progress",
           "midterm_grade": v["midterm"], "final_grade": v["final"],
           "midterm_weight": str(Decimal(v["midterm_weight"]) / 100),
           "final_weight": str(Decimal(v["final_weight"]) / 100)}
    for period in ("midterm", "final"):
        if v.get(f"{period}_resolved_from_inc"):
            row["inc_resolved_grade"], row[f"{period}_grade"] = v[period], None
    result = grading.subject_standing({"subject_uuid": "x", "units": "3"}, row, setup(v))

    assert result["grade"] == v["expected_final_grade"]
    assert result["passed"] == v["expected_is_passing"]
    assert result["includedInGwa"] == (v["expected_status"] == "graded")
    expected_reason = {"pending_inc": "inc_pending", "midterm_only": "in_progress"}
    if v["expected_status"] in expected_reason:
        assert result["reason"] == expected_reason[v["expected_status"]]


@pytest.mark.parametrize("v", load("needed_grades.json"))
def test_needed_grades(v):
    s = setup(v)
    result = grading.required_final(Decimal(v["midterm"]), s.midterm_weight, s.final_weight,
                                    Decimal(v["target"]), s)
    assert result["requiredGrade"] == v["expected_required_grade"]
    state = {"not_reachable": "unreachable"}.get(v["expected_status"], "reachable")
    assert result["state"] == state
    if state == "reachable":
        assert result["anyPassingGrade"] == (v["expected_status"] == "any_passing_grade")


@pytest.mark.parametrize("v", load("gwa_calculations.json"))
def test_gwa(v):
    standings = [{"includedInGwa": not (s["is_dropped"] or s["is_inc_pending"])
                  and s["final_grade"] is not None,
                  "units": s["units"],
                  "_grade": grading.dec(s["final_grade"])} for s in v["subjects"]]
    result = grading.gwa(standings)
    assert result["gwa"] == v["expected_gwa"]
    assert result["unitsIncluded"] == v["expected_graded_units"]
