"""Shared fixtures: an in-memory store that mirrors SupabaseStore's methods."""

import itertools
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app import create_app
from logic.registry import TABLES

STUDENT = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
ADMIN = "00000000-0000-4000-8000-0000000000ad"
SETUP = "10000000-0000-4000-8000-000000000001"
SUPPORTED = ["1.00", "1.25", "1.50", "1.75", "2.00", "2.25", "2.50", "2.75", "3.00", "5.00"]


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def stamp(minute: int, second: int = 0) -> str:
    return f"2026-12-01T10:{minute:02d}:{second:02d}+00:00"


class MemoryStore:
    """Behaves like SupabaseStore against a dict of tables (rows keep a surrogate id)."""

    def __init__(self) -> None:
        self.tables = {name: {} for name in TABLES}
        self.ids = itertools.count(1)
        self.writes = 0
        self.users = {STUDENT, OTHER, ADMIN}  # real Supabase Auth users

    # helpers for tests
    def add(self, table: str, **row):
        spec = TABLES[table]
        row.setdefault(spec.key, str(uuid4()))
        row.setdefault("created_at", stamp(0))
        row.setdefault("updated_at", stamp(0))
        if spec.has_archives:
            row.setdefault("archived_at", None)
        row["id"] = next(self.ids)
        self.tables[table][row[spec.key]] = row
        return row

    def ping(self):
        return None

    def delete_user(self, student_uuid):
        """Mimics deleting the auth user: the trigger and cascade remove every owned row."""
        if student_uuid not in self.users:
            return False
        self.users.discard(student_uuid)
        for name, spec in TABLES.items():
            if spec.owner_column:
                self.tables[name] = {k: r for k, r in self.tables[name].items()
                                     if r.get(spec.owner_column) != student_uuid}
        return True

    def _filter(self, spec, owner, eq, in_, live_only):
        rows = list(self.tables[spec.name].values())
        if owner is not None and spec.owner_column:
            rows = [r for r in rows if r.get(spec.owner_column) == owner]
        for column, value in (eq or {}).items():
            rows = [r for r in rows if r.get(column) == value]
        for column, values in (in_ or {}).items():
            values = set(values)
            rows = [r for r in rows if r.get(column) in values]
        if live_only and spec.has_archives:
            rows = [r for r in rows if r.get("archived_at") is None]
        return sorted(rows, key=lambda r: (ts(r["updated_at"]), r[spec.key]))

    def select(self, spec, *, owner=None, eq=None, in_=None, live_only=False, limit=100, offset=0):
        rows = self._filter(spec, owner, eq, in_, live_only)
        return [dict(r) for r in rows[offset : offset + limit]]

    def pull(self, spec, *, owner, since, after, limit):
        rows = self._filter(spec, owner, None, None, False)
        if since and after:
            rows = [
                r for r in rows
                if ts(r["updated_at"]) > ts(since)
                or (ts(r["updated_at"]) == ts(since) and r[spec.key] > after)
            ]
        elif since:
            rows = [r for r in rows if ts(r["updated_at"]) >= ts(since)]
        return [dict(r) for r in rows[:limit]]

    def count(self, spec, *, owner, live_only):
        return len(self._filter(spec, owner, None, None, live_only))

    def insert(self, spec, rows, *, ignore_duplicates=False):
        self.writes += 1
        saved = []
        for row in rows:
            if row[spec.key] in self.tables[spec.name] and ignore_duplicates:
                continue
            stored = {"id": next(self.ids), **row}
            if spec.has_archives:
                stored.setdefault("archived_at", None)
            stored.setdefault("created_at", row["updated_at"])
            self.tables[spec.name][row[spec.key]] = stored
            saved.append(dict(stored))
        return saved

    def replace(self, spec, rows):
        self.writes += 1
        saved = []
        for row in rows:
            stored = self.tables[spec.name][row[spec.key]]
            stored.update(row)
            saved.append(dict(stored))
        return saved

    def update(self, spec, *, owner, eq, changes, null=(), live_only=True):
        self.writes += 1
        rows = self._filter(spec, owner, eq, None, live_only)
        rows = [r for r in rows if all(r.get(c) is None for c in null)]
        for row in rows:
            row.update(changes)
        return [dict(r) for r in rows]


@pytest.fixture
def store():
    memory = MemoryStore()
    memory.add("grading_setups", setup_uuid=SETUP, code="PH_STANDARD_1_5",
               name="Philippine 1.00-5.00 standard", scale_min="1.00", scale_max="5.00",
               midterm_weight="0.4000", final_weight="0.6000", pass_grade="3.00",
               drp_excluded_from_gwa=True, inc_pending_in_gwa=False)
    for rank, value in enumerate(SUPPORTED, start=1):
        memory.add("grading_setup_grades", setup_uuid=SETUP, grade_value=value, sort_rank=rank)
    return memory


@pytest.fixture
def client(store):
    app = create_app(
        {
            "TESTING": True,
            "AUTH_STUB_TOKENS": {"student": STUDENT, "other": OTHER, "admin": ADMIN},
            "AUTH_ADMIN_UUIDS": frozenset({ADMIN}),
            "CORS_ALLOWED_ORIGINS": frozenset(),
            "COPPER_FINCH_WEB_PROXY_KEY": "",
            "COPPER_FINCH_API_PROXY_KEY": "",
            "ON_VERCEL": False,
        },
        store=store,
    )
    return app.test_client()


def auth(token: str = "student") -> dict:
    return {"Authorization": f"Bearer {token}"}


def body(response):
    data = response.get_json()
    assert set(data) == {"data", "feedback"}
    assert set(data["feedback"]) == {"opCode", "message"}
    return data
