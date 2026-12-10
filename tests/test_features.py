from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from conftest import OTHER, SETUP, STUDENT, auth, body, stamp
from logic.codes import OP_CODES


@pytest.fixture
def term(store):
    return store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="1st Sem",
                     starts_on="2026-08-01", state="active", is_current=False)


def subject(store, term, name, units, **grade):
    row = store.add("subjects", student_uuid=STUDENT, term_uuid=term["term_uuid"],
                    name=name, units=units, position=0)
    if grade:
        grade.setdefault("midterm_weight", None)
        grade.setdefault("final_weight", None)
        store.add("subject_grades", student_uuid=STUDENT, subject_uuid=row["subject_uuid"], **grade)
    return row


# --- term summary and GWA --------------------------------------------------


def test_term_summary_worked_example(client, store, term):
    # 2.00*0.4 + 1.50*0.6 = 1.70 ; 2.50*0.4 + 3.00*0.6 = 2.80 ; resolved INC 2.25
    subject(store, term, "A", 3, grade_status="completed", midterm_grade="2.00", final_grade="1.50")
    subject(store, term, "B", 3, grade_status="completed", midterm_grade="2.50", final_grade="3.00")
    subject(store, term, "C", 3, grade_status="drp", drp_at=stamp(1))
    subject(store, term, "D", 3, grade_status="inc")
    subject(store, term, "E", 2, grade_status="inc", inc_resolved_grade="2.25",
            inc_resolved_at=stamp(2))
    subject(store, term, "F", 3)  # no grade yet

    data = body(client.get(f"/api/terms/{term['term_uuid']}/summary", headers=auth()))["data"]
    by_name = {s["name"]: s for s in data["subjects"]}

    assert by_name["A"]["grade"] == "1.70" and by_name["A"]["passed"] is True
    assert by_name["B"]["grade"] == "2.80"
    assert by_name["C"]["includedInGwa"] is False and by_name["C"]["reason"] == "dropped"
    assert by_name["D"]["reason"] == "inc_pending"
    assert by_name["E"]["reason"] == "inc_resolved"
    assert by_name["F"]["reason"] == "no_grade"
    # (1.70*3 + 2.80*3 + 2.25*2) / 8 = 2.25
    assert data["gwa"] == "2.25"
    assert data["subjectsIncluded"] == 3
    assert data["basis"]["passGrade"] == "3.00"
    assert data["estimate"] is True


def test_resolved_inc_fills_only_the_missing_period(client, store, term):
    # Final was INC, resolved to 2.25: 2.00*0.4 + 2.25*0.6 = 2.15, not 2.25.
    subject(store, term, "A", 3, grade_status="inc", midterm_grade="2.00",
            inc_resolved_grade="2.25", inc_resolved_at=stamp(1))
    # Midterm was INC: 1.50*0.4 + 1.00*0.6 = 1.20.
    subject(store, term, "B", 3, grade_status="inc", final_grade="1.00",
            inc_resolved_grade="1.50", inc_resolved_at=stamp(1))
    data = body(client.get(f"/api/terms/{term['term_uuid']}/summary", headers=auth()))["data"]
    by_name = {s["name"]: s for s in data["subjects"]}
    assert by_name["A"]["grade"] == "2.15" and by_name["A"]["reason"] == "inc_resolved"
    assert by_name["B"]["grade"] == "1.20"


def test_in_progress_with_both_grades_counts(client, store, term):
    subject(store, term, "A", 3, grade_status="in_progress", midterm_grade="2.00", final_grade="1.50")
    subject(store, term, "B", 3, grade_status="in_progress", midterm_grade="2.00")
    data = body(client.get(f"/api/terms/{term['term_uuid']}/summary", headers=auth()))["data"]
    by_name = {s["name"]: s for s in data["subjects"]}
    assert by_name["A"]["includedInGwa"] is True and by_name["A"]["reason"] == "completed"
    assert by_name["B"]["includedInGwa"] is False and by_name["B"]["reason"] == "in_progress"
    assert data["gwa"] == "1.70"


def test_gwa_rounds_half_up(client, store, term):
    subject(store, term, "A", 1, grade_status="inc", inc_resolved_grade="1.25", inc_resolved_at=stamp(1))
    subject(store, term, "B", 1, grade_status="inc", inc_resolved_grade="1.00", inc_resolved_at=stamp(1))
    data = body(client.get(f"/api/terms/{term['term_uuid']}/summary", headers=auth()))["data"]
    assert data["gwa"] == "1.13"  # 1.125 rounds half-up (banker's rounding would give 1.12)


def test_term_summary_is_scoped(client, store):
    theirs = store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs")
    response = client.get(f"/api/terms/{theirs['term_uuid']}/summary", headers=auth())
    assert response.status_code == 404


