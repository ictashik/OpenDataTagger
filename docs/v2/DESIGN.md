# ODT v2 design

This is the specification. The **contracts** (§5–§12) are binding: agents build to them in parallel, so
changing one needs its own PR titled `design: …`, reviewed and merged before code depends on it.
If something here is wrong or missing, say so in your PR. Do not quietly build something else.

Companion files: [PLAN.md](PLAN.md) (tasks), [RULES.md](RULES.md) (commits and PRs),
[REVIEW.md](REVIEW.md) (how work is judged), [mockups/cockpit.html](mockups/cockpit.html) (UI reference).

---

## 1. What we are building

A workbench that fills columns of a dataset using language models, sharing the work across every
machine you have.

- **Every cell is a job.** A cell is one row × one output column.
- **Every answer has provenance.** Machine, model, tokens, time, attempts.
- **A computer gets a dense cockpit. A phone gets job status.**
- **One process to install.** No Redis, no Celery, no cloud service.

Not in v2: multi-organisation accounts, cloud model providers as a default, model training.

## 2. Invariants

Every one of these has at least one test whose name contains its number (`test_i1_…`). A PR that
breaks one is rejected, whatever else it does.

| # | Invariant |
|---|---|
| I1 | A failure is never stored as a value. |
| I2 | A run's configuration is frozen when it starts. |
| I3 | Every answered cell records machine, model, tokens and time. |
| I4 | A row's data is only sent to machines its project allows. |
| I5 | No GET request starts, resumes or changes work. |
| I6 | A process restart loses no finished work and fakes none. |
| I7 | Nothing site-specific (addresses, host names, user names, keys) is in the repository. |
| I8 | Through a shared router, interactive agents always go before batch work. |

The router enforces I8. In this repository its test proves that ODT only ever uses the batch path.

## 3. Stack

| Layer | Choice |
|---|---|
| Server | Python ≥ 3.12, FastAPI, uvicorn, pydantic v2, httpx, jsonschema, python-multipart, openpyxl |
| Storage | SQLite (stdlib `sqlite3`, WAL). No ORM. All SQL lives in `src/odt/db/` |
| Package manager | `uv` |
| Checks | ruff, mypy (strict on `src/odt`), pytest, pytest-asyncio |
| Web | React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query/Table/Virtual, vitest, Playwright; npm |
| Fonts | IBM Plex Sans and Mono, self-hosted via `@fontsource`. No CDN at runtime |

Use current stable versions and commit the lock files (`uv.lock`, `web/package-lock.json`).

## 4. Layout

```
pyproject.toml  Makefile  uv.lock
src/odt/
  contracts.py        shared dataclasses, enums, Protocols (§8). Frozen after T10
  cli.py  config.py
  db/                 migrations/NNNN_*.sql, connection.py, repo_*.py
  domain/             templates, conditions, context, answer types, parsing (pure, no I/O)
  providers/          ollama.py, router.py, factory.py
  engine/             scheduler.py (pure), dispatcher.py, runs.py, health.py
  ingest/             csvio.py, v1_import.py, export.py
  api/                app.py, auth.py, routes_*.py, sse.py
  testing/            fake_server.py  (fake Ollama and fake router)
web/                  React app; `npm run build` output is served by the server
tests/  unit/  integration/  e2e/  fixtures/
AthensMT/             v1. Do not modify on the v2 branch
sd_server/            unchanged until M4
```

Concepts:

- **Host**: something ODT sends requests to. Kind `ollama` (one server) or `router` (one door to many).
- **Machine**: where work actually runs. An `ollama` host has one; a `router` host has one per backend.
  Trust, drain and data rules apply to machines.
- **Column** / **column version**: an output column; editing it creates a new version.
- **Run**: one execution over a dataset with a frozen snapshot. **Cell**, **attempt**, **review**.

## 5. Database (migration `0001_init.sql`)

The CHECK constraints enforce I1 and I3 in the database itself. Do not weaken them.

