"""Class schedule (class_times) and multi-day / timed to-dos (work_items end_date, length_minutes)."""

from uuid import uuid4

import pytest

from conftest import OTHER, SETUP, STUDENT, auth, body, stamp
from logic.codes import OP_CODES
from logic.registry import TABLES


def push(client, table, rows, token="student"):
    return client.post(f"/api/sync/{table}", json={"rows": rows}, headers=auth(token))


def results(response):
    return body(response)["data"]["results"]


@pytest.fixture
def subject(store):
    term = store.add("terms", student_uuid=STUDENT, setup_uuid=SETUP, name="T")
    return store.add("subjects", student_uuid=STUDENT, term_uuid=term["term_uuid"],
                     name="Physics", units=3)


def class_row(subject, **overrides):
    row = {
        "class_uuid": str(uuid4()),
        "subject_uuid": subject["subject_uuid"],
        "days": [1, 3],
        "start_minute": 540,
        "length_minutes": 90,
        "room": "Room 204",
        "remind_minutes": 10,
        "updated_at": stamp(5),
    }
    row.update(overrides)
    return row


# --- class_times: push and pull --------------------------------------------


def test_class_time_round_trips_through_push_and_pull(client, store, subject):
    row = class_row(subject, student_uuid=OTHER, created_by=OTHER)

    pushed = results(push(client, "class_times", [row]))[0]
    pulled = body(client.get("/api/sync/class_times", headers=auth()))["data"]["items"]

    assert pushed["status"] == "applied"
    saved = store.tables["class_times"][row["class_uuid"]]
    assert saved["student_uuid"] == STUDENT and saved["created_by"] == STUDENT
    assert len(pulled) == 1
    item = pulled[0]
    assert item["class_uuid"] == row["class_uuid"]
    assert item["days"] == [1, 3]
    assert (item["start_minute"], item["length_minutes"]) == (540, 90)
    assert (item["room"], item["remind_minutes"]) == ("Room 204", 10)
    assert item["archived_at"] is None
    assert "id" not in item


def test_class_times_pull_is_scoped_and_pages_with_a_cursor(client, store, subject):
    for minute in (1, 2, 3):
        store.add("class_times", student_uuid=STUDENT, subject_uuid=subject["subject_uuid"],
                  days=[2], start_minute=600, length_minutes=60, updated_at=stamp(minute))
    store.add("class_times", student_uuid=OTHER, subject_uuid=str(uuid4()),
              days=[2], start_minute=600, length_minutes=60)

    first = body(client.get("/api/sync/class_times", query_string={"limit": 2},
                            headers=auth()))["data"]
    rest = body(client.get("/api/sync/class_times",
                           query_string={"limit": 2, **first["page"]["next"]},
                           headers=auth()))["data"]

    assert len(first["items"]) == 2 and first["page"]["hasMore"] is True
    assert len(rest["items"]) == 1 and rest["page"]["hasMore"] is False
    assert all(r["student_uuid"] == STUDENT for r in first["items"] + rest["items"])


def test_class_times_pull_requires_sign_in(client):
    response = client.get("/api/sync/class_times")
    assert response.status_code == 401
    assert body(response)["feedback"]["opCode"] == OP_CODES["unauthorized"]


def test_class_time_without_its_subject_is_an_orphan(client, store, subject):
    row = class_row(subject, subject_uuid=str(uuid4()))
    result = results(push(client, "class_times", [row]))[0]
    assert result["status"] == "orphan" and result["missing"] == ["subject_uuid"]
    assert store.tables["class_times"] == {}


def test_class_time_needs_a_subject(client, subject):
    missing = class_row(subject)
    del missing["subject_uuid"]
    rows = [class_row(subject, subject_uuid=None), missing]
    assert [r["status"] for r in results(push(client, "class_times", rows))] == ["invalid"] * 2


def test_class_time_delete_and_last_write_wins(client, store, subject):
    row = class_row(subject, updated_at=stamp(4))
    push(client, "class_times", [row])

    stale = results(push(client, "class_times", [dict(row, room="Old", updated_at=stamp(1))]))[0]
    delete = {"class_uuid": row["class_uuid"], "archived_at": stamp(4), "updated_at": stamp(4)}
    deleted = results(push(client, "class_times", [delete]))[0]

    assert stale["status"] == "unchanged" and stale["row"]["room"] == "Room 204"
    assert deleted["status"] == "applied"
    assert store.tables["class_times"][row["class_uuid"]]["archived_at"] is not None
    pulled = body(client.get("/api/sync/class_times", headers=auth()))["data"]["items"]
    assert pulled[0]["archived_at"] is not None  # the tombstone travels


