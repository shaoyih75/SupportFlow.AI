# SupportFlow.AI

AI knowledge workflow platform for support teams. A FastAPI backend (Workspace + Ticket CRUD, JWT login, workspace RBAC, document upload to S3, Redis cache and rate limiting) and a Next.js + React frontend.

> **第一次搭建环境？先看 [新人上手指南（中文，逐步说明）](docs/onboarding.zh-CN.md)。** 每一步都写了要输入什么、成功时会看到什么、出错了怎么办。

## Getting started (new machine)

From an empty Mac to the app running at http://localhost:3000 in about 20–30 minutes (mostly downloads). You will use **three terminal windows**: one for database commands, one for the backend, one for the frontend.

### 0. Install the tools (once)

| Tool | Check | Need | Install |
|---|---|---|---|
| Git | `git --version` | any | `xcode-select --install` |
| Python | `python3 --version` | 3.11+ | `brew install python` |
| Node.js | `node -v` | 20.9+ | `brew install node` |
| Docker Desktop | `docker --version` | any | `brew install --cask docker-desktop` (details in [Database with Docker](#database-with-docker-step-by-step)) |
| TablePlus (optional) | | | `brew install --cask tableplus` |

After installing Docker Desktop, open it from Applications and wait until the whale icon in the menu bar stops animating. Then, in a **new** terminal:

```bash
docker run --rm hello-world     # prints "Hello from Docker!"
```

When Homebrew asks for `Password:`, type your Mac login password and press Enter. Nothing appears on screen while you type.

### 1. Get the code

```bash
cd ~/Documents/projects                      # any folder works
git clone https://github.com/shaoyih75/SupportFlow.AI.git
cd SupportFlow.AI
```

### 2. Start the database, S3 and Redis (terminal 1, project root)

```bash
docker compose up -d --wait                  # PostgreSQL + local S3 + Redis; first run downloads ~1 GB
docker compose ps                            # db, s3 and redis show (healthy)
```

### 3. Set up and start the backend (terminal 2, `backend/`)

```bash
cd ~/Documents/projects/SupportFlow.AI/backend
python3 -m venv .venv                        # virtual environment for this project
source .venv/bin/activate                    # the prompt now starts with (.venv)
pip install -r requirements.txt
cp .env.example .env                         # DATABASE_URL / TEST_DATABASE_URL
alembic upgrade head                         # create the seven tables
alembic current                              # shows: 0004 (head)
python -m app.seed                           # demo users (password123), workspaces, tickets (safe to re-run)
uvicorn app.main:app --reload --port 8000
```

Check: http://localhost:8000/docs shows the API docs.

Run `alembic upgrade head`, **not** `alembic revision --autogenerate`: the migration file already exists; `revision` is only for after you change `app/models.py`.

### 4. Start the frontend (terminal 3, `frontend/`)

```bash
cd ~/Documents/projects/SupportFlow.AI/frontend
npm install
npm run dev                                  # http://localhost:3000
```

The frontend calls `/api/*`, which Next.js proxies to `http://localhost:8000/api/*`, so the backend must be running.

### 5. Check that everything works

1. Log in as `alice@example.com` / `password123` (or click a demo account), open **Acme Support → Tickets**: 5 demo tickets are listed.
2. Create a ticket: it appears at the top.
3. In terminal 2 press `Ctrl + C`, start `uvicorn app.main:app --reload --port 8000` again, refresh the page: **the new ticket is still there**.
4. Open **Documents**, choose `backend/scripts/handbook.txt` and click **Upload**: the progress goes 1/3 → 2/3 → 3/3 and the card shows `UPLOADED`. **Download** returns the same file.
5. Run the tests (in `backend/` with `.venv` active; stop uvicorn first or use another terminal):

```bash
pytest -q                                    # 50 passed
```

### 6. Look at the tables in TablePlus (optional)

Create a new **PostgreSQL** connection:

| Field | Value |
|---|---|
| Host | `localhost` |
| Port | `5432` |
| User | `supportflow` |
| Password | `supportflow` |
| Database | `supportflow` |

Click **Test** (fields turn green), then **Connect**, and double-click `tickets`. Press `⌘ + R` to refresh after changing data in the app. A connection with Database `supportflow_test` shows the test database, which pytest wipes on every run.

Prefer the terminal? `docker compose exec db psql -U supportflow` opens a SQL shell (see [Step 5](#step-5-look-inside-the-database-optional) below).

### Every day after that

No installs, migrations or seeding needed; your data is still there.

```bash
# terminal 1, project root (Docker Desktop must be open)
docker compose up -d --wait

# terminal 2, backend/
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000

# terminal 3, frontend/
npm run dev
```

After pulling new code, also run `pip install -r requirements.txt` and `alembic upgrade head` (backend) and `npm install` (frontend) in case dependencies or migrations changed.

### Common errors

| Error | Cause | Fix |
|---|---|---|
| `command not found: docker` / `Cannot connect to the Docker daemon` | Docker Desktop not installed or not running | Open Docker, wait for the whale icon, open a new terminal |
| `Connection refused … port 5432` | The database container is not running | `docker compose up -d --wait db` in the project root |
| `No 'script_location' key found` | `alembic` was run outside `backend/` | `cd backend` first |
| `Target database is not up to date` | `alembic revision` was run instead of `upgrade` | Run `alembic upgrade head` |
| `command not found: alembic` / `uvicorn` / `pytest` | The virtual environment is not active | `source .venv/bin/activate` in `backend/` |
| `address already in use` on 8000 or 3000 | Another app uses the port | Stop it, or use `--port 8001` and start the frontend with `BACKEND_URL=http://localhost:8001 npm run dev` |
| The assistant answers "temporarily unavailable" (503) | The `redis` container is not running | `docker compose up -d --wait` |
| Creating a ticket fails with 500 after pulling new code | Migration `0004` has not run | `alembic upgrade head` in `backend/` |
| The sidebar shows "API offline" | The backend is not running | Start uvicorn in terminal 2 |
| Upload: "Cannot reach file storage" / `Could not connect to the endpoint URL: http://localhost:4566` | The `s3` container is not running | `docker compose up -d --wait` |
| Upload fails after restarting Docker; old documents can't be downloaded | The local S3 keeps files in memory only | Upload again (see [Local S3](#local-s3-for-development)) |

More Docker-specific problems: [Troubleshooting](#troubleshooting).

## Data mode

- **Workspaces, Tickets and registration**: FastAPI on **PostgreSQL** (SQLAlchemy 2.0 + Alembic). Data survives API and container restarts.
- **Documents**: file bytes in **S3**, metadata (filename, size, type, status) in PostgreSQL. See [Document upload](#document-upload-s3-presigned-post).
- **Redis**: short-lived copies of metadata and rate-limit counters. Losing it loses no business data. See [Redis](#redis-cache-rate-limit-idempotency).
- **AI Assistant**: a real, rate-limited endpoint whose answer is still mock; it only matches question words against uploaded filenames. Real retrieval arrives with the RAG lessons.
- **Login**: email + password → JWT access token, sent as `Authorization: Bearer <token>`. Demo users (password `password123`): `alice@example.com` (OWNER of Acme), `bob@example.com` (MEMBER of Acme, OWNER of his own workspace), `carol@example.com` (VIEWER of Acme). See [Permission model](#permission-model).

## Structure

```text
docker-compose.yml        # PostgreSQL 17 (+ supportflow_test database) a local S3 (LocalStack) and Redis
docker/s3-init.sh         # creates the S3 buckets and their CORS rule
backend/
  alembic/versions/       # 0001 core schema, 0002 auth + VIEWER role, 0003 documents for S3, 0004 idempotency keys
  app/
    main.py               # app, CORS, request id middleware, routers
    api/                  # Routers: HTTP → function calls, status codes
    schemas/              # Pydantic Create / Update / Response = API contract
    services/             # business rules, membership checks, transaction boundaries
    repositories/         # base.py (Protocols) + postgres.py (SQLAlchemy queries)
    models.py             # SQLAlchemy ORM models = how data is stored
    auth/security.py      # bcrypt password hashing, JWT create/decode
    cache/                # Redis: client, cache-aside (model_cache.py), rate limiter (rate_limit.py)
    storage/s3.py         # the only code that talks to S3: presigned POST, HeadObject, download links
    db/                   # Base, engine, Session, transaction()
    deps.py               # Depends(): current user (JWT), membership + role checks, services
    seed.py               # demo data with fixed ids
  scripts/upload_demo.py  # three-step upload from the command line (handbook.txt)
  tests/                  # integration tests against real PostgreSQL and the local S3
frontend/
  app/  components/  lib/api.ts
```

## Data model

```mermaid
erDiagram
    users ||--o{ workspace_members : "has"
    workspaces ||--o{ workspace_members : "has"
    users ||--o{ workspaces : "owns"
    workspaces ||--o{ documents : "contains"
    workspaces ||--o{ tickets : "contains"
    tickets ||--o{ messages : "contains"
    users |o--o{ messages : "writes"
    users |o--o{ documents : "uploads"

    users {
        uuid id PK
        string email UK
    }
    workspaces {
        uuid id PK
        uuid owner_user_id FK
    }
    workspace_members {
        uuid id PK
        uuid workspace_id FK
        uuid user_id FK
        string role
        string status
    }
    documents {
        uuid id PK
        uuid workspace_id FK
        uuid uploaded_by_user_id FK
        string filename
        string storage_key UK
        bigint size_bytes
        string status
    }
    tickets {
        uuid id PK
        uuid workspace_id FK
        string status
        string priority
    }
    messages {
        uuid id PK
        uuid ticket_id FK
        uuid author_user_id FK
    }
```

- **Workspace is the tenant boundary.** Documents and Tickets carry `workspace_id`; Messages inherit it through their Ticket (no second `workspace_id` that could disagree).
- **users ↔ workspaces is many-to-many** through `workspace_members`, which also stores `role` and `status`.
- `UNIQUE (workspace_id, user_id)` on `workspace_members` and `UNIQUE (email)` on `users` are enforced by PostgreSQL, so concurrent requests cannot create duplicates.

### Indexes and the query each one serves

| Index | Query |
|---|---|
| `tickets (workspace_id, status, created_at)` | `WHERE workspace_id = ? AND status = ? ORDER BY created_at DESC LIMIT n`, the filtered ticket list |
| `tickets (workspace_id, created_at)` | `WHERE workspace_id = ? ORDER BY created_at DESC LIMIT n`, the default list (no status filter) |
| `workspace_members (user_id)` | `WHERE user_id = ?`: "which workspaces am I in" (`GET /api/workspaces`) |
| `uq_workspace_member (workspace_id, user_id)` | Uniqueness, and also the membership check run on every workspace-scoped request |
| `documents (workspace_id, created_at)` | `WHERE workspace_id = ? ORDER BY created_at DESC`, the document list |

`messages` has no extra index yet: no API queries it so far.

## Permission model

Every workspace request answers four questions, in this order. The first "no" stops the request **before** any business logic or write runs.

| Step | Question | Where | Fails with |
|---|---|---|---|
| Authentication | Who are you? | `get_current_user`: verifies the JWT, loads the user by its `sub` | **401** missing / invalid / expired token |
| Membership | Do you belong to this workspace? | `require_workspace_member`: an **ACTIVE** row in `workspace_members` | **403** (also for an unknown workspace id, so ids can't be probed) |
| Authorization | May your role do this? | `require_workspace_role(...)` | **403** |
| Tenant isolation | Is the resource in this workspace? | `TicketRepository.get_in_workspace(workspace_id=, ticket_id=)`: one query with both ids | **404**: from your scope it does not exist |

**Identity comes only from the token.** The JWT's `sub` is the user id; it holds no roles. Roles and membership status are read from the database on every request, so removing or suspending a member takes effect immediately, not when their token expires (60 min). The API never trusts a `user_id`, `role` or workspace list sent by the client.

**Membership status:** only `ACTIVE` grants access. `INVITED`, `SUSPENDED` and `REMOVED` rows are kept for history but are refused.

**Roles (RBAC):**

| Action | OWNER | MEMBER | VIEWER |
|---|---|---|---|
| View the workspace, its tickets and members | ✅ | ✅ | ✅ |
| Create and update tickets | ✅ | ✅ | ❌ 403 |
| Delete tickets | ✅ | ❌ 403 | ❌ 403 |
| Upload documents | ✅ | ✅ | ❌ 403 |
| View and download documents | ✅ | ✅ | ✅ |
| Add or remove members | ✅ | ❌ 403 | ❌ 403 |

The table lives in one place, `app/deps.py` (`can_read`, `can_write_tickets`, `can_delete_tickets`, `can_manage_members`, `can_upload_documents`). The frontend hides controls a role can't use (VIEWER sees no create form or status menu; only OWNER sees Delete), but that is only for convenience: the API refuses the request anyway.

**IDOR, before and after.** Before: `GET /tickets/{ticket_id}` loaded the ticket by its global id, so any logged-in user who knew Bob's ticket id could read it (200). After: the route is `/workspaces/{workspace_id}/tickets/{ticket_id}`, membership is checked for `workspace_id`, and the query filters on both ids, so Alice gets 403 in Bob's workspace and 404 when she puts Bob's ticket id under her own workspace. To show the bug in class, start the API with `ENABLE_IDOR_DEMO=1`, which mounts the deliberately insecure `GET /api/demo/insecure/tickets/{ticket_id}` (off by default; a test checks it stays off).

**Token storage (frontend).** The demo keeps the token in `localStorage`. Production apps usually use a `Secure`, `HttpOnly`, `SameSite` cookie instead (scripts can't read it), which then also needs CSRF protection.

## Document upload (S3, presigned POST)

Uploading `handbook.txt` ends with the bytes in **S3** and one row in PostgreSQL's `documents` table, status `PENDING` → `UPLOADED`.

**Where things live.** S3 stores the file's bytes under a **storage key** (`workspaces/{workspace_id}/documents/{document_id}.txt`, chosen by the server, never the user's filename). PostgreSQL stores what we query and permission-check: which workspace, filename, type, size, status, who uploaded it. "All PDFs in this workspace" is a SQL query, not an S3 listing.

### Two ways to upload

**Proxy upload** (simple, not used here): every byte flows through FastAPI, so 5,000 users uploading 20 MB each means 100 GB through our API servers.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant S as S3
    B->>A: POST /upload (multipart, the whole file)
    A->>S: upload_fileobj (the whole file again)
    A-->>B: 201
```

**Presigned upload** (what we built): FastAPI only signs a short-lived permission and checks the result. The file goes from the browser straight to S3.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant D as PostgreSQL
    participant S as S3
    B->>A: 1. upload-init {filename, content_type, size_bytes}
    A->>A: membership + role check, allowed type, size ≤ 10 MiB
    A->>D: INSERT document (PENDING, storage_key)
    A-->>B: presigned POST {url, fields}, valid 5 min
    B->>S: 2. POST url + fields + file (bytes never touch FastAPI)
    S-->>B: 204 (or 400 too large / 403 wrong type)
    B->>A: 3. upload-complete
    A->>S: HeadObject (real size and type) + first bytes
    A->>D: UPDATE status = UPLOADED
    A-->>B: 200 document
```

The code follows the same layers as tickets: `api/documents.py` → `services/document_service.py` → `repositories/postgres.py` (`PostgresDocumentRepository`) + `storage/s3.py` (the only module that imports boto3).

### Document status

```text
PENDING ──upload + server verification──▶ UPLOADED   (next lesson: text extraction, chunks, embeddings)
   └──no file 10 min after the deadline──▶ EXPIRED ──a slow upload lands after all──▶ UPLOADED
```

upload-complete always asks S3 first; the clock only matters when the file is missing. A file that is there was accepted by S3 while the permission was valid, so it becomes `UPLOADED` however late `complete` is called. S3 checks the expiry when an upload *starts*, so a missing file is declared `EXPIRED` only after a 10-minute grace (`UPLOAD_GRACE`), and an `EXPIRED` row whose file shows up later still becomes `UPLOADED` instead of leaving an orphan.

### Never trust the client

| The client claims… | Checked by |
|---|---|
| the type (`.pdf` + `application/pdf`) | upload-init allow-list; S3 refuses a different `Content-Type` than signed (403); upload-complete reads the first bytes (`%PDF-`, or no NUL bytes for text) |
| the size | upload-init (≤ 10 MiB, else 422); S3 refuses > 10 MiB (`content-length-range`); upload-complete compares HeadObject's real size with the declared one |
| "the upload succeeded" | upload-complete asks S3 (HeadObject) instead of believing it |
| the workspace | it comes from the URL and goes through the Lesson 6 membership + role check, never from the body |
| the filename | display only; the server picks the storage key |

When upload-complete rejects a file it **deletes the object** and the document stays `PENDING`, so the client can upload again while the 5-minute permission is valid.

### Upload failure cases

| Case | What happens / how to handle it |
|---|---|
| A. Got the URL, never uploaded | Row stays `PENDING`. upload-complete after the expiry marks it `EXPIRED`. A scheduled cleanup job should do the same for rows nobody completes (homework) |
| B. S3 succeeded, our API never heard back | upload-complete is **idempotent**: calling it again re-checks S3 and returns the same result, never a second row |
| C. Two files called `handbook.pdf` | No conflict: each gets its own UUID storage key; `filename` is only for display |
| D. Same content uploaded twice | Detect with a SHA-256 checksum, per workspace (homework). An S3 ETag is not always the content's MD5 |
| E. Forged type or size | See the table above |
| F. Row deleted, file still in S3 (an orphan) | e.g. a deleted workspace (CASCADE removes rows, not objects). Needs a delete workflow or a periodic job comparing S3 keys with rows |

### Local S3 for development

`docker compose` runs **LocalStack**, a local emulator of the AWS S3 API, as the `s3` service on port 4566. The backend uses boto3 exactly as it would with AWS; only `S3_ENDPOINT_URL` differs. `docker/s3-init.sh` creates the buckets `supportflow-documents` (app) and `supportflow-documents-test` (pytest) and their **CORS** rule: the browser's direct POST to S3 is cross-origin, so S3 must allow `http://localhost:3000`.

The free LocalStack keeps files **in memory**: after `docker compose down` or a Docker restart, the files are gone but PostgreSQL still has the rows (case F in miniature). Upload again; real S3 is durable.

```bash
cd backend && python scripts/upload_demo.py                                   # the 3 steps from the command line
docker compose exec s3 awslocal s3 ls --recursive s3://supportflow-documents/  # files in S3
docker compose exec db psql -U supportflow -c "SELECT filename, storage_key, size_bytes, status FROM documents;"
```

**Switching to real AWS S3:** create a private bucket, add the same CORS rule (with your real frontend origin), then in `backend/.env` set `S3_ENDPOINT_URL=` (empty), `S3_BUCKET`, `S3_REGION`, remove the two `S3_*_KEY` lines and set `AWS_PROFILE`. No code changes.

## Redis: cache, rate limit, idempotency

Three mechanisms for three different problems: a **cache** avoids repeated reads, a **rate limit** avoids too many requests, **idempotency** avoids doing one operation twice.

| | Where | Mechanism | When Redis is down |
|---|---|---|---|
| Cache | `GET …/documents/{id}`, `GET /workspaces/{wid}` | cache-aside, 30 s TTL, deleted after a write commits | reads PostgreSQL (`X-Cache: BYPASS`) |
| Rate limit | `POST …/ai/answers` | one shared counter per user and workspace: 3 per 10 s | **503**: fail closed, because an unlimited paid call is worse than none |
| Idempotency | `POST …/tickets` | PostgreSQL `UNIQUE (workspace_id, actor_user_id, key)` | unaffected, it never used Redis |

**Cache.** Permission check → Redis → on a miss, PostgreSQL, then store. Permissions themselves are never cached, so removing a member works immediately.
- Every member shares the workspace entry, so it leaves out `role`, which differs per user.
- Upload-complete and download links read PostgreSQL directly: they make decisions based on the status.
- Deleting after the commit is not strict consistency. A reader that loaded the old row just before the commit can store it just after the delete; the TTL limits that to 30 seconds.

**Rate limit.** A Lua script runs `INCR` and `EXPIRE` as one step, so a crash in between cannot leave a counter that never expires. Only the first request sets the expiry. The window is fixed, so a burst across its boundary is possible. Rejected requests count; invalid (422) and forbidden (403) ones do not.

**Idempotency.** The client sends `Idempotency-Key: <uuid>`, new for each operation and reused for its retries.

| Request | Result |
|---|---|
| new key | 201, ticket created |
| same key, same body | 200, the original response, nothing created |
| same key, different body | 409 `IDEMPOTENCY_KEY_REUSED` |
| no key | 201 every time (no protection) |

The key, a hash of the request and the response are stored in `ticket_idempotency_keys` in the same transaction as the ticket. A separate table, because the ticket can be edited or deleted before a retry arrives. Redis `SET NX` would not be enough: if its key is lost after the ticket is committed, the retry creates a second one. Old keys are not cleaned up yet; a job could delete them after e.g. 24 hours.

### Health checks

| | Question | Redis down | PostgreSQL down |
|---|---|---|---|
| `GET /health/live` | Is the process responding? (no → restart) | 200 | 200 |
| `GET /health/ready` | Should it receive traffic? | 200 `degraded` | 503 `unavailable` |

### Try it

Define `API`, `WS_A` and `ALICE_TOKEN` as in [curl examples](#curl-examples), then:

```bash
AUTH="Authorization: Bearer $ALICE_TOKEN"; JSON="Content-Type: application/json"

# X-Cache: MISS, then HIT
for i in 1 2 3; do curl -si "$API/workspaces/$WS_A" -H "$AUTH" | grep -i x-cache; done
docker compose exec redis redis-cli TTL "sf:$WS_A:ws"

# 200 200 200 429
for i in 1 2 3 4; do curl -s -o /dev/null -w "%{http_code}\n" "$API/workspaces/$WS_A/ai/answers" \
  -H "$AUTH" -H "$JSON" -d '{"question": "What is our refund policy?"}'; done

# 201, then 200 with the same id
for i in 1 2; do curl -s -w " %{http_code}\n" "$API/workspaces/$WS_A/tickets" -H "$AUTH" -H "$JSON" \
  -H "Idempotency-Key: refund-82" -d '{"subject": "Refund", "priority": "HIGH"}'; done

# Redis outage: ready says degraded; repeat the commands above
docker compose stop redis
curl -i http://localhost:8000/health/ready
docker compose start redis
```

## Database with Docker (step by step)

PostgreSQL (and the local S3 and Redis) run in Docker containers, so everyone gets the same setup from one command. FastAPI and Next.js run directly on your machine.

### Step 1: Install Docker Desktop (once)

1. Download **Docker Desktop for Mac – Apple Silicon** from https://www.docker.com/products/docker-desktop/ (pick the Intel version only on an Intel Mac; check with `uname -m`: `arm64` = Apple Silicon).
   Or with Homebrew: `brew install --cask docker-desktop`. When it asks for `Password:`, type your Mac login password and press Enter. **Nothing appears on screen while you type**; that is normal.
2. Open **Docker** from Applications. Accept the terms; signing in is optional (you can skip it).
3. Wait until the whale icon in the menu bar stops animating. Docker must be running whenever you use `docker` commands.
4. Open a **new** terminal window and check:

```bash
docker --version
docker compose version
docker run --rm hello-world      # prints "Hello from Docker!"
```

### Step 2: Understand what `docker-compose.yml` sets up

| Setting | Value | What it does |
|---|---|---|
| `services: db` | | One service called `db`; `docker compose … db` refers to it |
| `image` | `postgres:17` | Official PostgreSQL 17 image, downloaded on first run (~150 MB) |
| `environment` | user / password / database = `supportflow` | Created automatically on first start. These must match `DATABASE_URL` in `backend/.env` |
| `ports` | `5432:5432` | Your Mac's port 5432 → the container's port 5432, so the app can connect to `localhost:5432` |
| `volumes: pgdata` | `/var/lib/postgresql/data` | **Named volume**: database files live outside the container, so they survive restarts |
| `volumes: postgres-init.sql` | `/docker-entrypoint-initdb.d/` | **Bind mount**: on the very first start, creates the `supportflow_test` database for pytest |
| `healthcheck` | `pg_isready` every 2s | Marks the container `healthy` once PostgreSQL actually accepts connections |

How the connection string maps to it:

```text
postgresql+psycopg://supportflow:supportflow@localhost:5432/supportflow
                     user        password    host      port  database
```

### Step 3: Start the database

Run from the project root (the folder that contains `docker-compose.yml`):

```bash
cd SupportFlow.AI
docker compose up -d --wait db     # -d: run in background; --wait: return only when healthy
docker compose ps                  # STATUS should show (healthy)
```

The first run prints something like:

```text
✔ Network supportflowai_default   Created
✔ Volume "supportflowai_pgdata"   Created
✔ Container supportflowai-db-1    Healthy
```

### Step 4: Create the tables and demo data

```bash
cd backend
source .venv/bin/activate
cp .env.example .env               # only the first time
alembic upgrade head               # runs the existing migration(s): creates the seven tables
python -m app.seed                 # demo users, workspaces and tickets (safe to re-run)
```

Use `alembic upgrade head` here, **not** `alembic revision --autogenerate`. `revision` writes a *new* migration file and is only needed after you change `app/models.py`.

### Step 5: Look inside the database (optional)

```bash
docker compose exec db psql -U supportflow            # interactive SQL shell; \q to quit
docker compose exec db psql -U supportflow -c "\dt"   # list tables
docker compose exec db psql -U supportflow -c "\d tickets"   # one table: columns, indexes, check constraints, foreign keys
docker compose exec db psql -U supportflow -c "SELECT subject, status FROM tickets;"
```

Run these from the project root. `psql` runs *inside* the container, so you don't need PostgreSQL installed on your Mac.

Why not `psql "$DATABASE_URL"`? `DATABASE_URL` is read by Python (`app/config.py`), not set in your terminal, so `$DATABASE_URL` is empty there. Its `postgresql+psycopg://` prefix is also SQLAlchemy-only; `psql` needs `postgresql://…`.

### Everyday commands

| Command | What happens | Data |
|---|---|---|
| `docker compose up -d --wait` | Start (or restart) the database, S3 and Redis | kept (S3 files: lost on restart) |
| `docker compose ps` | Show status | kept |
| `docker compose logs -f db` | Follow the database logs (`Ctrl + C` to stop following) | kept |
| `docker compose stop` | Stop the container | kept |
| `docker compose down` | Stop **and remove** the container | kept (the volume stays) |
| Quit Docker Desktop / restart your Mac | | kept |
| `docker compose down -v` | Remove the container **and the volume** | ⚠️ **deleted** |

To start over from an empty database: `docker compose down -v`, then repeat Steps 3 and 4.

### Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `command not found: docker` | Docker Desktop not installed, or never opened | Finish Step 1, open Docker, open a new terminal |
| `Cannot connect to the Docker daemon` | Docker Desktop is not running | Open Docker and wait for the whale icon |
| `Connection refused … port 5432` (from alembic / uvicorn) | The database container is not running | `docker compose up -d --wait db` |
| `port is already allocated` / `address already in use` on 5432 | Another PostgreSQL is using 5432 | Stop it (e.g. `brew services stop postgresql@17`), or change the left side of `ports` to `"5433:5432"` and the port in `backend/.env` |
| `database "supportflow_test" does not exist` | The volume was created before the init script existed | `docker compose down -v` and start again (deletes local data) |
| `password authentication failed` | `.env` does not match `docker-compose.yml` | Use the values from `backend/.env.example` |

## Development commands

### Database commands

```bash
alembic current                         # which migration the database is on
alembic history                         # all migrations
alembic revision --autogenerate -m "…"  # draft a new migration: ALWAYS read it before upgrading
alembic downgrade -1                    # undo the last migration

docker compose exec db psql -U supportflow -c "\dt"          # list tables
docker compose exec db psql -U supportflow -c "\d tickets"   # columns, indexes, constraints
```

### Tests

```bash
cd backend && source .venv/bin/activate
pytest -q        # migrates supportflow_test (downgrade base → upgrade head), reseeds before each test
```

| Test | Who stops the bad case |
|---|---|
| **Lesson 4** | |
| ticket persists after API restart | PostgreSQL (data is not in process memory) |
| ticket with a missing workspace | PostgreSQL foreign key |
| duplicate membership | PostgreSQL unique constraint |
| read a ticket through another workspace → 404 | Repository query scoped by `(workspace_id, ticket_id)` |
| register rolls back when membership fails | Service transaction boundary |
| duplicate email → 409 | Service check + unique constraint |
| **Lesson 6** (`tests/test_auth_rbac.py`) | |
| missing, malformed, expired, forged token → 401 | `get_current_user` |
| Alice in Bob's workspace / unknown workspace / suspended member → 403 | `require_workspace_member` |
| VIEWER create/update, MEMBER delete, non-OWNER manage members → 403 | `require_workspace_role` |
| Bob's ticket id under Alice's workspace (GET / PATCH / DELETE) → 404, data unchanged | scoped repository query |
| role / user_id smuggled in body or headers → still 403 | identity only from the token |
| insecure IDOR demo route is not mounted by default | `ENABLE_IDOR_DEMO` flag |
| **Lesson 7** (`tests/test_documents.py`, real local S3) | |
| `.txt` / `.md` / `.pdf`: PENDING → upload to S3 → UPLOADED; complete twice = same result, one row | upload-complete (HeadObject + idempotent) |
| upload URL points at S3, not our API | presigned POST |
| complete before the file arrived → 409 `UPLOAD_NOT_FOUND`, retry works | upload-complete |
| `.exe`, extension/type mismatch, no extension → 400; declared size > 10 MiB → 422 | upload-init |
| file > 10 MiB or a different Content-Type than signed | **S3 itself** (signed policy) |
| real size ≠ declared, or a text file renamed `.pdf` → 400, object deleted | upload-complete checks what S3 stored |
| upload never sent → `EXPIRED` only after the deadline + grace; a late `complete` or a file landing after `EXPIRED` → `UPLOADED` | upload-complete (S3 first, clock second) |
| `../../etc/passwd.txt` is stored as `passwd.txt`, key chosen by the server | `clean_filename` + server-generated key |
| VIEWER can't upload; Alice can't upload into Bob's workspace; Bob's document id under Acme → 404 | Lesson 6 permission chain |
| **Lesson 8** (`tests/test_redis_reliability.py`, real Redis) | |
| second read is a HIT; upload-complete and member changes invalidate | cache-aside + delete after commit |
| removed member → 403 although the data is still cached; `role` is never shared | permission check before the cache |
| 4th answer → 429 + `Retry-After`; two API instances share one quota | Redis counter (Lua) |
| 8 concurrent creates with one key → one ticket, also without Redis | PostgreSQL unique constraint |
| crash after claiming the key → the retry still creates the ticket | one transaction for key + ticket |
| Redis down → documents 200 `BYPASS`, answers 503, ready 200 `degraded` | per-feature fallback |

## Environment variables

Backend (`backend/.env`, see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | local Docker database | SQLAlchemy connection string |
| `JWT_SECRET_KEY` | an insecure dev-only value | Signs access tokens. **Set a long random value outside development**: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | Token lifetime |
| `ENABLE_IDOR_DEMO` | off | `1` mounts the deliberately insecure Class 6 demo endpoint |
| `S3_ENDPOINT_URL` | `http://localhost:4566` (local S3) | Set it **empty** to use real AWS S3 |
| `S3_BUCKET` | `supportflow-documents` | Bucket for uploaded files (`TEST_S3_BUCKET`, default `supportflow-documents-test`, for pytest) |
| `S3_REGION` | `us-east-1` | |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | `test` / `test` locally | For AWS, leave unset and use `AWS_PROFILE` (boto3's normal credential chain) |
| `REDIS_URL` | `redis://localhost:6379/0` | Cache and rate-limit counters (`TEST_REDIS_URL`, default database `15`, is emptied by pytest) |
| `CACHE_TTL_SECONDS` | `30` | Longest time a cached value can be stale |
| `AI_ANSWER_LIMIT` / `AI_ANSWER_WINDOW_SECONDS` | `3` / `10` | Answers per user and workspace in each window |

Frontend:

| Variable | Default | Purpose |
|---|---|---|
| `BACKEND_URL` | `http://localhost:8000` | Where the Next.js `/api` proxy forwards requests |
| `NEXT_PUBLIC_API_URL` | `/api` | Base URL the browser calls. Set to `http://localhost:8000/api` to bypass the proxy (uses CORS) |

Copy `frontend/.env.example` to `frontend/.env.local` to change them.

## API surface

| Method | Endpoint | Success | Who | Notes |
|---|---|---|---|---|
| GET | `/health/live` | 200 | anyone | process is responding; `/health` still works too |
| GET | `/health/ready` | 200 | anyone | `ready` or `degraded` (no Redis); 503 `unavailable` (no PostgreSQL) |
| POST | `/api/auth/register` | 201 | anyone | user + personal workspace + OWNER membership in one transaction; 409 on duplicate email |
| POST | `/api/auth/login` | 200 | anyone | JSON `{email, password}` → `{access_token, token_type: "bearer"}`; 401 on bad credentials |
| POST | `/api/auth/token` | 200 | anyone | same, as a form (`username` = email): powers Swagger's **Authorize** button |
| GET | `/api/auth/me` | 200 | logged in | the token's user |
| GET | `/api/workspaces` | 200 | logged in | workspaces with an ACTIVE membership, with your role |
| POST | `/api/workspaces` | 201 | logged in | creator becomes OWNER |
| GET | `/api/workspaces/{wid}` | 200 | any member | includes your role; cached (`X-Cache`) |
| GET | `/api/workspaces/{wid}/members` | 200 | any member | |
| POST | `/api/workspaces/{wid}/members` | 201 | OWNER | body `{email, role}`; 404 unknown email, 409 already a member |
| DELETE | `/api/workspaces/{wid}/members/{user_id}` | 204 | OWNER | sets status REMOVED; 409 for the last OWNER |
| GET | `/api/workspaces/{wid}/tickets` | 200 | any member | `page`, `page_size` (1–100), `status`, `priority` |
| POST | `/api/workspaces/{wid}/tickets` | 201 | OWNER, MEMBER | body `{subject, priority}`; status starts `OPEN`. Optional `Idempotency-Key`: a retry returns 200 with the original ticket, 409 if the body differs |
| GET | `/api/workspaces/{wid}/tickets/{id}` | 200 | any member | 404 if the ticket is not in that workspace |
| PATCH | `/api/workspaces/{wid}/tickets/{id}` | 200 | OWNER, MEMBER | any of `subject`, `priority`, `status` |
| DELETE | `/api/workspaces/{wid}/tickets/{id}` | 204 | OWNER | |
| GET | `/api/workspaces/{wid}/documents` | 200 | any member | newest first, all statuses |
| POST | `/api/workspaces/{wid}/documents/upload-init` | 201 | OWNER, MEMBER | body `{filename, content_type, size_bytes}` → PENDING document + presigned POST (5 min) |
| POST | `/api/workspaces/{wid}/documents/{id}/upload-complete` | 200 | OWNER, MEMBER | checks the object in S3 → UPLOADED; safe to retry. 409 `UPLOAD_NOT_FOUND` / `UPLOAD_EXPIRED`, 400 `UPLOAD_REJECTED` |
| GET | `/api/workspaces/{wid}/documents/{id}` | 200 | any member | metadata; cached (`X-Cache`) |
| GET | `/api/workspaces/{wid}/documents/{id}/download-url` | 200 | any member | 5-minute S3 download link; 409 until UPLOADED |
| POST | `/api/workspaces/{wid}/ai/answers` | 200 | any member | body `{question}` → `{answer, citations}` (mock); 429 with `Retry-After`, 503 without Redis |

Every workspace route answers 401 without a valid token and 403 for non-members, before checking anything else.

Ticket item routes moved from `/api/tickets/{id}` (Lesson 2) under the workspace, so every ticket lookup is scoped by `(workspace_id, ticket_id)`. Request and response bodies did not change.

Errors always look like:

```json
{ "error": { "code": "TICKET_NOT_FOUND", "message": "Ticket not found", "request_id": "671c197047d1" } }
```

422 responses also include `details: [{ "field": "subject", "message": "..." }]`.

### curl examples

```bash
API=http://localhost:8000/api
WS_A=11111111-1111-1111-1111-111111111111   # Acme Support (Alice OWNER, Bob MEMBER, Carol VIEWER)
WS_B=33333333-3333-3333-3333-333333333333   # Bob's Private Workspace

login() {
  curl -s -X POST "$API/auth/login" -H "Content-Type: application/json" \
    -d "{\"email\": \"$1@example.com\", \"password\": \"password123\"}" \
    | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])"
}
ALICE_TOKEN=$(login alice)
CAROL_TOKEN=$(login carol)

# 401: no token
curl -i "$API/workspaces/$WS_A/tickets"

# 200: Alice lists her tickets
curl -H "Authorization: Bearer $ALICE_TOKEN" "$API/workspaces/$WS_A/tickets?status=OPEN"

# 201: create · 422: subject too short
curl -X POST "$API/workspaces/$WS_A/tickets" -H "Authorization: Bearer $ALICE_TOKEN" \
  -H "Content-Type: application/json" -d '{"subject": "Customer cannot log in", "priority": "HIGH"}'
curl -X POST "$API/workspaces/$WS_A/tickets" -H "Authorization: Bearer $ALICE_TOKEN" \
  -H "Content-Type: application/json" -d '{"subject": "ab", "priority": "HIGH"}'

# 403: Alice is not a member of Bob's workspace
curl -i -H "Authorization: Bearer $ALICE_TOKEN" "$API/workspaces/$WS_B/tickets"

# 404: Bob's ticket id put under Alice's workspace (the IDOR fix)
curl -i -H "Authorization: Bearer $ALICE_TOKEN" "$API/workspaces/$WS_A/tickets/<bob-ticket-id>"

# 403: Carol is a VIEWER
curl -i -X PATCH "$API/workspaces/$WS_A/tickets/<acme-ticket-id>" -H "Authorization: Bearer $CAROL_TOKEN" \
  -H "Content-Type: application/json" -d '{"status": "RESOLVED"}'
```

In Swagger (http://localhost:8000/docs): click **Authorize**, enter `alice@example.com` / `password123`, and every request is sent with the token.

## Remote access (Cloudflare quick tunnel)

With both servers running:

```bash
cloudflared tunnel --url http://localhost:3000
```

It prints a `https://<random>.trycloudflare.com` URL that anyone can open. Only port 3000 needs a tunnel because the browser reaches FastAPI through the Next.js `/api` proxy. Press `Ctrl + C` to close it; the URL stops working immediately.

Document **upload and download do not work through the tunnel**: the browser sends files straight to S3 at `http://localhost:4566`, which only exists on your machine. With real AWS S3 (a public HTTPS endpoint) they would work, after adding the tunnel's origin to the bucket's CORS rule.