def test_cumulative_gwa_spans_terms(client, store, term):
    second = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="2nd Sem",
                       starts_on="2027-01-10")
    subject(store, term, "A", 3, grade_status="completed", midterm_grade="1.00", final_grade="1.00")
    subject(store, second, "B", 3, grade_status="completed", midterm_grade="2.00", final_grade="2.00")

    data = body(client.get("/api/gwa", headers=auth()))["data"]

    assert data["cumulative"]["gwa"] == "1.50"
    assert [t["gwa"] for t in data["terms"]] == ["1.00", "2.00"]


def test_gwa_without_grades_is_null(client, term):
    assert body(client.get("/api/gwa", headers=auth()))["data"]["cumulative"]["gwa"] is None


# --- INC resolution --------------------------------------------------------


def inc_grade(store, term):
    row = subject(store, term, "A", 3, grade_status="inc")
    return next(g for g in store.tables["subject_grades"].values()
                if g["subject_uuid"] == row["subject_uuid"])


def test_inc_resolves_exactly_once(client, store, term):
    grade = inc_grade(store, term)
    url = f"/api/subject_grades/{grade['grade_uuid']}/resolve-inc"

    first = client.post(url, json={"grade": "2.00"}, headers=auth())
    repeat = client.post(url, json={"grade": "2.00"}, headers=auth())
    different = client.post(url, json={"grade": "1.50"}, headers=auth())

    assert first.status_code == 200
    assert body(first)["data"]["inc_resolved_grade"] == "2.00"
    assert repeat.status_code == 200
    assert different.status_code == 409
    assert body(different)["feedback"]["opCode"] == OP_CODES["inc_already_resolved"]


def test_inc_resolution_needs_a_supported_grade(client, store, term):
    grade = inc_grade(store, term)
    response = client.post(f"/api/subject_grades/{grade['grade_uuid']}/resolve-inc",
                           json={"grade": "4.00"}, headers=auth())
    assert response.status_code == 400


def test_only_inc_can_be_resolved(client, store, term):
    row = subject(store, term, "A", 3, grade_status="completed", midterm_grade="2.00", final_grade="2.00")
    grade = next(g for g in store.tables["subject_grades"].values() if g["subject_uuid"] == row["subject_uuid"])
    response = client.post(f"/api/subject_grades/{grade['grade_uuid']}/resolve-inc",
                           json={"grade": "2.00"}, headers=auth())
    assert body(response)["feedback"]["opCode"] == OP_CODES["invalid_state"]


# --- target planner --------------------------------------------------------


def test_target_reachable_unreachable_and_pass(client, store, term):
    row = subject(store, term, "A", 3, grade_status="in_progress", midterm_grade="2.00")
    url = f"/api/subjects/{row['subject_uuid']}/target"

    to_pass = body(client.get(url, headers=auth()))["data"]["toPass"]
    reachable = body(client.get(url + "?target=1.50", headers=auth()))["data"]["toTarget"]
    unreachable = body(client.get(url + "?target=1.00", headers=auth()))["data"]["toTarget"]

    # (3.00 - 0.80) / 0.60 = 3.67 -> any passing grade works
    assert to_pass == {"state": "reachable", "requiredExact": "3.67", "requiredGrade": "3.00",
                       "anyPassingGrade": True}
    # (1.50 - 0.80) / 0.60 = 1.17 -> need 1.00
    assert reachable["requiredGrade"] == "1.00"
    # (1.00 - 0.80) / 0.60 = 0.33 -> below the best grade
    assert unreachable["state"] == "unreachable"


def test_target_without_midterm_is_insufficient(client, store, term):
    row = subject(store, term, "A", 3, grade_status="in_progress")
    data = body(client.get(f"/api/subjects/{row['subject_uuid']}/target", headers=auth()))["data"]
    assert data["toPass"] == {"state": "insufficient", "missing": ["midterm_grade"]}


def test_target_must_be_a_supported_passing_grade(client, store, term):
    row = subject(store, term, "A", 3, grade_status="in_progress", midterm_grade="2.00")
    for bad in ("1.10", "5.00", "abc"):
        response = client.get(f"/api/subjects/{row['subject_uuid']}/target?target={bad}", headers=auth())
        assert response.status_code == 400


def test_target_not_for_finished_subjects(client, store, term):
    row = subject(store, term, "A", 3, grade_status="drp", drp_at=stamp(1))
    response = client.get(f"/api/subjects/{row['subject_uuid']}/target", headers=auth())
    assert response.status_code == 409


# --- terms -----------------------------------------------------------------


def test_set_current_moves_the_flag(client, store, term):
    old = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Old", is_current=True)
    response = client.post(f"/api/terms/{term['term_uuid']}/set-current", headers=auth())

    assert body(response)["data"]["is_current"] is True
    assert store.tables["terms"][old["term_uuid"]]["is_current"] is False


# --- work items ------------------------------------------------------------


def work(store, item_type, due_at, status):
    return store.add("work_items", student_uuid=STUDENT, item_type=item_type, title="X",
                     due_at=due_at, due_date=None, status=status, completed_at=None)