```sql
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);   -- 'cell_seq'
CREATE TABLE projects (
  id TEXT PRIMARY KEY,                       -- uuid4 hex
  name TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'text' CHECK (mode IN ('text','image')),
  context_columns TEXT,                      -- JSON list; NULL = every input column
  allowed_machines TEXT,                     -- JSON list of machine ids; NULL = every trusted machine
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE datasets (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  columns TEXT NOT NULL,                     -- JSON list of input column names, file order
  row_count INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE rows (
  dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  data TEXT NOT NULL,                        -- JSON object, all values strings
  PRIMARY KEY (dataset_id, idx)
);
CREATE TABLE columns (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  position INTEGER NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX columns_name ON columns(project_id, name) WHERE archived = 0;
CREATE TABLE column_versions (
  id TEXT PRIMARY KEY,
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  spec TEXT NOT NULL,                        -- JSON ColumnSpec (§8)
  created_at TEXT NOT NULL,
  UNIQUE (column_id, version)
);
CREATE TABLE hosts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('ollama','router')),
  base_url TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',       -- JSON: max_concurrency
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE machines (
  id TEXT PRIMARY KEY,
  host_id TEXT NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  trusted INTEGER NOT NULL DEFAULT 0,
  drained INTEGER NOT NULL DEFAULT 0,
  healthy INTEGER NOT NULL DEFAULT 0,
  slots INTEGER NOT NULL DEFAULT 1,
  models TEXT NOT NULL DEFAULT '[]',
  context_length INTEGER,
  version TEXT,
  seen_at TEXT,
  UNIQUE (host_id, name)
);
CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL REFERENCES datasets(id),
  number INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('draft','running','paused','waiting','finished','finished_with_errors','stopped')),
  wait_reason TEXT,
  snapshot TEXT NOT NULL,                    -- JSON RunSnapshot (§8). Written once (I2)
  priority INTEGER NOT NULL DEFAULT 0,
  sample_rows INTEGER,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  UNIQUE (project_id, number)
);
CREATE TABLE cells (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  row_idx INTEGER NOT NULL,
  column_id TEXT NOT NULL,
  column_version_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('pending','leased','done','skipped','failed','cancelled')),
  value TEXT,
  explanation TEXT,
  tries INTEGER NOT NULL DEFAULT 0,
  machine_id TEXT,
  machine_name TEXT,                         -- kept even if the host is later removed
  served_model TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  elapsed_ms INTEGER,
  error TEXT,
  lease_expires_at REAL,
  flag TEXT,                                 -- why a person should look (set from M3)
  seq INTEGER NOT NULL DEFAULT 0,            -- global change counter, drives live updates
  updated_at TEXT NOT NULL,
  UNIQUE (run_id, row_idx, column_id),
  CHECK (value IS NULL OR status IN ('done','skipped')),
  CHECK (status != 'done' OR (value IS NOT NULL AND machine_id IS NOT NULL
         AND machine_name IS NOT NULL AND served_model IS NOT NULL AND elapsed_ms IS NOT NULL
         AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL))
);
CREATE INDEX cells_run_status ON cells(run_id, status);
CREATE INDEX cells_run_seq ON cells(run_id, seq);
CREATE TABLE attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  host_id TEXT NOT NULL,
  served_by TEXT,
  model TEXT NOT NULL,
  started_at TEXT NOT NULL,
  elapsed_ms INTEGER,
  outcome TEXT NOT NULL CHECK (outcome IN
    ('ok','invalid','timeout','unreachable','no_capacity','no_eligible_machine','bad_request','server_error')),
  error TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER
);
CREATE TABLE reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('accept','edit','reject')),
  value TEXT,
  created_at TEXT NOT NULL
);
```

A review never overwrites `cells.value`. The **effective value** follows the latest review: `edit` → the
edited value; `reject` → empty; `accept` or no review → `cells.value`. Prompts, exports and the grid use
the effective value. A review also bumps the cell's `seq`. A re-run deletes the cell's reviews.

A project's current dataset is its newest one. Runs keep pointing at the dataset they started on.

**The database is the only state.** A data or config CSV is read once, at upload or import, into these
tables, and the file is not kept. Nothing reads it again, no `_tagged.csv` is written while a run goes, and
exports are generated from the database when asked for. Only what is not a table lives in files: the admin
token and, from M4, generated images and reference documents.

