import base64
import json

import httpx
import pytest

import supabase_client
from app import create_app
from logic.codes import OP_CODES
from logic.database import SupabaseStore
from supabase_client import (
    SupabaseConfigError,
    SupabaseUnavailableError,
    get_supabase,
    is_server_key,
    run_read,
    run_write,
)

URL = "https://project.supabase.co"
SECRET_KEY = "sb_secret_test-only-value"


def make_jwt(role: str) -> str:
    def part(value: dict) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{part({'alg': 'HS256'})}.{part({'role': role})}.signature"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    supabase_client.reset_clients()
    yield
    supabase_client.reset_clients()


@pytest.fixture
def mocked_database(monkeypatch):
    """Route the Supabase HTTP client to an in-memory handler."""
    calls: list[httpx.Request] = []
    behaviour = {"drop": 0, "rows": [{"setup_uuid": "10000000-0000-4000-8000-000000000001"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if behaviour["drop"] > 0:
            behaviour["drop"] -= 1
            raise httpx.RemoteProtocolError("connection dropped", request=request)
        return httpx.Response(200, json=behaviour["rows"])

    def build_client() -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler), http2=False)

    monkeypatch.setattr(supabase_client, "_build_http_client", build_client)
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_KEY", SECRET_KEY)
    return calls, behaviour


@pytest.mark.parametrize("missing", ["SUPABASE_URL", "SUPABASE_KEY"])
def test_missing_variable_raises_plain_error(monkeypatch, missing):
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_KEY", SECRET_KEY)
    monkeypatch.delenv(missing)

    with pytest.raises(SupabaseConfigError) as error:
        get_supabase()

    assert str(error.value) == f"{missing} is not set."
    assert error.value.status_code == 503


def test_missing_variable_makes_health_return_envelope(monkeypatch):
    client = create_app({"TESTING": True}).test_client()
    response = client.get("/api/health")
    body = response.get_json()

    assert response.status_code == 503
    assert body["data"] is None
    assert body["feedback"]["opCode"] == OP_CODES["service_unavailable"]
    assert "SUPABASE" not in body["feedback"]["message"]


@pytest.mark.parametrize(
    "key",
    ["sb_publishable_abc123", make_jwt("anon"), make_jwt("authenticated"), "not-a-key"],
)
def test_server_key_required_refuses_other_keys(monkeypatch, key):
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_KEY", key)

    assert is_server_key(key) is False
    with pytest.raises(SupabaseConfigError):
        get_supabase(require_server_key=True)


@pytest.mark.parametrize("key", [SECRET_KEY, make_jwt("service_role")])
def test_server_keys_are_accepted(key):
    assert is_server_key(key) is True


def test_client_is_cached_per_url_and_key(mocked_database, monkeypatch):
    first = get_supabase(require_server_key=True)
    assert get_supabase(require_server_key=True) is first

    monkeypatch.setenv("SUPABASE_KEY", "sb_secret_another")
    assert get_supabase(require_server_key=True) is not first


def test_working_connection_health_query(mocked_database):
    calls, _ = mocked_database
    client = create_app({"TESTING": True}).test_client()

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.get_json()["data"] == {"status": "ok", "database": "ok"}
    assert len(calls) == 1
    request = calls[0]
    assert request.method == "GET"
    assert request.url.path == "/rest/v1/grading_setups"
    assert request.url.params["limit"] == "1"
    assert request.headers["apikey"] == SECRET_KEY


def test_dropped_read_is_retried_once(mocked_database):
    calls, behaviour = mocked_database
    behaviour["drop"] = 1
    client = get_supabase(require_server_key=True)

    result = run_read(client.table("grading_setups").select("setup_uuid").limit(1))

    assert len(calls) == 2
    assert result.data == behaviour["rows"]


def test_read_dropped_twice_fails(mocked_database):
    calls, behaviour = mocked_database
    behaviour["drop"] = 2
    client = get_supabase(require_server_key=True)

    with pytest.raises(SupabaseUnavailableError):
        run_read(client.table("grading_setups").select("setup_uuid"))
    assert len(calls) == 2


def test_dropped_write_is_never_retried(mocked_database):
    calls, behaviour = mocked_database
    behaviour["drop"] = 1
    client = get_supabase(require_server_key=True)

    with pytest.raises(SupabaseUnavailableError):
        run_write(client.table("terms").upsert([{"term_uuid": "x"}]))
    assert len(calls) == 1


def test_store_uses_supabase_client(mocked_database):
    calls, behaviour = mocked_database
    behaviour["rows"] = []
    SupabaseStore().ping()
    assert calls[0].url.path == "/rest/v1/grading_setups"
