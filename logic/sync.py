"""Synchronization rules shared by every table in the registry.

Pull:  rows the account may see, changed since a cursor, oldest change first. Archived
       rows (tombstones) are included so deletions reach every client.
Push:  at most 100 rows. Rows are matched by uuid only. A row is written only when its
       updated_at is newer than the stored copy (a delete also wins a tie); otherwise the
       stored row is returned. A row whose parent has not arrived is skipped and reported.
       A row that breaks its table's rule (registry `check`), judged on the row as it
       would be stored, is reported invalid and not written.
       Owner and creator are stamped from the session, never taken from the client.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from logic.access import Account
from logic.codes import OP_CODES
from logic.errors import ApiError
from logic.registry import SERVER_COLUMNS, SYNC_TABLES, TABLES, TableSpec, public_row
from logic.validation import invalid, iso, parse_timestamp, parse_uuid

MAX_PUSH_ROWS = 100
MAX_PULL_ROWS = 100


def pull(
    store: Any,
    spec: TableSpec,
    owner: str | None,
    since: str | None,
    after: str | None,
    limit: int,
) -> dict[str, Any]:
    if after and not since:
        raise invalid("after requires since.")
    since_iso = iso(parse_timestamp(since, "since")) if since else None
    after_uuid = parse_uuid(after, "after") if after else None
    rows = store.pull(spec, owner=owner, since=since_iso, after=after_uuid, limit=limit + 1)
    page = [public_row(spec, row) for row in rows[:limit]]
    has_more = len(rows) > limit
    next_cursor = None
    if page:
        next_cursor = {"since": page[-1]["updated_at"], "after": page[-1][spec.key]}
    elif since_iso:
        next_cursor = {"since": since_iso, "after": after_uuid}
    return {
        "items": page,
        "page": {"limit": limit, "hasMore": has_more, "next": next_cursor},
    }


def counts(store: Any, account: Account) -> dict[str, Any]:
    """Live and total row counts per table, scoped to the account."""

    def count_table(name: str) -> tuple[str, dict[str, int]]:
        spec = TABLES[name]
        owner = account.student_uuid if spec.owner_scoped else None
        total = store.count(spec, owner=owner, live_only=False)
        live = store.count(spec, owner=owner, live_only=True) if spec.has_archives else total
        return name, {"live": live, "total": total}

    # Run in parallel (the database gate caps it at 6) to stay well under 10 s.
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(count_table, SYNC_TABLES))


def push(store: Any, spec: TableSpec, account: Account, rows: Any) -> dict[str, Any]:
    if spec.write != "owner":
        raise ApiError(OP_CODES["forbidden"], "This table cannot be written through sync.", 403)
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_PUSH_ROWS:
        raise invalid(f"rows must contain between 1 and {MAX_PUSH_ROWS} records.")

    results: list[dict[str, Any] | None] = [None] * len(rows)
    candidates: list[tuple[int, dict[str, Any]]] = []
    seen: set[str] = set()
    for index, raw in enumerate(rows):
        try:
            row = _normalize(spec, raw, account)
        except ApiError as error:
            results[index] = _result(_raw_key(spec, raw), "invalid", message=error.public_message)
            continue
        if row[spec.key] in seen:
            results[index] = _result(row[spec.key], "invalid", message="Duplicate uuid in batch.")
            continue
        seen.add(row[spec.key])
        candidates.append((index, row))

    keys = [row[spec.key] for _, row in candidates]
    stored_rows = {
        r[spec.key]: r
        for r in store.select(spec, in_={spec.key: keys}, limit=max(len(keys), 1))
    } if keys else {}
    known_parents = _known_parents(store, spec, account, [row for _, row in candidates])

    inserts: list[tuple[int, dict[str, Any]]] = []
    replaces: list[tuple[int, dict[str, Any]]] = []
    for index, row in candidates:
        key = row[spec.key]
        stored = stored_rows.get(key)
        if stored is not None and spec.owner_column and stored.get(spec.owner_column) != account.student_uuid:
            results[index] = _result(key, "forbidden", message="This record cannot be changed.")
            continue
        missing = [
            parent.column
            for parent in spec.parents
            if row.get(parent.column) is not None
            and row[parent.column] not in known_parents[parent.column]
        ]
        if missing:
            results[index] = _result(
                key, "orphan", message="Parent record has not arrived yet.", missing=missing
            )
            continue
        if stored is not None and not _incoming_wins(row, stored):
            results[index] = _result(key, "unchanged", row=public_row(spec, stored))
            continue
        effective = row if stored is None else {**public_row(spec, stored), **row}
        if spec.check is not None:
            try:
                spec.check(effective)
            except ApiError as error:
                results[index] = _result(key, "invalid", message=error.public_message)
                continue
        if stored is None:
            if spec.owner_column:
                row[spec.owner_column] = account.student_uuid
                row["created_by"] = account.student_uuid
            inserts.append((index, row))
        else:
            replaces.append((index, effective))

    written = {
        r[spec.key]: r
        for r in store.insert(spec, [row for _, row in inserts], ignore_duplicates=True)
    }
    written.update(
        {r[spec.key]: r for r in store.replace(spec, [row for _, row in replaces])}
    )
    for index, row in inserts + replaces:
        saved = written.get(row[spec.key])
        if saved is None:
            # A concurrent request inserted the same uuid first; treat it as stored.
            results[index] = _result(row[spec.key], "unchanged")
        else:
            results[index] = _result(row[spec.key], "applied", row=public_row(spec, saved))

    summary = {status: 0 for status in ("applied", "unchanged", "orphan", "forbidden", "invalid")}
    for item in results:
        summary[item["status"]] += 1
    return {"results": results, "summary": summary}


def push_feedback(summary: dict[str, int]) -> tuple[str, str]:
    skipped = summary["orphan"] + summary["forbidden"] + summary["invalid"]
    if skipped:
        return OP_CODES["partial_success"], f"{skipped} record(s) were skipped; see results."
    return OP_CODES["success"], "Records synchronized."


def _normalize(spec: TableSpec, raw: Any, account: Account) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise invalid("Each record must be an object.")
    allowed = spec.writable_columns | {spec.key}
    unknown = set(raw) - allowed - SERVER_COLUMNS
    if unknown:
        raise invalid("The record contains columns that cannot be written: " + ", ".join(sorted(unknown)) + ".")
    row = {column: raw[column] for column in raw if column in allowed}
    if spec.key == spec.owner_column:
        row[spec.key] = account.student_uuid
    else:
        row[spec.key] = parse_uuid(raw.get(spec.key), spec.key)
    if "updated_at" not in row:
        raise invalid("updated_at is required.")
    for column in ("created_at", "updated_at", "archived_at"):
        if row.get(column) is not None:
            row[column] = iso(parse_timestamp(row[column], column))
    for parent in spec.parents:
        value = row.get(parent.column)
        if value is None:
            if not parent.nullable and parent.column in row:
                raise invalid(f"{parent.column} is required.")
        else:
            row[parent.column] = parse_uuid(value, parent.column)
    return row


def _known_parents(
    store: Any, spec: TableSpec, account: Account, rows: list[dict[str, Any]]
) -> dict[str, set[str]]:
    known: dict[str, set[str]] = {}
    for parent in spec.parents:
        values = sorted({row[parent.column] for row in rows if row.get(parent.column)})
        parent_spec = TABLES[parent.table]
        owner = account.student_uuid if parent_spec.owner_scoped else None
        found = store.select(
            parent_spec, owner=owner, in_={parent_spec.key: values}, limit=max(len(values), 1)
        ) if values else []
        known[parent.column] = {r[parent_spec.key] for r in found}
    return known


def _incoming_wins(row: dict[str, Any], stored: dict[str, Any]) -> bool:
    incoming = parse_timestamp(row["updated_at"], "updated_at")
    stored_at = parse_timestamp(stored["updated_at"], "updated_at")
    if incoming > stored_at:
        return True
    # A delete wins a same-timestamp tie with a live row.
    return (
        incoming == stored_at
        and row.get("archived_at") is not None
        and stored.get("archived_at") is None
    )


def _raw_key(spec: TableSpec, raw: Any) -> Any:
    return raw.get(spec.key) if isinstance(raw, dict) else None


def _result(key: Any, status: str, **extra: Any) -> dict[str, Any]:
    return {"uuid": key, "status": status, **extra}
