from conftest import OTHER, STUDENT, auth, body
from test_features import subject, term  # noqa: F401 (term is a fixture)
from logic.registry import TABLES


def owned(store, uuid):
    return sum(1 for name, spec in TABLES.items() if spec.owner_column
               for r in store.tables[name].values() if r.get(spec.owner_column) == uuid)


def test_delete_removes_the_account_and_only_its_data(client, store, term):
    subject(store, term, "A", 3, grade_status="completed", midterm_grade="2.00", final_grade="1.50")
    other_term = store.add("terms", student_uuid=OTHER, name="Other", is_current=False)
    assert owned(store, STUDENT) > 0 and owned(store, OTHER) == 1

    response = client.post("/api/account/delete", json={"confirm": True}, headers=auth())

    assert response.status_code == 200 and body(response)["data"] == {"deleted": True}
    assert owned(store, STUDENT) == 0
    assert owned(store, OTHER) == 1 and other_term["term_uuid"] in store.tables["terms"]
    assert STUDENT not in store.users


def test_delete_needs_explicit_confirmation(client, store, term):
    for payload in (None, {}, {"confirm": "true"}, {"confirm": 1}, [True]):
        response = client.post("/api/account/delete", json=payload, headers=auth())
        assert response.status_code == 400
    assert STUDENT in store.users and owned(store, STUDENT) > 0


def test_delete_needs_sign_in(client, store):
    assert client.post("/api/account/delete", json={"confirm": True}).status_code == 401
    assert STUDENT in store.users


def test_delete_of_a_missing_account_is_404(client, store):
    store.users.discard(STUDENT)
    response = client.post("/api/account/delete", json={"confirm": True}, headers=auth())
    assert response.status_code == 404


def test_auth_errors_map_to_not_found_or_unavailable(monkeypatch):
    import pytest
    from supabase_auth.errors import AuthApiError

    import supabase_client

    def client_raising(status):
        class Admin:
            def delete_user(self, uuid):
                raise AuthApiError("x", status, None)

        class Client:
            class auth:
                admin = Admin()
        return Client()

    monkeypatch.setattr(supabase_client, "get_supabase", lambda **k: client_raising(404))
    assert supabase_client.delete_auth_user(STUDENT) is False
    monkeypatch.setattr(supabase_client, "get_supabase", lambda **k: client_raising(500))
    with pytest.raises(supabase_client.SupabaseUnavailableError):
        supabase_client.delete_auth_user(STUDENT)
