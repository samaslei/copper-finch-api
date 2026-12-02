from uuid import uuid4

from conftest import ADMIN, OTHER, SETUP, STUDENT, auth, body, stamp
from logic.codes import OP_CODES


def term_row(**overrides):
    row = {
        "term_uuid": str(uuid4()),
        "setup_uuid": SETUP,
        "name": "1st Semester 2026-2027",
        "updated_at": stamp(5),
    }
    row.update(overrides)
    return row


def push(client, table, rows, token="student"):
    return client.post(f"/api/sync/{table}", json={"rows": rows}, headers=auth(token))


# --- scope -----------------------------------------------------------------


def test_pull_returns_only_the_accounts_rows(client, store):
    mine = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Mine")
    store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs")

    data = body(client.get("/api/sync/terms", headers=auth()))["data"]

    assert [r["term_uuid"] for r in data["items"]] == [mine["term_uuid"]]
    assert "id" not in data["items"][0]


def test_pull_requires_sign_in_for_owner_tables(client):
    response = client.get("/api/sync/terms")
    assert response.status_code == 401
    assert body(response)["feedback"]["opCode"] == OP_CODES["unauthorized"]


def test_public_reference_tables_pull_without_owner_filter(client):
    data = body(client.get("/api/sync/grading_setup_grades"))["data"]
    assert len(data["items"]) == 10


def test_insert_only_table_is_not_pullable(client):
    assert client.get("/api/sync/feedback_reports", headers=auth()).status_code == 404


# --- paging and since ------------------------------------------------------


def test_pull_pages_with_a_cursor_across_equal_timestamps(client, store):
    keys = sorted(str(uuid4()) for _ in range(5))
    for key in keys:  # all share one updated_at, so the uuid breaks ties
        store.add("terms", term_uuid=key, student_uuid=STUDENT, setup_uuid=SETUP,
                  name="T", updated_at=stamp(1))

    seen, cursor, pages = [], {}, 0
    while True:
        response = client.get("/api/sync/terms", query_string={"limit": 2, **cursor}, headers=auth())
        data = body(response)["data"]
        seen += [r["term_uuid"] for r in data["items"]]
        pages += 1
        if not data["page"]["hasMore"]:
            break
        cursor = data["page"]["next"]

    assert seen == keys
    assert pages == 3


def test_pull_since_returns_changes_only(client, store):
    store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Old", updated_at=stamp(1))
    new = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="New", updated_at=stamp(9))

    data = body(client.get("/api/sync/terms", query_string={"since": stamp(5)}, headers=auth()))["data"]

    assert [r["term_uuid"] for r in data["items"]] == [new["term_uuid"]]


def test_pull_includes_archived_rows_so_deletes_travel(client, store):
    gone = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Gone",
                     archived_at=stamp(3), updated_at=stamp(3))
    data = body(client.get("/api/sync/terms", headers=auth()))["data"]
    assert data["items"][0]["term_uuid"] == gone["term_uuid"]
    assert data["items"][0]["archived_at"] is not None


def test_pull_rejects_bad_cursor(client):
    assert client.get("/api/sync/terms?after=" + str(uuid4()), headers=auth()).status_code == 400
    assert client.get("/api/sync/terms?since=yesterday", headers=auth()).status_code == 400


# --- push: inserts, attribution, allowed columns ---------------------------


def test_push_inserts_and_stamps_owner_from_session(client, store):
    row = term_row(student_uuid=OTHER, created_by=OTHER, id=99)

    response = push(client, "terms", [row])
    data = body(response)["data"]

    assert response.status_code == 200
    assert data["summary"]["applied"] == 1
    saved = store.tables["terms"][row["term_uuid"]]
    assert saved["student_uuid"] == STUDENT
    assert saved["created_by"] == STUDENT
    assert saved["id"] != 99
    assert "id" not in data["results"][0]["row"]


def test_push_rejects_unknown_columns(client, store):
    response = push(client, "terms", [term_row(secret_flag=True)])
    result = body(response)["data"]["results"][0]
    assert result["status"] == "invalid"
    assert "secret_flag" in result["message"]
    assert store.tables["terms"] == {}


def test_push_requires_updated_at_and_uuid(client):
    data = body(push(client, "terms", [
        {"term_uuid": str(uuid4()), "setup_uuid": SETUP, "name": "x"},
        term_row(term_uuid="not-a-uuid"),
    ]))["data"]
    assert [r["status"] for r in data["results"]] == ["invalid", "invalid"]


def test_push_batch_size_is_limited(client):
    assert push(client, "terms", []).status_code == 400
    assert push(client, "terms", [term_row() for _ in range(101)]).status_code == 400


def test_push_to_read_only_table_is_forbidden(client):
    response = push(client, "grading_setups", [{"setup_uuid": SETUP, "updated_at": stamp(1)}])
    assert response.status_code == 403


# --- push: repeats and conflicts (last write wins) -------------------------


def test_repeated_push_is_idempotent(client, store):
    row = term_row()
    first = body(push(client, "terms", [row]))["data"]
    second = body(push(client, "terms", [row]))["data"]

    assert first["summary"]["applied"] == 1
    assert second["summary"]["unchanged"] == 1
    assert len(store.tables["terms"]) == 1


def test_older_write_returns_stored_row(client, store):
    stored = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Newer",
                       updated_at=stamp(9))
    stale = term_row(term_uuid=stored["term_uuid"], name="Older", updated_at=stamp(2))

    result = body(push(client, "terms", [stale]))["data"]["results"][0]

    assert result["status"] == "unchanged"
    assert result["row"]["name"] == "Newer"
    assert store.tables["terms"][stored["term_uuid"]]["name"] == "Newer"