**Access.** Repositories are synchronous functions in `db/`; async code calls them through
`asyncio.to_thread`. Every write is one `BEGIN IMMEDIATE` transaction with `busy_timeout` 5 s. `seq` is
taken from `counters` inside that transaction, because the CLI and the server may both write.

## 6. State machines

**Cell**

```
pending ──lease──▶ leased ──ok──▶ done
   ▲                  │
   │◀── retry ────────┤
   │                  └──tries exhausted / bad request──▶ failed ──manual retry──▶ pending
pending ──condition false──▶ skipped        (value = the column's default, "N/A" if unset)
pending, leased ──stop──▶ cancelled ──resume──▶ pending
done, failed, skipped ──manual re-run──▶ pending   (value cleared; attempts kept)
```

A pending cell is **ready** when every cell it depends on in the same row is `done`, `skipped`, or has an
`edit` review. It is **blocked** (computed, never stored) when one of them is `failed` without an edit.

A column depends on **earlier** output columns only (by `position`): those in its resolved context (§7),
plus `condition.field`. With `context: null` that is every earlier column (v1 behaviour).

**Run**: `draft` (cells being created) `→ running`; `running ⇄ paused`; `running ⇄ waiting` (automatic: no
eligible machine); `running → finished` (all done or skipped) or `finished_with_errors` (nothing ready or
leased, and some cell failed or blocked); `running|paused|waiting → stopped`; `stopped → running` (resume);
`finished|finished_with_errors → running` (retry failed, or re-run a cell).

Pause: nothing new is leased; requests already sent finish and are recorded. Stop: requests in flight are
cancelled, their cells become `cancelled`, and a late reply is ignored.

## 7. Prompts and typed answers

Ported from v1 (`render_tag_prompt`, `evaluate_condition` in `AthensMT/tagger_app/utils.py`):

- `{Column}` in a prompt is replaced only if that column is in the cell's context; other braces stay as written.
- Context: `null` = the project's context columns plus all earlier outputs; `[]` = none; a list = exactly those
  (any input or earlier output). If a non-empty list matches nothing, fall back to the `null` rule.
- Conditions: `==`, `!=`, `contains`, `not_contains`, `is_empty`, `is_not_empty`; case-insensitive, trimmed.
- Deliberate differences from v1: CSV values are read as strings (no type coercion, empty stays empty, never
  `nan`), and the prompt contains no row number.

Messages, exactly (`prompt_format: 2`):

```
system:
You label one record of a dataset at a time.
Fields generated earlier for this record are facts.
Reply only with JSON that matches the given schema.

user:
Record:
  <column>: <value>          (one line each: input columns in file order, then outputs by position)

[Context from '<condition column>':        (only if condition.send_context and that column was generated)
  Prompt: …
  Answer: …
  Explanation: …]

Task: <rendered prompt>
```

The answer schema is `{"type":"object","properties":{…},"required":[…],"additionalProperties":false}` with
`answer` and, if `explain` is true, `explanation` (string).

| Column type | `answer` schema | Stored value |
|---|---|---|
| `bool` | string, enum `["yes","no"]` | `yes` / `no` |
| `category` | string, enum = options | the option |
| `number` | number; `min`/`max` checked after parsing | shortest decimal form |
| `text` | string | the string |
| `json` | the column's `json_schema` | compact JSON |

Parsing: strip whitespace and Markdown code fences, `json.loads`, validate with `jsonschema`. Models do pad
JSON with whitespace, so tolerate it. Any failure, or `finish_reason == "length"`, is outcome `invalid`.
Reasoning text is never part of the answer.

## 8. Python contracts (`src/odt/contracts.py`)