def test_cannot_overwrite_another_accounts_class_time(client, store, subject):
    theirs = store.add("class_times", student_uuid=OTHER, subject_uuid=subject["subject_uuid"],
                       days=[1], start_minute=0, length_minutes=60, updated_at=stamp(1))
    attempt = class_row(subject, class_uuid=theirs["class_uuid"], updated_at=stamp(9))
    assert results(push(client, "class_times", [attempt]))[0]["status"] == "forbidden"


@pytest.mark.parametrize(
    "overrides",
    [
        {"days": []},
        {"days": [0]},
        {"days": [8]},
        {"days": [1, 1]},
        {"days": "1,3"},
        {"days": [True]},
        {"days": [1.0]},
        {"days": None},
        {"start_minute": -1},
        {"start_minute": 1440},
        {"start_minute": "540"},
        {"start_minute": None},
        {"length_minutes": 14},
        {"length_minutes": 1441},
        {"length_minutes": None},
        {"start_minute": 1400, "length_minutes": 60},
        {"room": "x" * 81},
        {"room": 204},
        {"remind_minutes": -1},
        {"remind_minutes": 121},
        {"remind_minutes": False},
    ],
)
def test_class_time_rules(client, store, subject, overrides):
    response = push(client, "class_times", [class_row(subject, **overrides)])
    result = results(response)[0]
    assert result["status"] == "invalid" and result["message"]
    assert body(response)["feedback"]["opCode"] == OP_CODES["partial_success"]
    assert store.tables["class_times"] == {}


def test_class_time_boundaries_are_accepted(client, subject):
    rows = [
        class_row(subject, days=[7, 1, 2, 3, 4, 5, 6], start_minute=1425, length_minutes=15),
        class_row(subject, start_minute=0, length_minutes=1440, room=None, remind_minutes=None),
        class_row(subject, room="x" * 80, remind_minutes=0),
        class_row(subject, remind_minutes=120),
    ]
    assert [r["status"] for r in results(push(client, "class_times", rows))] == ["applied"] * 4


def test_class_time_missing_columns_on_insert_are_invalid(client, subject):
    row = {"class_uuid": str(uuid4()), "subject_uuid": subject["subject_uuid"],
           "updated_at": stamp(5)}
    assert results(push(client, "class_times", [row]))[0]["status"] == "invalid"


def test_partial_class_time_update_is_checked_against_the_stored_row(client, store, subject):
    row = class_row(subject, start_minute=1200, length_minutes=120, updated_at=stamp(1))
    push(client, "class_times", [row])

    too_late = {"class_uuid": row["class_uuid"], "start_minute": 1380, "updated_at": stamp(2)}
    fine = {"class_uuid": row["class_uuid"], "start_minute": 1300, "updated_at": stamp(3)}

    assert results(push(client, "class_times", [too_late]))[0]["status"] == "invalid"
    assert store.tables["class_times"][row["class_uuid"]]["start_minute"] == 1200
    assert results(push(client, "class_times", [fine]))[0]["status"] == "applied"
    saved = store.tables["class_times"][row["class_uuid"]]
    assert (saved["start_minute"], saved["days"]) == (1300, [1, 3])


def test_one_bad_class_time_does_not_block_the_batch(client, subject):
    rows = [class_row(subject), class_row(subject, days=[9])]
    data = body(push(client, "class_times", rows))["data"]
    assert data["summary"]["applied"] == 1 and data["summary"]["invalid"] == 1


def test_counts_and_account_deletion_cover_class_times(client, store, subject):
    store.add("class_times", student_uuid=STUDENT, subject_uuid=subject["subject_uuid"],
              days=[1], start_minute=0, length_minutes=60)
    theirs = store.add("class_times", student_uuid=OTHER, subject_uuid=str(uuid4()),
                       days=[1], start_minute=0, length_minutes=60)

    tables = body(client.get("/api/sync/counts", headers=auth()))["data"]["tables"]
    assert tables["class_times"] == {"live": 1, "total": 1}

    client.post("/api/account/delete", json={"confirm": True}, headers=auth())
    assert list(store.tables["class_times"]) == [theirs["class_uuid"]]


# --- work_items: end_date and length_minutes -------------------------------


def work_row(**overrides):
    row = {
        "work_uuid": str(uuid4()),
        "item_type": "task",
        "title": "Lab report",
        "status": "pending",
        "updated_at": stamp(5),
    }
    row.update(overrides)
    return row


def statuses(client, rows):
    return [r["status"] for r in results(push(client, "work_items", rows))]


