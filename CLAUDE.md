# Copper Finch API

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
pytest
```

The local server listens on `http://127.0.0.1:5000`. Vercel deploys `app.py` through
`@vercel/python`; `vercel.json` routes all paths to the exported Flask `app`.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `SUPABASE_URL` | Supabase project URL. Also the issuer of student access tokens: their signatures are checked against `SUPABASE_URL/auth/v1/.well-known/jwks.json` (ES256/RS256 only, no shared secret). |
| `SUPABASE_KEY` | Server-only Supabase secret (`sb_secret_...`) or legacy `service_role` key. Publishable and anon keys are refused. Never expose it to clients or commit it. |
| `CORS_ALLOWED_ORIGINS` | Comma-separated exact HTTP(S) origins; wildcard origins are rejected. |
| `COPPER_FINCH_WEB_PROXY_KEY` | Shared with the web app. Every route except `/api/health` requires it in `X-Copper-Finch-Web-Proxy-Key` (compared with `hmac.compare_digest`), unless the request carries a valid Supabase Auth access token (the Android app); otherwise a `403 FORBIDDEN` envelope, or `401` for an expired token. If unset, the guard is closed on Vercel (`VERCEL_ENV` set) and open locally. |
| `COPPER_FINCH_API_PROXY_KEY` | Shared with the web app. Sent in `X-Copper-Finch-Api-Proxy-Key` on every response to a request that carried the correct web key (including errors), so the web proxy can verify the back-end. Never sent to direct callers or on 403 refusals, so it cannot be copied. |
| `AUTH_ADMIN_UUIDS` | Comma-separated student UUIDs allowed to use admin-only routes (`/api/admin/sync/<table>`). |
| `AUTH_STUB_TOKENS` | Development only, and only through the web proxy. JSON object mapping temporary bearer-token strings to student UUIDs, e.g. `{"local-token":"00000000-0000-4000-8000-000000000001"}`. Use secrets in deployment settings, not source control. |

Locally, variables load from `.env` (see `.env.example`) through python-dotenv. Every database
call goes through `supabase_client.py`: `get_supabase(require_server_key=True)` returns one cached
client per URL and key, and `run_read` / `run_write` send queries over HTTP/1.1 behind a shared
gate of 6 concurrent requests. A dropped read is retried once; a write is never retried.
`GET /api/health` runs one light query and returns a service-unavailable envelope when the
Supabase variables are missing or the database cannot be reached. Students sign in with Supabase Auth
(email one-time code); `logic/access.py` verifies the access token and uses its `sub` as the student UUID.
The stub token map is for local development only.

## API and implementation rules

The full route reference lives in `copper-finch-specs/Design/api/api-reference.md`; update it in
the same change as any route, payload, op code, or access rule.

- Every response uses `{data, feedback: {opCode, message}}`; operation codes live in
  `logic/codes.py`. Messages are client-safe and never include exception details.
- `logic/registry.py` is the single table registry: returned columns, client-writable columns,
  parent tables, and read/write access per table. Generated routes (`features/records.py`,
  `features/sync.py`) read it, so adding a table there exposes it everywhere with the same rules.
- One module per feature in `features/` (account, records, sync, grades, targets, terms, work_items,
  feedback), each a Flask blueprint registered in `features/__init__.py`. `app.py` keeps only
  configuration, CORS, error handlers, `/api/health`, and `/api/session`.
- Access is checked on the server for every request (`logic/access.py`); owner, `created_by`,
  and the surrogate `id` are never accepted from a client, and `id` is never returned.
- Sync (`logic/sync.py`): scoped pull with a `since`/`after` keyset cursor (archived rows
  included), push of 1–100 rows with last-write-wins on `updated_at` (a delete wins a tie, an
  older write returns the stored row), orphans skipped and reported, repeats idempotent.
  A table's row rule (`check` in the registry, `logic/table_rules.py`) runs on the row as it
  would be stored; a row that breaks it is reported `invalid` instead of failing the batch.
- Grade math (`logic/grading.py`) uses `Decimal` and rounds half-up to two decimals.
- Keep each request bounded (one page, one batch, at most `MAX_CALCULATION_ROWS` rows read for a
  calculation) to stay within Vercel Hobby's 10-second function limit.
- Add and run pytest coverage with the database mocked (`tests/conftest.py` has an in-memory
  store). Do not return or log credentials.