```python
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

class Think(StrEnum):
    OFF = "off"; LOW = "low"; MEDIUM = "medium"; HIGH = "high"

class AnswerType(StrEnum):
    BOOL = "bool"; CATEGORY = "category"; NUMBER = "number"; TEXT = "text"; JSON = "json"

class Outcome(StrEnum):
    OK = "ok"; INVALID = "invalid"; TIMEOUT = "timeout"; UNREACHABLE = "unreachable"
    NO_CAPACITY = "no_capacity"; NO_ELIGIBLE_MACHINE = "no_eligible_machine"
    BAD_REQUEST = "bad_request"; SERVER_ERROR = "server_error"

@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: str = ""
    default: str = "N/A"
    send_context: bool = False

@dataclass(frozen=True)
class ColumnSpec:
    name: str
    prompt: str
    type: AnswerType = AnswerType.TEXT
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    json_schema: dict[str, Any] | None = None
    context: tuple[str, ...] | None = None
    condition: Condition | None = None
    explain: bool = True
    think: Think = Think.OFF
    max_tokens: int | None = None      # None: 1024 if think is off, else 8000
    temperature: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)  # kept for M4: image, retrieval, node position

@dataclass(frozen=True)
class RunSnapshot:
    columns: tuple[tuple[str, str, ColumnSpec], ...]  # (column_id, column_version_id, spec), by position
    context_columns: tuple[str, ...] | None
    models: tuple[str, ...]            # tags the operator treats as the same model
    machine_ids: tuple[str, ...]       # allowed machines, resolved at start
    timeout_s: float = 300.0
    max_tries: int = 3
    prompt_format: int = 2

@dataclass(frozen=True)
class MachineInfo:
    name: str
    healthy: bool
    models: tuple[str, ...]
    slots: int
    context_length: int | None
    version: str | None

@dataclass(frozen=True)
class CompletionRequest:
    model: str
    messages: tuple[dict[str, str], ...]
    schema: dict[str, Any]
    think: Think
    max_tokens: int
    temperature: float
    timeout_s: float
    allow_machines: tuple[str, ...] | None = None   # machine names; used by router hosts
    allow_models: tuple[str, ...] | None = None

@dataclass(frozen=True)
class CompletionResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    thinking_chars: int
    elapsed_ms: int
    served_by: str                     # machine name
    model: str                         # tag that actually answered
    finish_reason: str

class ProviderError(Exception):
    def __init__(self, outcome: Outcome, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome

class Provider(Protocol):
    async def probe(self) -> list[MachineInfo]: ...
    async def complete(self, request: CompletionRequest) -> CompletionResult: ...

@dataclass(frozen=True)
class ReadyCell:
    cell_id: int
    run_id: str
    priority: int
    row_idx: int
    position: int
    models: tuple[str, ...]
    machine_ids: tuple[str, ...]
    est_tokens: int                    # prompt characters / 3.5 + max_tokens
    avoid: tuple[str, ...] = ()        # machine ids that just failed this cell

@dataclass(frozen=True)
class Target:
    host_id: str
    machine_ids: tuple[str, ...]       # one for ollama; the allowed set for a router
    free_slots: int
    in_flight: int
    models: tuple[str, ...]
    context_length: int | None
    busy_model: str | None = None      # ollama only: model its in-flight work uses

@dataclass(frozen=True)
class Assignment:
    cell_id: int
    host_id: str
    model: str
    allow_machine_ids: tuple[str, ...]
```

### Wire format (verified 2026-12-22)

`ollama` hosts: `POST {base_url}/v1/chat/completions`; `router` hosts:
`POST {base_url}/batch/v1/chat/completions`. Both with `stream: false` and:

```json
{"model": "…", "messages": […], "max_tokens": 1024, "temperature": 0,
 "response_format": {"type": "json_schema", "json_schema": {"name": "cell", "strict": true, "schema": {…}}},
 "reasoning_effort": "none"}
```

- `Think.OFF` → `"none"`, otherwise the value itself.
- Send `max_tokens`. Ollama 0.40.21 **ignores** `max_completion_tokens`.
- Thinking text arrives in `choices[0].message.reasoning` (or `reasoning_content`).
- On a Qwen 35B model with Ollama 0.40.21, one test question took 7.3 s and 430 output tokens plain,
  2.3 s / 119 with the schema only, and 0.5 s / 12 with schema plus `reasoning_effort: "none"`.

Only `reasoning_effort: "none"` has been tried against Ollama. A model without thinking may reject the
other values; that surfaces as `bad_request`.

