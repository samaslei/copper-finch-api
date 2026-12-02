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
| `SUPABASE_URL` | Supabase project URL. |
| `SUPABASE_KEY` | Server-only Supabase secret (`sb_secret_...`) or legacy `service_role` key. Publishable and anon keys are refused. Never expose it to clients or commit it. |
| `CORS_ALLOWED_ORIGINS` | Comma-separated exact HTTP(S) origins; wildcard origins are rejected. |
| `COPPER_FINCH_WEB_PROXY_KEY` | Shared with the web app. Every route except `/api/health` requires it in `X-Copper-Finch-Web-Proxy-Key` (compared with `hmac.compare_digest`); otherwise a `403 FORBIDDEN` envelope. If unset, the guard is closed on Vercel (`VERCEL_ENV` set) and open locally. |
| `COPPER_FINCH_API_PROXY_KEY` | Shared with the web app. Sent on every response in `X-Copper-Finch-Api-Proxy-Key` so the web proxy can verify the back-end. |
| `AUTH_STUB_TOKENS` | JSON object mapping temporary bearer-token strings to student UUIDs, e.g. `{"local-token":"00000000-0000-4000-8000-000000000001"}`. Use secrets in deployment settings, not source control. |

Locally, variables load from `.env` (see `.env.example`) through python-dotenv. Every database
call goes through `supabase_client.py`: `get_supabase(require_server_key=True)` returns one cached
client per URL and key, and `run_read` / `run_write` send queries over HTTP/1.1 behind a shared
gate of 6 concurrent requests. A dropped read is retried once; a write is never retried.
`GET /api/health` runs one light query and returns a service-unavailable envelope when the
Supabase variables are missing or the database cannot be reached. The token map is a
development stub, not production authentication; replace it when sign-in is specified.

## API and implementation rules

- Every response uses `{data, feedback: {opCode, message}}`; operation codes live in
  `logic/codes.py`. Messages are client-safe and never include exception details.
- Routes stay in `app.py`; shared authentication, database, envelope, resource, and settings
  logic stays in small `logic/` modules.
- `GET /api/health` is public. `GET /api/session` and student resources require a configured
  bearer token. Grading setup reads are public and read-only.
- `GET /api/<resource>?limit=50&offset=0` returns `data.items` and `data.page`; batch writes use
  `POST /api/<resource>/batch` with `{"items":[...]}` and return the saved items and count.
- List routes accept `limit` (1-100) and `offset` (0-10,000), return a page envelope, and omit
  archived rows unless `includeArchived=true`. Requests to Supabase use bounded timeouts.
- Batch writes accept 1–100 rows. Each row uses its schema UUID as its stable identity; upserts
  on that key make identical retries idempotent. Deletes are soft deletes via `archived_at`.
- Student ownership and creator attribution are assigned from the authenticated stub session,
  never trusted from the request body. Surrogate IDs and attribution fields are not client-writable.
- Keep each API operation bounded to one page or one batch, with no unbounded work or retry loop,
  to stay within Vercel Hobby's 10-second function limit.
- Add and run pytest coverage with the database mocked. Do not return or log credentials.
