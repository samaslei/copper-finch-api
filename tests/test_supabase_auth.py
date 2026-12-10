"""Supabase Auth access tokens: the Android app's way past the web-proxy guard."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app import create_app
from logic import access
from logic.codes import OP_CODES
from logic.proxy_guard import API_KEY_HEADER

URL = "https://project.supabase.co"
STUDENT = "00000000-0000-4000-8000-0000000000aa"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


class Store:
    def ping(self):
        return None


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(access, "_signing_key", lambda url, token: KEY.public_key())
    app = create_app({"TESTING": True, "SUPABASE_URL": URL, "AUTH_STUB_TOKENS": {},
                      "COPPER_FINCH_WEB_PROXY_KEY": "a" * 64,
                      "COPPER_FINCH_API_PROXY_KEY": "b" * 64}, store=Store())
    return app.test_client()


def token(key=KEY, alg="ES256", **overrides):
    claims = {"sub": STUDENT, "aud": "authenticated", "iss": f"{URL}/auth/v1",
              "exp": int(time.time()) + 600, "role": "authenticated"}
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)


def session(client, value):
    return client.get("/api/session", headers={"Authorization": f"Bearer {value}"})


def test_valid_token_passes_without_web_key_and_names_the_student(client):
    response = session(client, token())
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["studentUuid"] == STUDENT and data["stub"] is False
    assert API_KEY_HEADER not in response.headers  # the API key stays web-only


def test_expired_token_gets_401_so_the_app_can_refresh(client):
    response = session(client, token(exp=int(time.time()) - 60))
    assert response.status_code == 401
    assert response.get_json()["feedback"]["opCode"] == OP_CODES["unauthorized"]


@pytest.mark.parametrize("bad", [
    {"key": OTHER_KEY},                       # signed by someone else
    {"aud": "anon"},                          # not a signed-in user
    {"iss": "https://evil.supabase.co/auth/v1"},
    {"sub": "not-a-uuid"},
    {"exp": None},                            # no expiry
    {"sub": None},
])
def test_forged_or_incomplete_tokens_are_refused(client, bad):
    response = session(client, token(**bad))
    assert response.status_code == 403
    assert API_KEY_HEADER not in response.headers


def test_symmetric_token_is_refused(client):
    # HS256 signed with the public key bytes is the classic algorithm-confusion attack.
    response = session(client, jwt.encode(
        {"sub": STUDENT, "aud": "authenticated", "iss": f"{URL}/auth/v1",
         "exp": int(time.time()) + 600}, "s" * 32, algorithm="HS256"))
    assert response.status_code == 403


def test_unsigned_token_is_refused(client):
    unsigned = jwt.encode({"sub": STUDENT, "aud": "authenticated", "iss": f"{URL}/auth/v1",
                           "exp": int(time.time()) + 600}, None, algorithm="none")
    assert session(client, unsigned).status_code == 403


def test_unreachable_signing_keys_give_503_not_signed_out(client, monkeypatch):
    def down(url, value):
        raise jwt.PyJWKClientConnectionError("down")
    monkeypatch.setattr(access, "_signing_key", down)
    assert session(client, token()).status_code == 503


def test_without_supabase_url_tokens_are_not_checked(monkeypatch):
    called = []
    monkeypatch.setattr(access, "_signing_key", lambda *a: called.append(a))
    app = create_app({"TESTING": True, "SUPABASE_URL": "", "AUTH_STUB_TOKENS": {},
                      "COPPER_FINCH_WEB_PROXY_KEY": "a" * 64}, store=Store())
    assert session(app.test_client(), token()).status_code == 403
    assert called == []
