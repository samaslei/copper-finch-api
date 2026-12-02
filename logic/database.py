from typing import Any

from logic.codes import OP_CODES
from logic.errors import ApiError
from supabase_client import get_supabase, run_read, run_write


class SupabaseStore:
    """Database access for the API. Every call goes through supabase_client."""

    def ping(self) -> None:
        client = get_supabase(require_server_key=True)
        run_read(client.table("grading_setups").select("setup_uuid").limit(1))

    def list_records(
        self,
        resource: Any,
        student_uuid: str | None,
        limit: int,
        offset: int,
        include_archived: bool,
    ) -> tuple[list[dict[str, Any]], bool]:
        client = get_supabase(require_server_key=True)
        query = (
            client.table(resource.table)
            .select("*")
            .order("updated_at")
            .order(resource.key_column)
            .range(offset, offset + limit - 1)
        )
        if resource.owner_scoped:
            query = query.eq("student_uuid", student_uuid)
        if resource.has_archives and not include_archived:
            query = query.is_("archived_at", "null")
        rows = run_read(query).data or []
        return rows, len(rows) == limit

    def batch_upsert(
        self,
        resource: Any,
        student_uuid: str,
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        client = get_supabase(require_server_key=True)
        identifiers = [item[resource.key_column] for item in items]

        if resource.owner_scoped and resource.key_column != "student_uuid":
            existing = run_read(
                client.table(resource.table)
                .select(f"{resource.key_column},student_uuid")
                .in_(resource.key_column, identifiers)
            ).data or []
            if any(row.get("student_uuid") != student_uuid for row in existing):
                raise ApiError(
                    OP_CODES["conflict"],
                    "One or more records cannot be changed.",
                    409,
                )

        written = run_write(
            client.table(resource.table).upsert(
                items, on_conflict=resource.key_column
            )
        ).data
        return written or []