Errors map to outcomes like this. Connection refused, reset or DNS failure → `unreachable`. No reply within
`timeout_s` → `timeout`. HTTP 503 with a §9 code → that code. Other 4xx → `bad_request`. Other 5xx →
`server_error`. The message is kept, truncated to 500 characters.

Discovery for an `ollama` host: `/api/version`, `/api/tags`, `/api/show` (context length, capabilities).
It has one machine, named after the host. Ollama does not report its parallelism: `slots` comes from the
host's `max_concurrency` (default 1).

## 9. Router contract

A `router` host is an OpenAI-compatible door to many machines. ODT works against this contract and tests it
against `odt.testing.fake_server`. The operator's router implements it.

| Item | Contract |
|---|---|
| Endpoint | `POST {base_url}/batch/v1/chat/completions`, where `base_url` is the router's root |
| Priority | batch is placed only when no interactive request is waiting (I8) |
| Restrict | request headers `X-Fleet-Allow: name,name` and `X-Fleet-Models: tag,tag` |
| Provenance | response headers `X-Router-Backend: name`, `X-Router-Model: tag` |
| Busy | HTTP 503 `{"error":{"code":"no_capacity","message":…}}` → retry later, cell unharmed |
| Impossible | HTTP 503 `{"error":{"code":"no_eligible_backend",…}}` → run goes to `waiting` |
| Discovery | `GET {base_url}/router/status` → `backends.<name>`: `up`, `model` (the one tag the router runs there), `context`, `batch_slots`, `version` |

If a reply lacks either provenance header, the provider raises `SERVER_ERROR`: an answer of unknown origin
is not accepted (I3, I4). If a reply names a machine outside `X-Fleet-Allow`, the answer is discarded, the
run is paused and the event is logged as an error.

## 10. Scheduling and retries

`engine/scheduler.py` is a pure function `plan(ready, targets) -> list[Assignment]`:

1. Cells in order of `(-priority, row_idx, position)`.
2. A target is eligible if it has a free slot, one of the cell's models, an overlap with the cell's allowed
   machines, and `context_length` (if known) ≥ `est_tokens`.
3. An `ollama` target never runs two different models at once (avoids model swapping).
4. Prefer the eligible target with most free slots, then least in flight, then lowest host id (deterministic).
5. Skip `avoid` machines if any other eligible target exists.

For a `router` target, `free_slots` is the sum of `batch_slots` over its allowed, healthy, undrained
machines minus requests in flight, and `context_length` is the largest among them.

**One engine per data directory.** The dispatcher holds an exclusive `flock` on `$ODT_DATA_DIR/engine.lock`.
It re-reads run status every tick, so pause or stop issued by another process takes effect.

| Outcome | `tries` | Cell | Also |
|---|---|---|---|
| ok | +1 | done | |
| invalid, timeout, server_error | +1 | pending, or failed at `max_tries` | avoid that machine |
| bad_request | +1 | failed | 3 different cells in a row → pause the run with the message |
| unreachable | 0 | pending | machine unhealthy until a probe succeeds |
| no_capacity | 0 | pending | back off that target, 2 s doubling to 30 s |
| no_eligible_machine | 0 | pending | run → `waiting` |

Lease = `timeout_s + 30`. On start-up every `leased` cell returns to `pending` (one server process).
Health probe every 10 s. Every write to a cell sets a new `seq`.

## 11. HTTP API

All under `/api`, JSON, authenticated (§15). Only GET is safe (I5).

