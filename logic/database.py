from typing import Any
from urllib.parse import quote

import requests

from logic.codes import OP_CODES
from logic.errors import ApiError

REQUEST_TIMEOUT = (1.0, 3.0)


class StoreError(ApiError):
    def __init__(self, internal_message: str = "Supabase data service unavailable.") -> None:
        super().__init__(
            OP_CODES["service_unavailable"],
            "The data service is temporarily unavailable.",
            503,
        )
        self.args = (internal_message,)


class SupabaseRestStore:
    def __init__(self, session: Any | None = None) -> None:
        self._session = session or requests.Session()

    def list_records(
        self,
        resource: Any,
        student_uuid: str | None,
        limit: int,
        offset: int,
        include_archived: bool,
    ) -> tuple[list[dict[str, Any]], bool]:
        params: dict[str, str] = {
            "select": "*",
            "limit": str(limit),
            "offset": str(offset),
            "order": f"updated_at.asc,{resource.key_column}.asc",
        }
        if resource.owner_scoped:
            params["student_uuid"] = f"eq.{student_uuid}"
        if resource.has_archives and not include_archived:
            params["archived_at"] = "is.null"
        rows = self._request("GET", resource.table, params=params)
        if not isinstance(rows, list):
            raise StoreError()
        return rows, len(rows) == limit

    def batch_upsert(
        self,
        resource: Any,
        student_uuid: str,
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        url, headers = self._connection()
        identifiers = [item[resource.key_column] for item in items]

        if resource.owner_scoped and resource.key_column != "student_uuid":
            existing = self._request(
                "GET",
                resource.table,
                params={
                    "select": f"{resource.key_column},student_uuid",
                    resource.key_column: f"in.({','.join(identifiers)})",
                },
            )
            if not isinstance(existing, list) or any(
                row.get("student_uuid") != student_uuid for row in existing
            ):
                raise ApiError(
                    OP_CODES["conflict"],
                    "One or more records cannot be changed.",
                    409,
                )

        response = self._send(
            "POST",
            f"{url}/rest/v1/{quote(resource.table, safe='')}",
            params={"on_conflict": resource.key_column},
            json=items,
            headers={
                **headers,
                "Prefer": "resolution=merge-duplicates,return=representation",
            },
        )
        if not isinstance(response, list):
            raise StoreError()
        return response

    def _request(
        self,
        method: str,
        table: str,
        params: dict[str, str],
    ) -> Any:
        url, headers = self._connection()
        return self._send(
            method,
            f"{url}/rest/v1/{quote(table, safe='')}",
            params=params,
            headers=headers,
        )

    def _connection(self) -> tuple[str, dict[str, str]]:
        from flask import current_app

        url = current_app.config.get("SUPABASE_URL", "").rstrip("/")
        key = current_app.config.get("SUPABASE_SERVICE_ROLE_KEY", "")
        if not url or not key:
            raise StoreError(
                "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required."
            )
        return url, {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    def _send(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            response = self._session.request(
                method,
                url,
                timeout=REQUEST_TIMEOUT,
                **kwargs,
            )
            response.raise_for_status()
            if not response.content:
                return []
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise StoreError(str(exc)) from exc
