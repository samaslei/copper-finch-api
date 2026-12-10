"""Grade, GWA and target-grade math on the Philippine 1.00-5.00 scale.

Lower is better: 1.00 is the best grade and 5.00 is failing. All math uses Decimal;
displayed values are rounded half-up to two decimals.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

CENT = Decimal("0.01")


def dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def round2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def text(value: Decimal | None) -> str | None:
    return None if value is None else f"{round2(value):.2f}"


@dataclass(frozen=True)
class Setup:
    setup_uuid: str
    code: str
    scale_min: Decimal
    scale_max: Decimal
    midterm_weight: Decimal
    final_weight: Decimal
    pass_grade: Decimal
    supported: tuple[Decimal, ...]  # ascending, best first

    @classmethod
    def from_rows(cls, setup: dict, grades: list[dict]) -> "Setup":
        supported = sorted(
            dec(g["grade_value"]) for g in grades if g.get("archived_at") is None
        )
        return cls(
            setup_uuid=setup["setup_uuid"],
            code=setup["code"],
            scale_min=dec(setup["scale_min"]),
            scale_max=dec(setup["scale_max"]),
            midterm_weight=dec(setup["midterm_weight"]),
            final_weight=dec(setup["final_weight"]),
            pass_grade=dec(setup["pass_grade"]),
            supported=tuple(supported),
        )

    def basis(self) -> dict[str, Any]:
        return {
            "setupCode": self.code,
            "scale": [text(self.scale_min), text(self.scale_max)],
            "passGrade": text(self.pass_grade),
            "supportedGrades": [text(g) for g in self.supported],
            "rounding": "half-up to 2 decimals",
        }


def weights_for(grade_row: dict | None, setup: Setup) -> tuple[Decimal, Decimal]:
    if grade_row and grade_row.get("midterm_weight") is not None and grade_row.get(
        "final_weight"
    ) is not None:
        return dec(grade_row["midterm_weight"]), dec(grade_row["final_weight"])
    return setup.midterm_weight, setup.final_weight


def subject_standing(subject: dict, grade_row: dict | None, setup: Setup) -> dict[str, Any]:
    """One subject's computed grade and whether it counts toward GWA, with the reason."""
    midterm_weight, final_weight = weights_for(grade_row, setup)
    status = grade_row["grade_status"] if grade_row else None
    midterm = dec(grade_row.get("midterm_grade")) if grade_row else None
    final = dec(grade_row.get("final_grade")) if grade_row else None

    grade: Decimal | None = None
    included = False
    if grade_row is None:
        reason = "no_grade"
    elif status == "drp":
        reason = "dropped"
    elif status == "inc":
        resolved = dec(grade_row.get("inc_resolved_grade"))
        if resolved is not None:
            # The completion grade is for the period that was incomplete, not the whole subject.
            midterm = resolved if midterm is None else midterm
            final = resolved if final is None else final
            grade = midterm * midterm_weight + final * final_weight
            included, reason = True, "inc_resolved"
        else:
            reason = "inc_pending"
    elif midterm is not None and final is not None:
        # Calculable once both grades exist, whether or not the status was set to completed.
        grade = midterm * midterm_weight + final * final_weight
        included, reason = True, "completed"
    else:
        reason = "missing_grades" if status == "completed" else "in_progress"

    rounded = round2(grade) if grade is not None else None
    return {
        "subjectUuid": subject["subject_uuid"],
        "termUuid": subject.get("term_uuid"),
        "name": subject.get("name"),
        "units": text(dec(subject.get("units"))),
        "status": status,
        "midtermGrade": text(midterm),
        "finalTermGrade": text(final),
        "weights": {"midterm": str(midterm_weight), "final": str(final_weight)},
        "grade": text(rounded),
        "passed": None if rounded is None else rounded <= setup.pass_grade,
        "includedInGwa": included,
        "reason": reason,
        "_grade": rounded,
    }


def gwa(standings: list[dict]) -> dict[str, Any]:
    """Unit-weighted average of included subjects, computed from rounded subject grades."""
    total_units = Decimal(0)
    weighted = Decimal(0)
    for item in standings:
        if item["includedInGwa"]:
            units = dec(item["units"]) or Decimal(0)
            total_units += units
            weighted += item["_grade"] * units
    value = round2(weighted / total_units) if total_units > 0 else None
    return {
        "gwa": text(value),
        "unitsIncluded": text(total_units),
        "subjectsIncluded": sum(1 for s in standings if s["includedInGwa"]),
        "subjectsExcluded": sum(1 for s in standings if not s["includedInGwa"]),
    }


def strip_private(standing: dict) -> dict:
    return {k: v for k, v in standing.items() if not k.startswith("_")}


def required_final(
    midterm: Decimal | None,
    midterm_weight: Decimal,
    final_weight: Decimal,
    target: Decimal,
    setup: Setup,
) -> dict[str, Any]:
    """Final-term grade needed so the weighted grade is at or better than `target`.

    Returns the exact requirement and the worst supported grade that still meets it.
    """
    if midterm is None:
        return {"state": "insufficient", "missing": ["midterm_grade"]}
    if final_weight <= 0:
        return {"state": "insufficient", "missing": ["final_weight"]}
    exact = (target - midterm * midterm_weight) / final_weight
    meeting = [g for g in setup.supported if g <= exact and g <= setup.pass_grade]
    if not meeting:
        return {
            "state": "unreachable",
            "requiredExact": text(exact),
            "requiredGrade": None,
        }
    return {
        "state": "reachable",
        "requiredExact": text(exact),
        # Worst (highest) supported passing grade that still meets the target.
        "requiredGrade": text(max(meeting)),
        "anyPassingGrade": max(meeting) == max(
            g for g in setup.supported if g <= setup.pass_grade
        ),
    }