```
POST   /api/auth/login                      {token | code} → session cookie
POST   /api/auth/pair                       → {code, expires_at}: single use, 5 minutes (sign a phone in)
GET    /api/projects            POST /api/projects
GET|PATCH|DELETE /api/projects/{id}
POST   /api/projects/{id}/dataset           multipart file
GET    /api/projects/{id}/rows?offset&limit
GET|POST /api/projects/{id}/columns         PATCH /api/columns/{id}   (creates a version)
POST   /api/projects/{id}/preview           {column_id,row_idx} → {messages, schema}
GET|POST /api/projects/{id}/runs            POST body {models[], sample_rows?, priority?}
GET    /api/runs/{id}                       RunSummary
POST   /api/runs/{id}/pause|resume|stop|retry-failed
GET    /api/runs/{id}/rows?filter=all|failed|blocked|flagged&offset&limit    → {total, row_idx[]}
GET    /api/runs/{id}/cells?row_from&row_to → CellView[] for those rows
GET    /api/runs/{id}/columns               → {inputs[], outputs: [{id, version_id, spec}]} as the run froze them
GET    /api/runs/{id}/data?offset&limit     → the rows of the run's own dataset (not the project's newest)
GET    /api/cells/{id}                      CellView + attempts + prompt
POST   /api/cells/{id}/rerun
POST   /api/cells/{id}/review               {action, value?}
GET    /api/runs/{id}/events?since=         server-sent events
GET    /api/runs/{id}/export?format=csv|xlsx|jsonl&provenance=0|1
GET|POST /api/hosts             PATCH|DELETE /api/hosts/{id}      POST /api/hosts/{id}/probe
PATCH  /api/machines/{id}                   {trusted?, drained?}
GET    /api/status                          small payload for the phone: active runs + what needs attention
```

```
RunSummary = {id, project_id, project_name, number, status, wait_reason,
  counts: {total, pending, leased, done, skipped, failed, blocked, cancelled},
  needs_review, rate_per_min, eta_seconds, started_at, finished_at, last_seq,
  machines: [{id, name, state: "working"|"idle"|"drained"|"down"|"not_allowed", in_flight, slots, rate_per_min}]}
CellView = {id, row_idx, column_id, status, blocked, value, effective_value, explanation,
  machine, model, prompt_tokens, completion_tokens, elapsed_ms, tries, error, seq,
  flag, review: {action, value} | null}
```

SSE: event `summary` (a RunSummary) once a second; event `cells` `{seq, cells:[CellView]}` (at most 500 per
message) when cells changed since `since`; the SSE `id` is that `seq`, and the client reconnects with it.
`last_seq` is the highest `seq` of the run's cells (0 for none): a client reads the summary, then opens the
stream with `since=last_seq`, then loads rows, and misses nothing.
`needs_review` counts cells with a `flag` and no review. It stays 0, and hidden, until M3.
TypeScript types are generated from the server's OpenAPI document. Do not write them by hand.

## 12. CLI and v1 compatibility

```
odt serve [--host 127.0.0.1] [--port 8600]
odt host add NAME URL --kind ollama|router [--slots N] ; odt host list ; odt host probe NAME
odt machine trust|untrust|drain|resume HOST/MACHINE
odt project create NAME --data file.csv [--config config.csv] ; odt project list
odt run PROJECT --model TAG [--model TAG] [--sample N] [--wait]
odt status [RUN] ; odt pause|resume|stop|retry-failed RUN ; odt engine
odt export RUN --format csv --out file.csv [--provenance]
odt import-v1 PATH/TO/AthensMT
odt bench --model TAG [--cells 50]          cells per minute for each machine
```

`odt serve` runs the engine; `odt engine` runs it without the web server. `odt run --wait` runs the engine
itself if the lock is free, otherwise it follows the engine that holds it. Without `--wait`, if no engine is
running, it says so. The other commands only change the database.

**Import.** `projects.csv` + each project's CSV and config CSV. Config mapping: `OutputColumn`→`name`,
`PromptTemplate`→`prompt`, `ConditionField|Op|Value`, `DefaultValue`, `SendContext == '1'`→`condition`;
`InputColumns`: empty→`null`, `__NONE__`→`[]`, else split on `,`; `ImageParams`, `RetrievalConfig`,
`NodeX`, `NodeY`→`extra`. Imported columns are `text`, `explain: true`, `think: off`. v1 stored the global
context selection only in the browser session, so imported projects use all columns. Tell the user.
Results are not imported: v1 did not record what produced them. Its `_tagged.csv` files stay where they are.

**Export (CSV).** Input columns in original order, then per output `name` and `name_exp` (if `explain`).
With provenance: `name_machine`, `name_model`. Values are effective values (§5). A failed or blocked cell
with no edit is empty, and if a column has any, add `name_status`.

## 13. UI

[mockups/cockpit.html](mockups/cockpit.html) is the visual reference. Open it in a browser. Feel: Supabase's
table editor (dense, left rail), opencode's keyboard-first monospace.

