"""SupabaseStore builds the right PostgREST requests (HTTP mocked, no database)."""

import json

import httpx
import pytest

import supabase_client
from logic.database import SupabaseStore
from logic.registry import TABLES
from supabase_client import DataRuleError, SupabaseUnavailableError


@pytest.fixture
def requests(monkeypatch):
    sent: list[httpx.Request] = []
    reply = {"status": 200, "json": []}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(reply["status"], json=reply["json"],
                              headers={"content-range": "0-0/7"})

    monkeypatch.setattr(
        supabase_client, "_build_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "sb_secret_test")
    supabase_client.reset_clients()
    yield sent, reply
    supabase_client.reset_clients()


def test_select_never_asks_for_the_surrogate_id(requests):
    sent, _ = requests
    SupabaseStore().select(TABLES["terms"], owner="u1", live_only=True, limit=5)
    params = sent[0].url.params
    assert "id" not in params["select"].split(",")
    assert params["student_uuid"] == "eq.u1"
    assert params["archived_at"] == "is.null"


def test_pull_uses_keyset_cursor_with_quoted_timestamp(requests):
    sent, _ = requests
    SupabaseStore().pull(TABLES["terms"], owner="u1", since="2026-12-01T10:00:00+00:00",
                         after="a-uuid", limit=3)
    params = sent[0].url.params
    assert params["or"] == (
        '(updated_at.gt."2026-12-01T10:00:00+00:00",'
        'and(updated_at.eq."2026-12-01T10:00:00+00:00",term_uuid.gt.a-uuid))'
    )
    assert params["order"] == "updated_at.asc,term_uuid.asc"
    assert params["limit"] == "3"
    assert "archived_at" not in params  # tombstones are pulled too


def test_insert_keeps_database_defaults_and_ignores_duplicates(requests):
    sent, _ = requests
    SupabaseStore().insert(TABLES["terms"], [{"term_uuid": "t1", "name": "x"}], ignore_duplicates=True)
    request = sent[0]
    assert request.method == "POST"
    assert request.url.params["on_conflict"] == "term_uuid"
    prefer = request.headers["prefer"]
    assert "resolution=ignore-duplicates" in prefer
    assert "missing=default" in prefer


def test_conditional_update_filters_on_null(requests):
    sent, _ = requests
    SupabaseStore().update(TABLES["subject_grades"], owner="u1", eq={"grade_uuid": "g1"},
                           null=("inc_resolved_grade",), changes={"inc_resolved_grade": "2.00"})
    params = sent[0].url.params
    assert sent[0].method == "PATCH"
    assert params["inc_resolved_grade"] == "is.null"
    assert params["grade_uuid"] == "eq.g1"
    assert json.loads(sent[0].content) == {"inc_resolved_grade": "2.00"}


def test_count_uses_exact_head_request(requests):
    sent, _ = requests
    assert SupabaseStore().count(TABLES["terms"], owner="u1", live_only=False) == 7
    assert sent[0].method == "HEAD"
    assert "count=exact" in sent[0].headers["prefer"]


def test_constraint_violation_becomes_validation_error(requests):
    _, reply = requests
    reply.update(status=409, json={"code": "23505", "message": "duplicate key", "details": None, "hint": None})
    with pytest.raises(DataRuleError) as error:
        SupabaseStore().insert(TABLES["terms"], [{"term_uuid": "t1"}])
    assert error.value.status_code == 422


def test_permission_error_is_service_unavailable(requests):
    _, reply = requests
    reply.update(status=403, json={"code": "42501", "message": "permission denied", "details": None, "hint": None})
    with pytest.raises(SupabaseUnavailableError):
        SupabaseStore().select(TABLES["terms"])