def iso_in(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def test_task_can_be_completed_early_and_repeat_is_idempotent(client, store):
    item = work(store, "deadline", iso_in(48), "pending")
    url = f"/api/work_items/{item['work_uuid']}/complete"

    first = body(client.post(url, headers=auth()))
    again = body(client.post(url, headers=auth()))

    assert first["data"]["status"] == "completed" and first["data"]["completed_at"]
    assert again["feedback"]["message"] == "Already completed."


def test_exam_cannot_be_completed_before_it_starts(client, store):
    item = work(store, "exam", iso_in(2), "scheduled")
    response = client.post(f"/api/work_items/{item['work_uuid']}/complete", headers=auth())
    assert response.status_code == 409
    assert body(response)["feedback"]["opCode"] == OP_CODES["event_not_due"]


def test_exam_can_be_completed_after_it_starts(client, store):
    item = work(store, "quiz", iso_in(-1), "scheduled")
    response = client.post(f"/api/work_items/{item['work_uuid']}/complete", headers=auth())
    assert response.status_code == 200


def test_date_only_exam_uses_the_due_date(client, store):
    item = store.add("work_items", student_uuid=STUDENT, item_type="exam", title="Final",
                     due_at=None, due_date="2999-01-01", status="scheduled", completed_at=None)
    response = client.post(f"/api/work_items/{item['work_uuid']}/complete", headers=auth())
    assert response.status_code == 409


def test_cannot_complete_another_accounts_item(client, store):
    item = store.add("work_items", student_uuid=OTHER, item_type="task", title="X",
                     due_date="2026-12-01", status="pending")
    assert client.post(f"/api/work_items/{item['work_uuid']}/complete", headers=auth()).status_code == 404


# --- feedback --------------------------------------------------------------


def report(**overrides):
    row = {"report_uuid": str(uuid4()), "category": "bug", "title": "Crash",
           "message": "It crashed.", "contact_email": "me@example.com"}
    row.update(overrides)
    return row


def test_guest_feedback_is_accepted_once(client, store):
    row = report()
    first = client.post("/api/feedback", json=row)
    again = client.post("/api/feedback", json=row)

    assert first.status_code == again.status_code == 200
    assert body(again)["feedback"]["message"] == "This report was already received."
    saved = store.tables["feedback_reports"][row["report_uuid"]]
    assert saved["student_uuid"] is None


def test_signed_in_feedback_is_attributed(client, store):
    row = report()
    client.post("/api/feedback", json=row, headers=auth())
    assert store.tables["feedback_reports"][row["report_uuid"]]["created_by"] == STUDENT


@pytest.mark.parametrize("bad", [
    {"category": "spam"},
    {"title": ""},
    {"message": "x" * 2001},
    {"contact_email": "not-an-email"},
    {"status": "resolved"},
])
def test_feedback_validation(client, bad):
    assert client.post("/api/feedback", json=report(**bad)).status_code == 400


def test_feedback_is_never_readable(client, store):
    client.post("/api/feedback", json=report())
    assert client.get("/api/feedback_reports", headers=auth()).status_code == 404
    assert client.get("/api/feedback").status_code in (404, 405)


# --- generated record routes and session -----------------------------------


def test_list_is_scoped_paged_and_hides_surrogate_id(client, store):
    for _ in range(3):
        store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Mine")
    store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs")

    data = body(client.get("/api/terms?limit=2", headers=auth()))["data"]

    assert len(data["items"]) == 2 and data["page"]["hasMore"] is True
    assert all(r["student_uuid"] == STUDENT and "id" not in r for r in data["items"])


def test_list_hides_archived_unless_asked(client, store):
    store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Gone", archived_at=stamp(1))
    assert body(client.get("/api/terms", headers=auth()))["data"]["items"] == []
    assert len(body(client.get("/api/terms?includeArchived=true", headers=auth()))["data"]["items"]) == 1


def test_get_one_record(client, store, term):
    found = client.get(f"/api/terms/{term['term_uuid']}", headers=auth())
    other = client.get(f"/api/terms/{term['term_uuid']}", headers=auth("other"))
    assert body(found)["data"]["name"] == "1st Sem"
    assert other.status_code == 404


def test_public_tables_need_no_token_and_unknown_tables_404(client):
    assert len(body(client.get("/api/grading_setups"))["data"]["items"]) == 1
    assert client.get("/api/nope", headers=auth()).status_code == 404
    assert client.get("/api/terms").status_code == 401


def test_writes_through_list_routes_are_not_allowed(client):
    assert client.post("/api/terms", json={}).status_code == 405


def test_session_reports_admin_flag(client):
    assert body(client.get("/api/session", headers=auth("admin")))["data"]["isAdmin"] is True
    assert body(client.get("/api/session", headers=auth()))["data"]["isAdmin"] is False


def test_health_and_unexpected_errors_use_envelopes(client, store):
    assert body(client.get("/api/health"))["data"]["database"] == "ok"

    def boom(*args, **kwargs):
        raise RuntimeError("private database detail")

    store.select = boom
    response = client.get("/api/terms", headers=auth())
    assert response.status_code == 500
    assert "private database detail" not in response.get_data(as_text=True)
