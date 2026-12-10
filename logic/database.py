"""Database access. Every query goes through supabase_client (gate, retry rules)."""

from typing import Any, Iterable

from logic.registry import TableSpec
from supabase_client import delete_auth_user, get_supabase, run_read, run_write

# Upper bound for reads that feed a calculation (e.g. cumulative GWA), so a
# request stays bounded within the 10-second function limit.
MAX_CALCULATION_ROWS = 1000


def _quote(value: str) -> str:
    """Quote a value for a PostgREST logic filter (timestamps contain : and +)."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SupabaseStore:
    def _table(self, spec: TableSpec) -> Any:
        return get_supabase(require_server_key=True).table(spec.name)

    def delete_user(self, student_uuid: str) -> bool:
        return delete_auth_user(student_uuid)

    def ping(self) -> None:
        client = get_supabase(require_server_key=True)
        run_read(client.table("grading_setups").select("setup_uuid").limit(1))

    def select(
        self,
        spec: TableSpec,
        *,
        owner: str | None = None,
        eq: dict[str, Any] | None = None,
        in_: dict[str, Iterable[str]] | None = None,
        live_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        query = self._table(spec).select(spec.select)
        if owner is not None and spec.owner_column:
            query = query.eq(spec.owner_column, owner)
        for column, value in (eq or {}).items():
            query = query.eq(column, value)
        for column, values in (in_ or {}).items():
            values = list(values)
            if not values:
                return []
            query = query.in_(column, values)
        if live_only and spec.has_archives:
            query = query.is_("archived_at", "null")
        query = query.order("updated_at").order(spec.key).range(offset, offset + limit - 1)
        return run_read(query).data or []

    def pull(
        self,
        spec: TableSpec,
        *,
        owner: str | None,
        since: str | None,
        after: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Rows changed since a cursor, archived rows included, oldest change first."""
        query = self._table(spec).select(spec.select)
        if owner is not None and spec.owner_column:
            query = query.eq(spec.owner_column, owner)
        if since and after:
            stamp = _quote(since)
            query = query.or_(
                f"updated_at.gt.{stamp},and(updated_at.eq.{stamp},{spec.key}.gt.{after})"
            )
        elif since:
            query = query.gte("updated_at", since)
        query = query.order("updated_at").order(spec.key).limit(limit)
        return run_read(query).data or []

    def count(self, spec: TableSpec, *, owner: str | None, live_only: bool) -> int:
        query = self._table(spec).select(spec.key, count="exact", head=True)
        if owner is not None and spec.owner_column:
            query = query.eq(spec.owner_column, owner)
        if live_only and spec.has_archives:
            query = query.is_("archived_at", "null")
        return run_read(query).count or 0

    def insert(
        self,
        spec: TableSpec,
        rows: list[dict[str, Any]],
        *,
        ignore_duplicates: bool = False,
    ) -> list[dict[str, Any]]:
        """Insert new rows; columns left out take their database defaults."""
        if not rows:
            return []
        query = self._table(spec).upsert(
            rows,
            on_conflict=spec.key,
            ignore_duplicates=ignore_duplicates,
            default_to_null=False,
        )
        return run_write(query).data or []

    def replace(self, spec: TableSpec, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Overwrite existing rows. Each row must carry every returned column."""
        if not rows:
            return []
        query = self._table(spec).upsert(rows, on_conflict=spec.key)
        return run_write(query).data or []

    def update(
        self,
        spec: TableSpec,
        *,
        owner: str | None,
        eq: dict[str, Any],
        changes: dict[str, Any],
        null: tuple[str, ...] = (),
        live_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Update matching rows; `null` columns must still be NULL (conditional update)."""
        query = self._table(spec).update(changes)
        if owner is not None and spec.owner_column:
            query = query.eq(spec.owner_column, owner)
        for column, value in eq.items():
            query = query.eq(column, value)
        for column in null:
            query = query.is_(column, "null")
        if live_only and spec.has_archives:
            query = query.is_("archived_at", "null")
        return run_write(query).data or []
