# NyayaMitra AI — Build Status

This document summarizes what has been built for **Phase 1** (WhatsApp legal assistant for India) and the **production-hardening** pass applied afterward.

---

## 1. Product scope (Phase 1)

- **In scope:** Meta WhatsApp Cloud API webhook, async offload via Celery, Redis-backed conversation state, Together.ai (Llama 3.1 70B) with the NyayaMitra legal system prompt, outbound WhatsApp replies, PostgreSQL persistence of users / conversations / messages, Docker Compose for Postgres + Redis, Alembic migrations.
- **Explicitly out of scope:** RAG, pgvector, document generation, payments, voice, lawyer marketplace, mobile/web apps.

---

## 2. Technology stack

| Layer | Choice |
|--------|--------|
| API | FastAPI, Uvicorn, Pydantic v2 / `pydantic-settings` |
| Async HTTP | `httpx` (WhatsApp + Together.ai) |
| Tasks | Celery + Redis broker/backend |
| Cache / state | Redis 7 (`redis.asyncio`) |
| Database | PostgreSQL 16, SQLAlchemy 2 async, `asyncpg`, Alembic |
| LLM | Together.ai Chat Completions, `meta-llama/Llama-3.1-70B-Instruct` |
| Celery ↔ async | `asgiref.sync.async_to_sync` (no `asyncio.run` in workers) |

---

## 3. Repository layout

```
nyayamitra/
├── app/
│   ├── main.py
│   ├── core/
│   │   ├── config.py           # Settings from .env
│   │   └── structured_log.py  # JSON-style structured log lines
│   ├── api/v1/routes/
│   │   └── webhook.py        # GET/POST /api/v1/webhook/whatsapp
│   ├── whatsapp/
│   │   ├── states.py         # ConvState, OnboardingStep
│   │   ├── session.py        # Redis session get/save (7-day TTL)
│   │   ├── locks.py          # Per-user Redis lock wa:lock:{phone}
│   │   ├── rate_limit.py     # Daily cap wa:rl:{phone}:{date}
│   │   ├── router.py         # handle_incoming, send_main_menu wrapper
│   │   ├── sender.py         # send_text / send_buttons, chunking, retries
│   │   └── flows/
│   │       ├── onboarding.py
│   │       └── legal_chat.py
│   ├── workers/
│   │   ├── celery_app.py
│   │   ├── tasks.py          # process_whatsapp_message pipeline
│   │   └── errors.py        # TransientTaskError, NonRetryableTaskError
│   ├── services/
│   │   └── ai.py             # Together.ai, timeout, retry, fallback
│   └── db/
│       ├── database.py
│       ├── models.py
│       └── conversations.py
├── alembic/
├── docker-compose.yml
├── requirements.txt
├── .env.example
└── BUILD_STATUS.md           # (this file)
```

---

## 4. Phase 1 behavior (functional)

### 4.1 Webhook (`POST /api/v1/webhook/whatsapp`)

- Verifies **HMAC-SHA256** (`X-Hub-Signature-256`) when `WA_APP_SECRET` is set; skips verify only if secret is empty (dev convenience).
- Parses Meta payload defensively (`KeyError` / `IndexError` / `TypeError` → no message extracted).
- **Deduplication:** `SET wa:dedup:{message_id} NX EX` (TTL from `DEDUP_TTL_SECONDS`, default 300s).
- Enqueues **`process_whatsapp_message.delay(payload)`** — no DB, AI, or business logic in the route.
- Returns JSON: `{"status":"queued"}`, `{"status":"ignored"}`, or `{"status":"duplicate"}`.
- **GET** verification: `hub.mode`, `hub.verify_token`, `hub.challenge` vs `WA_VERIFY_TOKEN`.

### 4.2 Celery task (`app.workers.tasks.process_whatsapp_message`)

- Runs the full **async pipeline** via **`async_to_sync`** (avoids nested `asyncio` / Celery quirks).
- Payload includes at least: `from_phone`, `message_id`, `text`, `button_id` (interactive replies).
- **Per-user lock** (`wa:lock:{phone}`, 30s lock lease, ~25s acquire wait) so one phone is processed sequentially.
- **Daily rate limit:** key `wa:rl:{phone}:{UTC_YYYY-MM-DD}`, default **20** successful processed messages per day; idempotent increment per `message_id` via `wa:rl_incd:{message_id}` so Celery retries do not double-count.
- **Postgres:** `AsyncSessionLocal`, `handle_incoming`, commit; `OperationalError` / `DBAPIError` → **`TransientTaskError`** (Celery retry). Other handler exceptions → rollback, user apology text, no DB retry for that branch.
- **Retries:** `max_retries=3`, backoff countdown **`5 * (2 ** retries)`** (5s, 10s, 20s) on **`TransientTaskError`** only; **`NonRetryableTaskError`** for bad payload (missing phone / message id). **`celery.exceptions.Retry`** is re-raised so Celery’s retry mechanism works.

### 4.3 Redis session (conversation state)

- Key: `nyayamitra:session:{phone}`, TTL `SESSION_TTL_SECONDS` (default 7 days).
- Fields align with spec: `phone`, `state`, `language`, `conversation_id`, `message_count`, `user_id`, `onboarding_step`.
- States: **`new`** → **`onboarding`** → **`active_chat`** (Phase 1 only).

### 4.4 Onboarding (`flows/onboarding.py`)

1. **NEW:** bilingual greeting + **six** language buttons (WhatsApp max 3 buttons → **two** interactive messages: 3+3).
2. **ONBOARDING / await_lang:** language from button ids `lang_hi`, `lang_en`, etc.; then name prompt in chosen language.
3. **NAME:** upsert **users**, create **conversations**, set **active_chat**, send **main menu** (Legal Help / Get Document / Find Lawyer — **gen_doc** / **find_lawyer** are polite “coming soon” stubs in the router).

