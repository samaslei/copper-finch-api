from uuid import uuid4

import pytest

from app import create_app
from logic.codes import OP_CODES
from logic.database import REQUEST_TIMEOUT, SupabaseRestStore
from logic.errors import ApiError
from logic.resources import get_resource

STUDENT_UUID = "00000000-0000-4000-8000-000000000001"
OTHER_STUDENT_UUID = "00000000-0000-4000-8000-000000000002"


class MemoryStore:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, dict[str, object]]] = {}
        self.fail_list = False

    def list_records(self, resource, student_uuid, limit, offset, include_archived):
        if self.fail_list:
            raise RuntimeError("private database detail")
        rows = list(self.records.get(resource.name, {}).values())
        if resource.owner_scoped:
            rows = [row for row in rows if row.get("student_uuid") == student_uuid]
        if not include_archived:
            rows = [row for row in rows if row.get("archived_at") is None]
        page = rows[offset : offset + limit]
        return page, len(rows) > offset + limit

    def batch_upsert(self, resource, student_uuid, items):
        table = self.records.setdefault(resource.name, {})
        for item in items:
            table[item[resource.key_column]] = {
                **table.get(item[resource.key_column], {}),
                **item,
            }
        return [table[item[resource.key_column]] for item in items]


@pytest.fixture
def api():
    store = MemoryStore()
    app = create_app(
        {
            "TESTING": True,
            "CORS_ALLOWED_ORIGINS": frozenset({"https://client.example"}),
            "AUTH_STUB_TOKENS": {"test-token": STUDENT_UUID},
        },
        store=store,
    )
    return app.test_client(), store


def assert_envelope(response):
    body = response.get_json()
    assert set(body) == {"data", "feedback"}
    assert set(body["feedback"]) == {"opCode", "message"}
    assert isinstance(body["feedback"]["message"], str)
    return body


def test_health_is_public_and_uses_envelope(api):
    client, _ = api
    response = client.get("/api/health")

    body = assert_envelope(response)
    assert response.status_code == 200
    assert body["data"] == {"status": "ok"}
    assert body["feedback"]["opCode"] == OP_CODES["success"]


def test_not_found_and_preflight_use_envelopes(api):
    client, _ = api
    missing = client.get("/not-a-route")
    preflight = client.options("/api/health")

    assert assert_envelope(missing)["feedback"]["opCode"] == OP_CODES["not_found"]
    assert assert_envelope(preflight)["feedback"]["opCode"] == OP_CODES["success"]


def test_cors_allows_only_configured_origins(api):
    client, _ = api
    allowed = client.get(
        "/api/health",
        headers={"Origin": "https://client.example"},
    )
    denied = client.get(
        "/api/health",
        headers={"Origin": "https://other.example"},
    )

    assert allowed.headers["Access-Control-Allow-Origin"] == "https://client.example"
    assert "Access-Control-Allow-Origin" not in denied.headers


def test_session_requires_valid_bearer_token(api):
    client, _ = api
    assert client.get("/api/session").status_code == 401
    response = client.get(
        "/api/session",
        headers={"Authorization": "Bearer test-token"},
    )

    body = assert_envelope(response)
    assert body["data"]["studentUuid"] == STUDENT_UUID
    assert body["data"]["stub"] is True


def test_list_is_scoped_and_paged(api):
    client, store = api
    for owner in (STUDENT_UUID, STUDENT_UUID, STUDENT_UUID, OTHER_STUDENT_UUID):
        record_uuid = str(uuid4())
        store.records.setdefault("terms", {})[record_uuid] = {
            "term_uuid": record_uuid,
            "student_uuid": owner,
            "archived_at": None,
        }

    response = client.get(
        "/api/terms?limit=2&offset=0",
        headers={"Authorization": "Bearer test-token"},
    )
    body = assert_envelope(response)

    assert response.status_code == 200
    assert len(body["data"]["items"]) == 2
    assert body["data"]["page"] == {"limit": 2, "offset": 0, "hasMore": True}
    assert all(row["student_uuid"] == STUDENT_UUID for row in body["data"]["items"])


def test_batch_upsert_is_idempotent_and_assigns_owner(api):
    client, store = api
    subject_uuid = str(uuid4())
    body = {
        "items": [
            {
                "subject_uuid": subject_uuid,
                "term_uuid": str(uuid4()),
                "name": "Biology",
                "units": 3,
                "student_uuid": OTHER_STUDENT_UUID,
                "created_by": OTHER_STUDENT_UUID,
            }
        ]
    }
    headers = {"Authorization": "Bearer test-token"}

    first = client.post("/api/subjects/batch", json=body, headers=headers)
    second = client.post("/api/subjects/batch", json=body, headers=headers)

    assert first.status_code == second.status_code == 200
    assert len(store.records["subjects"]) == 1
    saved = store.records["subjects"][subject_uuid]
    assert saved["student_uuid"] == STUDENT_UUID
    assert saved["created_by"] == STUDENT_UUID
    assert assert_envelope(second)["data"]["count"] == 1


