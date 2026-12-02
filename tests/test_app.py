from uuid import uuid4

import pytest

from app import create_app
from logic.codes import OP_CODES
from logic.resources import get_resource

STUDENT_UUID = "00000000-0000-4000-8000-000000000001"
OTHER_STUDENT_UUID = "00000000-0000-4000-8000-000000000002"


class MemoryStore:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, dict[str, object]]] = {}
        self.fail_list = False
        self.ping_calls = 0

    def ping(self):
        self.ping_calls += 1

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
            "COPPER_FINCH_WEB_PROXY_KEY": "",
            "COPPER_FINCH_API_PROXY_KEY": "",
            "ON_VERCEL": False,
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
    assert body["data"] == {"status": "ok", "database": "ok"}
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