### 4.5 Legal Q&A (`flows/legal_chat.py` + `services/ai.py`)

- Persists user message, loads recent history, calls **Together.ai** with the **exact** NyayaMitra system prompt (citations, disclaimer, Indian law only, same language as user).
- Saves assistant message with optional `tokens_used` / `latency_ms`.
- Sends reply via WhatsApp with chunking (4000 chars per segment; API max 4096).
- **AI hardening:** request timeout (`AI_TIMEOUT_SECONDS`, default **15s**); **one retry** on transient HTTP (timeouts, connect errors, 5xx, 429); on failure returns fixed fallback: *“Sorry, I'm facing a temporary issue. Please try again.”* plus structured **`ai_call_*`** logs and `logger.exception` for stack traces.
- **legal_chat** wrapped in try/except: logs failure, attempts a generic apology if send still works.

### 4.6 WhatsApp sender (`whatsapp/sender.py`)

- Endpoint: `https://graph.facebook.com/v19.0/{PHONE_NUMBER_ID}/messages`.
- Interactive titles truncated to **20** characters.
- **One automatic retry** per HTTP POST on failure; logs **`message_sent`** / **`message_send_failed`**; final failure logs exception and re-raises so upstream can react.

### 4.7 Database

- **users:** `id` (UUID), `phone` (unique), `name`, `preferred_language`, `subscription_tier`, `created_at`, `is_active`.
- **conversations:** `id`, `user_id`, `session_id`, `channel`, `language`, `legal_category`, `status`, `total_messages`, timestamps.
- **messages:** `id`, `conversation_id`, `role`, `content`, `language`, `tokens_used`, `latency_ms`, `created_at`.
- Helpers: `upsert_user_by_phone`, `create_conversation`, `save_message`, `get_recent_history`, increment `total_messages` on new messages.

### 4.8 Migrations & Docker

- **Alembic:** async `env.py`, initial revision `001_initial` (tables above).
- **docker-compose.yml:** `postgres:16` (db `nyayamitra`, user/password from compose), `redis:7-alpine`; app runs on host (Uvicorn + Celery as documented in earlier setup).

---

## 5. Production hardening (second pass)

| Area | What was done |
|------|----------------|
| **Celery + asyncio** | Removed **`asyncio.run`**. Pipeline uses **`async_to_sync(_run_message_pipeline)`**. |
| **Ordering** | **`wa:lock:{phone}`** ensures sequential handling per user. |
| **AI** | Timeout, single retry on transient errors, fallback text, structured + exception logging. |
| **WhatsApp send** | Two attempts, structured logging, explicit failure logging. |
| **Rate limit** | **20 messages / day / phone** (UTC date bucket), configurable via `RATE_LIMIT_MESSAGES_PER_DAY`. |
| **Logging** | **`log_event`** emits JSON lines with `"event": "..."` for webhook, dedup, task lifecycle, AI, sends, lock/rate-limit failures. |
| **Webhook resilience** | Redis / enqueue failures → **503** + structured log (`redis_error`, `webhook_enqueue_failed`). |
| **Celery errors** | Typed **`TransientTaskError` / `NonRetryableTaskError`**, **`Retry`** not swallowed. |
| **Router / flows** | No change to public routes; business flows preserved. |

---

## 6. Redis key reference (current)

| Key pattern | Purpose |
|-------------|---------|
| `wa:dedup:{message_id}` | Webhook dedup (NX + TTL) |
| `wa:lock:{phone}` | Per-user processing lock |
| `wa:rl:{phone}:{YYYY-MM-DD}` | Daily processed-message counter (UTC) |
| `wa:rl_incd:{message_id}` | Idempotency for rate-limit increment |
| `nyayamitra:session:{phone}` | Conversation state JSON |

---

## 7. Environment variables (summary)

See **`.env.example`** for the full list. Notable additions vs minimal Phase 1:

- `AI_TIMEOUT_SECONDS` (default 15)
- `RATE_LIMIT_MESSAGES_PER_DAY` (default 20)
- `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` (separate Redis DBs recommended)

---

## 8. Operational checklist (local / staging)

1. `docker compose up -d` (Postgres + Redis)
2. Copy `.env.example` → `.env` and fill Meta + Together + DB/Redis URLs
3. `pip install -r requirements.txt`
4. `alembic upgrade head`
5. `celery -A app.workers.celery_app worker -l info`
6. `uvicorn app.main:app --host 0.0.0.0 --port 8000`
7. Expose HTTPS (e.g. ngrok) and register `https://.../api/v1/webhook/whatsapp` in Meta

---

## 9. Gaps & follow-ups (not bugs; future work)

- **Idempotency of full message processing** beyond rate-limit counter (Celery retry could theoretically re-run handler logic for the same message if DB committed mid-flight — rare; could add `wa:done:{message_id}` if needed).
- **Observability:** ship structured logs to ELK/Datadog/etc.; optional `/health` + readiness for K8s.
- **`together` PyPI package** is listed in requirements but the code path uses **httpx** to Together’s HTTP API (package optional).
- **Windows:** ensure scripts use `PYTHONPATH` / project root when running Celery/Uvicorn from non-package installs.

---

## 10. Version note

- **Phase 1 + hardening** as of the session that produced this tree: FastAPI webhook, Celery pipeline with locks and rate limits, Together.ai integration, Postgres persistence, and structured operational logging.

For architecture diagrams and narrative context, see the NyayaMitra architecture doc and SVG in the parent **NAYAMITRA** folder.