def test_batch_rejects_duplicate_ids_and_unsupported_fields(api):
    client, _ = api
    row_uuid = str(uuid4())
    headers = {"Authorization": "Bearer test-token"}
    duplicate = {
        "items": [
            {"term_uuid": row_uuid, "name": "Fall", "setup_uuid": str(uuid4())},
            {"term_uuid": row_uuid, "name": "Spring", "setup_uuid": str(uuid4())},
        ]
    }
    unknown_field = {
        "items": [
            {
                "term_uuid": str(uuid4()),
                "name": "Fall",
                "setup_uuid": str(uuid4()),
                "unexpected": True,
            }
        ]
    }

    assert client.post("/api/terms/batch", json=duplicate, headers=headers).status_code == 400
    assert client.post(
        "/api/terms/batch", json=unknown_field, headers=headers
    ).status_code == 400


def test_error_responses_hide_exception_details(api):
    client, store = api
    store.fail_list = True

    response = client.get(
        "/api/terms",
        headers={"Authorization": "Bearer test-token"},
    )
    body = assert_envelope(response)

    assert response.status_code == 500
    assert body["feedback"]["message"] == "The request could not be completed."
    assert "private database detail" not in response.get_data(as_text=True)


def test_public_grading_resources_are_read_only():
    resource = get_resource("grading_setups")

    assert resource is not None
    assert resource.owner_scoped is False
    assert resource.writable is False


def test_student_profile_write_uses_authenticated_uuid(api):
    client, store = api
    response = client.post(
        "/api/student_profiles/batch",
        json={"items": [{"timezone": "Asia/Manila"}]},
        headers={"Authorization": "Bearer test-token"},
    )

    assert response.status_code == 200
    assert store.records["student_profiles"][STUDENT_UUID]["student_uuid"] == STUDENT_UUID


class MockResponse:
    def __init__(self, value):
        self.content = b"[]"
        self.value = value

    def raise_for_status(self):
        return None

    def json(self):
        return self.value


class MockHttpSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, timeout, **kwargs):
        self.calls.append((method, url, timeout, kwargs))
        return next(self.responses)


def test_supabase_upsert_uses_stable_key_and_bounded_requests():
    row_uuid = str(uuid4())
    row = {
        "term_uuid": row_uuid,
        "student_uuid": STUDENT_UUID,
        "name": "Fall",
    }
    session = MockHttpSession(
        [
            MockResponse([]),
            MockResponse([row]),
            MockResponse([]),
            MockResponse([row]),
        ]
    )
    store = SupabaseRestStore(session)
    app = create_app(
        {
            "SUPABASE_URL": "https://supabase.example",
            "SUPABASE_SERVICE_ROLE_KEY": "test-key",
        }
    )
    resource = get_resource("terms")

    with app.app_context():
        first = store.batch_upsert(resource, STUDENT_UUID, [row])
        second = store.batch_upsert(resource, STUDENT_UUID, [row])

    writes = [call for call in session.calls if call[0] == "POST"]
    assert first == second == [row]
    assert len(writes) == 2
    assert all(call[2] == REQUEST_TIMEOUT for call in session.calls)
    assert all(call[3]["params"] == {"on_conflict": "term_uuid"} for call in writes)
    assert all(
        call[3]["headers"]["Prefer"]
        == "resolution=merge-duplicates,return=representation"
        for call in writes
    )


def test_supabase_upsert_rejects_another_students_existing_uuid():
    row_uuid = str(uuid4())
    session = MockHttpSession(
        [MockResponse([{"term_uuid": row_uuid, "student_uuid": OTHER_STUDENT_UUID}])]
    )
    store = SupabaseRestStore(session)
    app = create_app(
        {
            "SUPABASE_URL": "https://supabase.example",
            "SUPABASE_SERVICE_ROLE_KEY": "test-key",
        }
    )

    with app.app_context(), pytest.raises(ApiError) as error:
        store.batch_upsert(
            get_resource("terms"),
            STUDENT_UUID,
            [{"term_uuid": row_uuid, "student_uuid": STUDENT_UUID}],
        )

    assert error.value.status_code == 409
    assert error.value.op_code == OP_CODES["conflict"]
    assert len(session.calls) == 1