**Tokens** (CSS variables; both themes, follow the system, allow override)

| Token | Dark | Light |
|---|---|---|
| bg / panel / line | `#0a0c0b` `#121514` `#242a27` | `#f5f7f5` `#ffffff` `#dbe1dc` |
| ink / muted | `#e8eeea` `#7f8b85` | `#131a16` `#57635c` |
| accent (primary, ok) | `#3ecf8e` | `#0b7350` |
| working | `#ffd60a` | `#8a6d00` |
| attention (review) | `#ff9a00` | `#9a5300` |
| failed | `#ff4d42` | `#b42318` |

Yellow means **working** and nothing else. Orange and red mean **you are needed**. State is always shown
in words as well as colour.

**Computer (≥ 768 px)**

```
┌ project / run · status · progress · rate · ETA ········· 214 to review · 6 failed · [Pause] ┐
├──────┬──────────────────────────────────────────────────────────────┬──────────────────────┤
│ Data │ #  │ input cols │ output col │ output col │ …                │ inspector: value,    │
│ Cols │    virtualised grid; each answer shows its machine          │ explanation, machine,│
│ Runs │                                                             │ model, tokens, time, │
│ Rev. ├─────────────────────────────────────────────────────────────┤ attempts, actions    │
│ ──── │ machine lanes: name · slot blocks · cells/min · state       │                      │
│ Proj │                                                             │                      │
│ Fleet│                                                             │                      │
├──────┴──────────────────────────────────────────────────────────────┴──────────────────────┤
│ ⌘K commands · J K rows · H L columns · ↵ inspect · A accept · E edit · R re-run · / filter  │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```

Screens: Projects; inside a project Data, Columns (editor with a live exact-prompt preview), Runs, Run
(cockpit), Review; global Fleet (hosts, machines, trust, drain) and Models. Every screen has its own URL.

Keys: `⌘K`/`Ctrl K` palette, `J`/`K`, `H`/`L`, `Enter`, `A`, `E`, `X` reject, `R`, `/`, `Space`
pause/resume (only when the grid has focus), `?` help. Never steal keys while a text field has focus.

**Phone (< 768 px): status only.** A list of runs, then per run: large percentage, done of total, time left,
machines working, to review, failed, and buttons Pause/Resume, Stop, Retry failed. When `waiting`, show
`wait_reason` and the way out. No grid, no column editor ("Open on a computer to edit").

**Always:** loading, empty and error states for every view; inline errors, no `alert()`; visible keyboard
focus; WCAG AA contrast; tabular numerals; 100,000 rows scroll smoothly.

## 14. Images (M4)

`sd_server/` stays. It becomes a third host kind. Designed at the start of M4; do not build ahead.

## 15. Security and configuration

- Data directory `ODT_DATA_DIR` (default `~/.odt`): database and token; from M4 also images and references.
- Admin token: `ODT_ADMIN_TOKEN`, else generated on first start into `$ODT_DATA_DIR/token` (mode 0600) and
  printed once. Every `/api` route needs the session cookie or `Authorization: Bearer`.
- Binds `127.0.0.1` unless told otherwise. No debug mode in releases.
- Session cookie: `HttpOnly`, `SameSite=Strict`, `Secure` when served over HTTPS.
- Trust: router backends start untrusted. A direct `ollama` host starts trusted only if its address is
  loopback. With no trusted machine, a run waits and says how to trust one.
- Uploads: size limit (default 50 MB); the filename is kept as a label and never used as a path.
- Host URLs are set only by the authenticated admin. No endpoint fetches a URL from row data.
- Logs never contain row data or tokens.

## 16. Decisions

| # | Decision | State |
|---|---|---|
| D1 | Shared router gets a batch lane; direct Ollama also supported | accepted 2026-12-22 |
| D2 | FastAPI, React, SQLite | accepted 2026-12-22 |
| D3 | New projects use trusted machines only | accepted 2026-12-22 |
| D4 | Pipeline graph view returns in M4 | accepted 2026-12-22 |
| D5 | Licence (proposed Apache-2.0) | **open**: operator to confirm who holds rights in the code |