def test_multi_day_and_timed_to_dos_are_accepted_and_returned(client, store):
    rows = [
        work_row(due_date="2026-12-16", end_date="2026-12-18"),
        work_row(item_type="deadline", due_date="2026-12-16", end_date="2026-12-17"),
        work_row(due_at="2026-12-16T01:00:00+00:00", length_minutes=90),
        work_row(due_at="2026-12-16T01:00:00+00:00", end_date="2026-12-17", length_minutes=1440),
    ]
    assert statuses(client, rows) == ["applied"] * 4

    pulled = {r["work_uuid"]: r for r in
              body(client.get("/api/sync/work_items", headers=auth()))["data"]["items"]}
    assert pulled[rows[0]["work_uuid"]]["end_date"] == "2026-12-18"
    assert pulled[rows[2]["work_uuid"]]["length_minutes"] == 90
    # The real store selects every returned column, so unset ones come back as null.
    assert {"end_date", "length_minutes"} <= set(TABLES["work_items"].returned_columns)


@pytest.mark.parametrize(
    "overrides",
    [
        {"due_date": "2026-12-16", "end_date": "2026-12-16"},  # same day
        {"due_date": "2026-12-16", "end_date": "2026-12-15"},  # before
        {"due_date": "2026-12-16", "end_date": "18/12/2026"},  # not ISO
        {"due_date": "2026-12-16", "end_date": 20261218},
        {"item_type": "exam", "status": "scheduled", "due_date": "2026-12-16",
         "end_date": "2026-12-18"},
        {"item_type": "quiz", "status": "scheduled", "due_date": "2026-12-16",
         "end_date": "2026-12-18"},
        # 13:00 UTC is 16 Dec everywhere, even at UTC-12, so 16 Dec is not after it.
        {"due_at": "2026-12-16T13:00:00+00:00", "end_date": "2026-12-16"},
        {"due_date": "2026-12-16", "length_minutes": 60},  # date-only task
        {"item_type": "deadline", "due_at": "2026-12-16T01:00:00+00:00", "length_minutes": 60},
        {"item_type": "exam", "status": "scheduled", "due_at": "2026-12-16T01:00:00+00:00",
         "length_minutes": 60},
        {"due_at": "2026-12-16T01:00:00+00:00", "length_minutes": 0},
        {"due_at": "2026-12-16T01:00:00+00:00", "length_minutes": 1441},
        {"due_at": "2026-12-16T01:00:00+00:00", "length_minutes": True},
        {"due_at": "2026-12-16T01:00:00+00:00", "length_minutes": "60"},
    ],
)
def test_to_do_rules(client, store, overrides):
    response = push(client, "work_items", [work_row(**overrides)])
    result = results(response)[0]
    assert result["status"] == "invalid" and result["message"]
    assert store.tables["work_items"] == {}


def test_timed_end_date_is_checked_against_the_earliest_day_anywhere(client):
    # 01:00 UTC on 16 Dec is still 15 Dec at UTC-12, so 16 Dec can be a later local day.
    assert statuses(client, [
        work_row(due_at="2026-12-16T01:00:00+00:00", end_date="2026-12-16"),
        work_row(due_at="2026-12-16T01:00:00+00:00", end_date="2026-12-15"),
    ]) == ["applied", "invalid"]


def test_existing_to_dos_without_the_new_columns_still_sync(client, store):
    stored = store.add("work_items", student_uuid=STUDENT, item_type="exam", title="Final",
                       due_date="2026-12-20", status="scheduled", completed_at=None)
    edit = {"work_uuid": stored["work_uuid"], "title": "Final exam", "updated_at": stamp(9)}
    assert statuses(client, [edit]) == ["applied"]


def test_partial_to_do_update_is_checked_against_the_stored_row(client, store):
    row = work_row(due_at="2026-12-16T01:00:00+00:00", length_minutes=60, updated_at=stamp(1))
    push(client, "work_items", [row])

    to_deadline = {"work_uuid": row["work_uuid"], "item_type": "deadline", "updated_at": stamp(2)}
    assert statuses(client, [to_deadline]) == ["invalid"]
    assert store.tables["work_items"][row["work_uuid"]]["item_type"] == "task"

    cleared = {"work_uuid": row["work_uuid"], "item_type": "deadline", "length_minutes": None,
               "updated_at": stamp(3)}
    assert statuses(client, [cleared]) == ["applied"]
    saved = store.tables["work_items"][row["work_uuid"]]
    assert (saved["item_type"], saved["length_minutes"]) == ("deadline", None)


def test_moving_the_due_day_past_the_end_date_is_invalid(client, store):
    row = work_row(due_date="2026-12-16", end_date="2026-12-18", updated_at=stamp(1))
    push(client, "work_items", [row])
    moved = {"work_uuid": row["work_uuid"], "due_date": "2026-12-18", "updated_at": stamp(2)}
    assert statuses(client, [moved]) == ["invalid"]
