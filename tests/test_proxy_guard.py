import pytest

from app import create_app
from logic.codes import OP_CODES
from logic.proxy_guard import API_KEY_HEADER, WEB_KEY_HEADER

WEB_KEY = "a" * 64
API_KEY = "b" * 64
STUDENT_UUID = "00000000-0000-4000-8000-000000000001"
AUTH = {"Authorization": "Bearer test-token"}


class Store:
    def ping(self):
        return None

    def list_records(self, resource, student_uuid, limit, offset, include_archived):
        return [], False


def make_client(web_key=WEB_KEY, api_key=API_KEY, on_vercel=False):
    app = create_app(
        {
            "TESTING": True,
            "AUTH_STUB_TOKENS": {"test-token": STUDENT_UUID},
            "COPPER_FINCH_WEB_PROXY_KEY": web_key,
            "COPPER_FINCH_API_PROXY_KEY": api_key,
            "ON_VERCEL": on_vercel,
        },
        store=Store(),
    )
    return app.test_client()


def test_missing_web_key_is_refused_with_403_envelope():
    response = make_client().get("/api/session", headers=AUTH)
    body = response.get_json()

    assert response.status_code == 403
    assert body["data"] is None
    assert body["feedback"]["opCode"] == OP_CODES["forbidden"]
    assert body["feedback"]["opCode"] != OP_CODES["unauthorized"]


def test_wrong_web_key_is_refused():
    response = make_client().get(
        "/api/session", headers={**AUTH, WEB_KEY_HEADER: "c" * 64}
    )
    assert response.status_code == 403


def test_right_web_key_passes_and_api_key_is_returned():
    response = make_client().get(
        "/api/session", headers={**AUTH, WEB_KEY_HEADER: WEB_KEY}
    )
    assert response.status_code == 200
    assert response.headers[API_KEY_HEADER] == API_KEY


def test_api_key_is_never_sent_to_direct_callers():
    client = make_client()
    refused = client.get("/api/session", headers=AUTH)
    wrong = client.get("/api/session", headers={**AUTH, WEB_KEY_HEADER: "c" * 64})
    open_health = client.get("/api/health")

    assert refused.status_code == wrong.status_code == 403
    assert API_KEY_HEADER not in refused.headers
    assert API_KEY_HEADER not in wrong.headers
    assert open_health.status_code == 200
    assert API_KEY_HEADER not in open_health.headers


def test_api_key_is_sent_on_every_proxied_response_including_errors():
    client = make_client()
    proxied = {WEB_KEY_HEADER: WEB_KEY}
    for response in (
        client.get("/api/session", headers={**AUTH, **proxied}),  # 200
        client.get("/api/session", headers=proxied),               # 401 from the app
        client.get("/api/no_such_table", headers={**AUTH, **proxied}),  # 404
        client.get("/api/health", headers=proxied),
    ):
        assert response.headers[API_KEY_HEADER] == API_KEY


def test_api_key_is_sent_in_local_mode_without_a_web_key():
    response = make_client(web_key="").get("/api/session", headers=AUTH)
    assert response.headers[API_KEY_HEADER] == API_KEY


def test_api_key_is_not_sent_on_vercel_when_web_key_is_unset():
    response = make_client(web_key="", on_vercel=True).get("/api/session", headers=AUTH)
    assert response.status_code == 403
    assert API_KEY_HEADER not in response.headers


def test_health_stays_open_without_key():
    assert make_client().get("/api/health").status_code == 200


@pytest.mark.parametrize("on_vercel,status", [(True, 403), (False, 200)])
def test_unset_key_is_closed_on_vercel_and_open_locally(on_vercel, status):
    client = make_client(web_key="", on_vercel=on_vercel)
    assert client.get("/api/session", headers=AUTH).status_code == status