def test_newer_write_wins_and_keeps_attribution(client, store):
    stored = store.add("terms", student_uuid=STUDENT, created_by=STUDENT, setup_uuid=SETUP,
                       name="Old", updated_at=stamp(1))
    newer = {"term_uuid": stored["term_uuid"], "name": "Renamed", "updated_at": stamp(8)}

    result = body(push(client, "terms", [newer]))["data"]["results"][0]

    assert result["status"] == "applied"
    saved = store.tables["terms"][stored["term_uuid"]]
    assert saved["name"] == "Renamed"
    assert saved["setup_uuid"] == SETUP  # untouched columns survive a partial row
    assert saved["created_by"] == STUDENT


def test_delete_wins_a_same_timestamp_tie(client, store):
    stored = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="T", updated_at=stamp(4))
    delete = {"term_uuid": stored["term_uuid"], "archived_at": stamp(4), "updated_at": stamp(4)}

    assert body(push(client, "terms", [delete]))["data"]["results"][0]["status"] == "applied"
    assert store.tables["terms"][stored["term_uuid"]]["archived_at"] is not None


def test_cannot_overwrite_another_accounts_uuid(client, store):
    theirs = store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs", updated_at=stamp(1))
    attempt = term_row(term_uuid=theirs["term_uuid"], name="Hijack", updated_at=stamp(9))

    response = push(client, "terms", [attempt])

    assert body(response)["data"]["results"][0]["status"] == "forbidden"
    assert body(response)["feedback"]["opCode"] == OP_CODES["partial_success"]
    assert store.tables["terms"][theirs["term_uuid"]]["name"] == "Theirs"


def test_duplicate_uuid_in_one_batch_is_reported(client):
    row = term_row()
    statuses = [r["status"] for r in body(push(client, "terms", [row, row]))["data"]["results"]]
    assert statuses == ["applied", "invalid"]


# --- push: orphans ---------------------------------------------------------


def test_orphan_is_skipped_and_reported_without_failing_the_batch(client, store):
    term = term_row()
    orphan = {"subject_uuid": str(uuid4()), "term_uuid": term["term_uuid"],
              "name": "Physics", "units": 3, "updated_at": stamp(5)}

    data = body(push(client, "subjects", [orphan]))["data"]
    assert data["results"][0]["status"] == "orphan"
    assert data["results"][0]["missing"] == ["term_uuid"]

    push(client, "terms", [term])  # the parent arrives
    retry = body(push(client, "subjects", [orphan]))["data"]
    assert retry["results"][0]["status"] == "applied"


def test_mixed_batch_applies_good_rows(client, store):
    term = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="T")
    good = {"subject_uuid": str(uuid4()), "term_uuid": term["term_uuid"], "name": "Math",
            "units": 3, "updated_at": stamp(5)}
    orphan = dict(good, subject_uuid=str(uuid4()), term_uuid=str(uuid4()))

    data = body(push(client, "subjects", [good, orphan]))["data"]

    assert data["summary"]["applied"] == 1 and data["summary"]["orphan"] == 1


def test_parent_owned_by_another_account_counts_as_missing(client, store):
    theirs = store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs")
    row = {"subject_uuid": str(uuid4()), "term_uuid": theirs["term_uuid"], "name": "X",
           "units": 3, "updated_at": stamp(5)}
    assert body(push(client, "subjects", [row]))["data"]["results"][0]["status"] == "orphan"


def test_nullable_parent_may_be_empty(client):
    row = {"work_uuid": str(uuid4()), "subject_uuid": None, "item_type": "task",
           "title": "Read chapter 3", "due_date": "2026-12-10", "status": "pending",
           "updated_at": stamp(5)}
    assert body(push(client, "work_items", [row]))["data"]["results"][0]["status"] == "applied"


def test_profile_key_is_always_the_signed_in_account(client, store):
    row = {"student_uuid": OTHER, "display_name": "Me", "updated_at": stamp(5)}
    body(push(client, "student_profiles", [row]))
    assert list(store.tables["student_profiles"]) == [STUDENT]


# --- counts and admin full sync --------------------------------------------


def test_counts_are_scoped_per_table(client, store):
    store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Live")
    store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="Gone", archived_at=stamp(2))
    store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="Theirs")

    tables = body(client.get("/api/sync/counts", headers=auth()))["data"]["tables"]

    assert tables["terms"] == {"live": 1, "total": 2}
    assert tables["grading_setup_grades"]["total"] == 10
    assert "feedback_reports" not in tables


def test_admin_full_sync_is_admin_only(client, store):
    store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="A")
    store.add("terms", student_uuid=OTHER, setup_uuid=SETUP, name="B")

    denied = client.get("/api/admin/sync/terms", headers=auth())
    allowed = client.get("/api/admin/sync/terms", headers=auth("admin"))

    assert denied.status_code == 403
    assert body(denied)["feedback"]["opCode"] == OP_CODES["forbidden"]
    assert len(body(allowed)["data"]["items"]) == 2


def test_admin_full_sync_covers_insert_only_tables(client, store):
    store.add("feedback_reports", category="bug", title="t", message="m",
              status="open", student_uuid=None)
    data = body(client.get("/api/admin/sync/feedback_reports", headers=auth("admin")))["data"]
    assert len(data["items"]) == 1
    assert ADMIN  # admin identity comes from AUTH_ADMIN_UUIDS
