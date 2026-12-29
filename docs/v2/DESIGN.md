# ODT v2 design

This is the specification. The **contracts** (§5–§12) are binding: agents build to them in parallel, so
changing one needs its own PR titled `design: …`, reviewed and merged before code depends on it.
If something here is wrong or missing, say so in your PR. Do not quietly build something else.

Companion files: [PLAN.md](PLAN.md) (tasks), [RULES.md](RULES.md) (commits and PRs),
[REVIEW.md](REVIEW.md) (how work is judged), [mockups/cockpit.html](mockups/cockpit.html) (UI reference).

[PLANSPEC.md](PLANSPEC.md), the job file an agent writes and submits, is a contract like §5–§12.
§17 onwards adds what agent access and M3–M4 need, without changing what §5–§12 already promise.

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
  sample_seed INTEGER,                     -- the seed a random sample was drawn with; NULL otherwise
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

**Sampling.** `runs.sample_rows` says how many rows a run takes, not which ones. `sample_mode` chooses:
`first` (the default) takes rows 0…N-1, as before; `random` takes N of them, drawn once at creation as
`sorted(random.Random(seed).sample(range(row_count), min(N, row_count)))`, where `seed` is the request's
`sample_seed`, or one the engine draws (a non-negative integer below 2³¹) and stores in `runs.sample_seed`.
Two runs of a project made with the same `sample_seed` and `sample_rows` on the same dataset take the same
rows, so two models can be compared on them; a different `sample_rows` draws different rows. The cells
record their `row_idx`, which is the record of the rows used, and `GET /api/projects/{id}/runs` gives each
run's `sample_seed` (null unless random), which is what a later run names. `random` without `sample_rows`,
and `sample_seed` without `random`, are refused. A run whose creation was interrupted completes on the same
rows when it is resumed. A full run (`sample_rows` unset) takes every row in order, and keeps `sample_seed`
NULL. PlanSpec and MCP samples are `first`, and a plan applied again never takes a random run for its own.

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

**A run of some columns.** The run-start and preview bodies take `column_ids?`: ids of columns of the
project. Omitted or `null` means every column, as before; an empty list or an unknown id is refused. A run of
some columns also takes every column a chosen one depends on, directly or through another, so a chosen cell
is asked what it would be asked in a run of every column. Nothing else is added. The preview's reply names
what was added and which columns of the run depend on it, `added: [{column_id, column, needed_by: [name]}]`,
and the start dialog and `odt run` show it before the run starts. Only the run's columns are frozen (I2), get
cells and are exported, and only they ask for models and reference files. `odt run --column NAME`, once for
each column, chooses them by name.

With `context: null` a column depends on every earlier one, so it cannot run without them: to leave a column
out, leave out the columns that see it too, or give them a `context` list.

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
  <column>: <value>          (one line per column in the cell's context, see below)

[Context from '<condition column>':        (only if condition.send_context and that column was generated)
  Prompt: …
  Answer: …
  Explanation: …]

Task: <rendered prompt>
```

`Record:` lists only the columns in the cell's resolved context (the Context rule above): input columns in
file order, then outputs by position. When the context is empty, the whole `Record:` block is left out.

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

A reply is **cut off** when it is invalid and either `finish_reason == "length"` or its `completion_tokens`
reach the call's `max_tokens` (thinking counts towards both). The outcome stays `invalid`; the message says
what happened and what to change, exactly:
`cut off at the token limit (<completion_tokens> tokens, max_tokens <limit>): raise max_tokens or lower
thinking, then start a new run` — without `or lower thinking` when the call does not think. §10 says what
happens next.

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
| invalid, cut off (§7) | +1 | failed: the call is given up (§19) | the machine is not at fault: neither avoided nor rested |
| bad_request | +1 | failed | 3 different cells in a row → pause the run with the message |
| unreachable | 0 | pending | machine unhealthy until a probe succeeds |
| no_capacity | 0 | pending | back off that target, 2 s doubling to 30 s |
| no_eligible_machine | 0 | pending | run → `waiting` |

A cut-off reply is never asked for again with the same request: the run's settings are frozen (I2), so it
would be the same request. At temperature 0 it gets the same reply; above 0 it could differ, but every try
costs a whole token limit of a machine's time. A person can still retry the cells.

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
GET|POST /api/projects/{id}/runs            POST body {models[], sample_rows?, sample_mode?, sample_seed?, priority?}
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
  cut_off: [{column, cells}],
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
`cut_off` counts, per column by position, the cells with no review that are `failed` because a reply was cut
off (§7), or that were finished and flagged for it; columns with none are left out. The run view shows it,
saying that raising `max_tokens` or lowering thinking is the fix.
TypeScript types are generated from the server's OpenAPI document. Do not write them by hand.

## 12. CLI and v1 compatibility

```
odt serve [--host 127.0.0.1] [--port 8600]
odt host add NAME URL --kind ollama|router [--slots N] ; odt host list ; odt host probe NAME
odt machine trust|untrust|drain|resume HOST/MACHINE
odt project create NAME --data file.csv [--config config.csv] ; odt project list
odt run PROJECT --model TAG [--model TAG] [--sample N] [--sample-mode first|random] [--sample-seed K] [--wait]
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

`sd_server/` stays. It becomes a third host kind. Designed in §22; built in M4.

## 15. Security and configuration

- Data directory `ODT_DATA_DIR` (default `~/.odt`): database and token; from M4 also images and references.
- Admin token: `ODT_ADMIN_TOKEN`, else generated on first start into `$ODT_DATA_DIR/token` (mode 0600) and
  printed once. Every `/api` route needs the session cookie or `Authorization: Bearer`.
- Binds `127.0.0.1` unless told otherwise. No debug mode in releases.
- `ODT_WEBHOOK_URL` (optional): the engine posts JSON there when a run finishes, fails, waits or is paused
  by the engine: the project, the run, its cell counts and, for a waiting run, the reason. Never row data,
  answers or a machine's error text. The address is never logged.
- Session cookie: `HttpOnly`, `SameSite=Strict`, `Secure` when served over HTTPS.
- Trust: router backends start untrusted. A direct `ollama` host starts trusted only if its address is
  loopback. With no trusted machine, a run waits and says how to trust one.
- Uploads: size limit (default 50 MB); the filename is kept as a label and never used as a path.
- Host URLs are set only by the authenticated admin. No endpoint fetches a URL from row data.
- Logs never contain row data or tokens.
- **Cloud models stay off (I4).** Ollama serves some tags from its cloud through the local server: names
  ending `-cloud` or `:cloud`. They are refused at run creation and preview, at plan validation, and at every
  dispatch (scheduler and provider; a resumed or older run waits and says why). Only
  `ODT_ALLOW_CLOUD_MODELS=1` in the environment of an ODT process lets that process use them; no plan key, API
  call or MCP tool does, and a plan with `machines: this_computer` refuses them even then. A tag Ollama marks
  `remote_host` or `remote_model` under a name that does not say cloud is never listed on its machine.

## 16. Decisions

| # | Decision | State |
|---|---|---|
| D1 | Shared router gets a batch lane; direct Ollama also supported | accepted 2026-12-22 |
| D2 | FastAPI, React, SQLite | accepted 2026-12-22 |
| D3 | New projects use trusted machines only | accepted 2026-12-22 |
| D4 | Pipeline graph view returns in M4 | accepted 2026-12-22 |
| D5 | Licence: Apache-2.0 | accepted 2026-12-23: the operator holds the rights |
| D6 | "Uncertain" is what the model says (an `unsure` answer, or `"sure": false`) or what another model disputes. No self-scoring from probabilities. One quality mode per column | accepted 2026-12-23 |
| D7 | When a later call is given up, the answer already held is kept and flagged; a consensus tie takes the first answer | accepted 2026-12-23 |
| D8 | Gold labels carry their source. Labels sent through MCP are `agent`, which never replaces `human` | accepted 2026-12-23 |
| D9 | The Arena counts a row without an answer as wrong | accepted 2026-12-23 |
| D10 | A retrieval failure fails the call (v1 answered without the references). No numpy; 20,000 chunks per project | accepted 2026-12-23 |
| D11 | Images: no Hugging Face token in column specs; v1's estimate and compare screens become a sample run and an Arena | accepted 2026-12-23 |
| D12 | MCP makes no network requests and has no tool for hosts, trust, hours or deletion | accepted 2026-12-23 |

---

## 17. Additions for agent access, M3 and M4

Every change to §5–§12 is in this table. Nothing is removed, renamed or tightened. A test that lists
migrations or contract fields gets the new names added to its list, which does not weaken it.

| § | Addition | Built by |
|---|---|---|
| 5 | Migration `0004`: tables `votes`, `gold`, `arenas`; columns `cells.escalated`, `runs.arena_id`, `runs.arena_label`; triggers (§19, §21) | T32 |
| 5 | Migrations `0005`–`0007`: tables `images`, `node_positions`, `reference_files`, `reference_chunks`; columns `cells.seed`, `cells.sources`, `runs.seeds_from`, `runs.start_after`, `machines.hours`; `hosts.kind` also allows `sd` (§22–§24) | T40 |
| 5 | Migration `0008`: columns `attempts.thinking`, `attempts.thinking_chars` (§27) | issue #88 |
| 5 | Migration `0009`: column `runs.sample_seed`; the run-start body gains `sample_mode?`, `sample_seed?`, the run list's items gain `sample_seed`, `odt run` gains `--sample-mode`, `--sample-seed` (§5 Sampling) | issue #92 |
| 6 | A leased cell that needs another call returns to `pending` with `tries` 0 (§19) | T32 |
| 6 | A run is also `waiting` when it is scheduled for later or its machines are outside their hours (§24) | T40, T48 |
| 7 | Optional `sure` property and line, verify and check messages, `Reference data:` block. A column without `quality` or retrieval sends exactly what it sends today | T34, T43, T44 |
| 8 | `CompletionRequest` gains `images: tuple[str, ...] = ()` as its last field (§22) | T40 |
| 8 | `CompletionResult` gains `thinking: str = ""` as its last field (§27) | issue #88 |
| 10 | Sticky model (§19); `plan()` runs once per call kind (§22); closed machines are left out (§24) | T32, T40 |
| 11 | New routes (§26). `GET /api/cells/{id}` gains `votes` and `sources`. Run and re-run bodies gain optional fields | with each feature |
| 11 | The attempts of `GET /api/cells/{id}` gain `thinking` and `thinking_chars` (§27) | issue #88 |
| 12 | New commands (§26). Export adds `name_flag` (with provenance, when any cell is flagged), `name_sources`, image names. `--model` is optional when every column makes images | T32, T40, T41 |
| 6, 11, 12 | A run may take some of the columns: `column_ids?` on the run-start and preview bodies, `added` in the preview's reply, `odt run --column` (§6) | issue #91 |

Invariants apply to everything new: `votes` and `images` for I1 and I3, embedding, image and check calls for
I4, every new `GET` for I5.

## 18. Agent access: `odt mcp` (T30)

An MCP server over **stdio** for a coding agent, such as opencode, on the same computer.

- **Local.** No listening socket and no outgoing connection. It reads and writes the database in
  `ODT_DATA_DIR` as the CLI does, with or without `odt serve` or `odt engine` running. It never starts a
  process. When no engine holds `engine.lock`, results say so and name the command that starts one.
- **Jobs are PlanSpecs** ([PLANSPEC.md](PLANSPEC.md)). The tools call `odt.planspec`; they do not repeat its
  rules.
- **People only:** adding or changing hosts; trust, drain and hours; widening the machines a project may use;
  deleting anything. A plan's `run.machines` only narrows (PLANSPEC §5).
- Results never contain a host address, a token or the data directory's path.

| Tool | Does |
|---|---|
| `capabilities` | PlanSpec schema, what this build supports, how to write a good plan (PLANSPEC §8) |
| `models` | hosts and machines: name, trusted, drained, healthy, models, slots, last seen |
| `validate` | problems with JSON pointers, or the preview: compiled columns, row 0's messages, calls, machines |
| `submit` | applies the plan (PLANSPEC §4) |
| `projects`, `runs` | lists |
| `status` | RunSummary (§11) and whether an engine is running |
| `summary` | value counts per column (PLANSPEC §6) |
| `results` | one page of rows; input values only with `include_inputs` (PLANSPEC §6) |
| `pause`, `resume`, `stop`, `retry_failed` | as §6. `retry_failed` is refused when a failed cell has a review, because retrying deletes it |
| `export` | CSV, XLSX or JSONL to a new file inside an allowed folder (PLANSPEC §5) |

## 19. Several calls for one cell (M3, M4)

**One call per cell at a time.** After a successful call that is not the last, its answer goes into `votes`,
the cell returns to `pending` with `tries` 0, and `cells.value` stays NULL. The scheduler treats it as any
pending cell. Which call comes next is derived from the column spec, the votes and `cells.escalated`, never
from memory, so a restart continues where it stopped (I6). Columns that depend on the cell wait until it is
`done`.

**The engine seam** (`engine/steps.py`). For each ready cell the dispatcher asks the column's *steps* for the
next call: its kind (`chat` or `image`), role, models, messages, schema, images and parameters. Preparing a
call may itself await a request (retrieval). It hands back each reply, or that the call was given up, and gets
one of: record and continue; done (value, provenance, explanation, flag); failed. The plain column is one
implementation. M3 and M4 add others without editing the dispatcher.

**Provenance (I3).** A `done` cell carries the machine, model, tokens and time of the call whose answer it
stores. Every call is in `attempts`; every valid answer is in `votes`.

**Giving up.** A call is given up when `tries` reaches `max_tries`, on `bad_request`, or on a cut-off reply
(§10). A cell that already holds an answer (a vote, or an image) is finished with it and flagged. A cell with
none fails (I1).

**Sticky model.** When an `ollama` target has nothing in flight, the dispatcher still passes the model it ran
last as `busy_model`, while a ready cell that may use that target needs it and no ready cell for that target
has a higher priority. Without this, one-slot servers reload a model between every two calls. `plan()` is
unchanged.

Migration `0004_trust.sql`:

```sql
-- One row per valid answer. A failure has no answer, so no row (I1); provenance is required (I3).
CREATE TABLE votes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('answer','escalation','voter','verdict')),
  value TEXT NOT NULL,                       -- canonical answer; a verdict is 'yes' or 'no'
  explanation TEXT,
  sure INTEGER CHECK (sure IN (0,1)),
  machine_id TEXT NOT NULL,
  machine_name TEXT NOT NULL,
  served_model TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL,
  completion_tokens INTEGER NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX votes_cell ON votes(cell_id);
CREATE TRIGGER votes_need_a_leased_cell BEFORE INSERT ON votes
WHEN (SELECT status FROM cells WHERE id = NEW.cell_id) != 'leased'
BEGIN
  SELECT RAISE(ABORT, 'a vote needs a leased cell');
END;

ALTER TABLE cells ADD COLUMN escalated INTEGER NOT NULL DEFAULT 0;

-- A re-run starts over: the earlier answers and their flag are not evidence for the new one.
CREATE TRIGGER cells_rerun_starts_over AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  DELETE FROM votes WHERE cell_id = NEW.id;
  UPDATE cells SET flag = NULL, escalated = 0 WHERE id = NEW.id;
END;

CREATE TABLE gold (
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL,
  row_idx INTEGER NOT NULL,
  value TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('human','agent')),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (column_id, dataset_id, row_idx),
  FOREIGN KEY (dataset_id, row_idx) REFERENCES rows(dataset_id, idx) ON DELETE CASCADE
);
CREATE TRIGGER gold_human_label_stays BEFORE UPDATE ON gold
WHEN OLD.source = 'human' AND NEW.source = 'agent'
BEGIN
  SELECT RAISE(ABORT, 'an agent label never replaces a human label');
END;

CREATE TABLE arenas (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  rows TEXT NOT NULL,                        -- JSON list of row indexes
  gold TEXT NOT NULL,                        -- JSON {"<row>": {"value","source"}}; {} = comparison
  created_at TEXT NOT NULL
);
ALTER TABLE runs ADD COLUMN arena_id TEXT REFERENCES arenas(id) ON DELETE CASCADE;
ALTER TABLE runs ADD COLUMN arena_label TEXT;
```

`retry_failed` and resume keep a cell's votes, so only the missing calls are made.

## 20. Cascade, consensus, verify (M3)

`ColumnSpec.extra["quality"]` holds at most one of:

```json
{"cascade":   {"to": ["<tag>"], "values": ["unsure"], "not_sure": true}}
{"consensus": {"voters": ["<tag>", "same"], "min_agree": 3}}
{"verify":    {"by": ["<tag>"], "think": "low", "max_tokens": 2048, "items": true}}
```

The run's models give the first answer in all three. `to` and `by` are tags treated as the same model, like
`run.models`. Because the spec is in the snapshot, it is frozen with the run (I2).

**Cascade.** The first answer is the cell's, unless it is invalid, it is one of `values` (`bool` and
`category` only; PlanSpec's `unsure` option is the usual one), or, with `not_sure`, the model replied
`"sure": false`. Then the answer is kept as a vote (nothing for an invalid one), `escalated` is set, and `to`
gives the cell's answer. An invalid first answer escalates at once, without a retry. With `not_sure`, the
first call's schema gains a required boolean `sure` after `explanation`, and the user message gets one more
block, exactly: `If you are not certain that your answer is right, set "sure" to false.`

**Consensus.** Each voter is one more call with the same messages. `"same"` means the run's model again, at
temperature 0.7 if the column's is 0. After all of them the most frequent answer wins; a tie takes the
earliest. The cell is flagged `disagreement: yes 2, no 1` when fewer than `min_agree` (default: all) gave the
winner. Types: `bool`, `category`, `number`, and arrays of strings (compared as sets).

**Verify.** A second call, by the `by` models, with these messages and schema
`{"ok": boolean, "reason": string}`:

```
system:
You check one label of one record of a dataset.
Reply only with JSON that matches the given schema.

user:
Record:
  <as in the answer call>

Task: <rendered prompt>

Proposed answer: <answer>

Is the proposed answer right for this record? Reply with ok true or false and a short reason.
```

The first answer is stored either way. `ok: false` flags the cell `verify: <reason>` (200 characters at most).

The verdict call thinks at the level the verify setting says, not at the column's: `think` is one of `off`,
`low`, `medium`, `high`, and its default is `low`. A model that cannot turn thinking off answers at `low` but
not at `off`, so the default works for it, and a column whose generator runs at `off` can still have its
answers verified. `max_tokens` (a whole number from 1 to 200000) sets the verdict call's token limit; unset,
it is 1024 when the verdict does not think and 8000 when it does. Either way the limit is never fewer than
512, the least a verdict of `ok` and a reason can answer with. The column's `think` and `max_tokens` never
reach the verdict call: the reviewer is another model doing another job.

**Verify, item by item.** `items` is a boolean of the `verify` mode, false when absent. It is for a `json`
column whose schema is an array; the server refuses it on any other column. Each item of the answer is then
verified with its own call: the same messages and schema as above, with `Proposed answer:` the one item, as
compact JSON, the way the stored value holds it. The calls follow the answer in the order of the list, one at
a time, and a restart continues where it stopped: which item comes next is read from the verdict votes the
cell holds, never from memory. The stored value is still the generator's (verify only flags). An empty list
makes no verdict call and is never flagged. A verdict `ok: false` rejects its item; when every item has one,
the cell is flagged `verify: item 2: <reason>` — every rejected item, in order, `; ` apart. A verdict call
given up leaves its item unverified, and the items after it are not asked about: the cell is done and flagged
`unverified: item 2: <error>` (`items 2 to 3` when more follow), behind the items already rejected:
`verify: item 1: <reason>; unverified: items 2 to 3: <error>`. The flag is 200 characters at most; the
reasons and the error are shortened first, so that the items stay named. A preview counts one verdict for each
item up to the schema's `maxItems`; a list without one counts as one item, so the run can make more calls.
Without `items`, the whole list is one call, as above.

**Flags after giving up** (§19): `escalation failed: …`, `only 2 of 3 answered`, `unverified: …` (naming
the items, above, when a list is verified item by item). A flagged
cell is `done`: dependent columns use it, and it counts in `needs_review` until someone reviews it.
When the
call given up was cut off (§7), `only 2 of 3 answered` is followed by `: ` and that message, so every such
flag says what to change.

A model that no allowed machine serves leaves the run `waiting`, naming the model. The start dialog and
`odt run` list every model each column needs and the machines that have it. Invalid: two modes at once,
consensus on free text, `values` on other types, `items` on anything but a json array column, `quality` on an
image column.

## 21. Gold set and Arena (M3)

**Gold** is the right answer for one row and column, typed like the column, with its source. The web app and
CLI write `human`; labels arriving through MCP are `agent` whatever the plan says. Ways in: labelling blind
(row data, no model answer shown); the reviews of a run (`accept` → the value, `edit` → the edit, `reject` →
left out); a data column, refused if the column's context would show it to the model; PlanSpec (§25).

**Arena.** A column, a list of contenders `{label, models, column_version_id?, image_model?}`, and rows. Rows default to
the gold rows of the newest dataset that has gold for the column. Each contender is an ordinary run with
`arena_id`, with cells only for those rows: the column and the columns it depends on. Gold is copied into
`arenas.gold` when the arena is created. Arena runs are left out of run lists and `/api/status`. An arena over
rows without gold is a **comparison**: answers side by side, no scores.

**Image columns** (§16 D11, v1's compare screen) are always a comparison: gold is not used, and the request
says which rows of the current data. A contender names `image_model`; its run makes one picture per row of
the column with that model, without the column's `check` (the model's first picture is the one compared) and
with every other setting of it, frozen in the run's snapshot only, so the column is not changed. `models` are
then for the chat columns it depends on, and may be empty. No row is marked as differing. The report gives
each contender's `image_model`, and no tokens.

**Report**, per contender, computed separately for human and agent gold (agreement with an agent is not
accuracy, and the report says so):

| Field | Definition |
|---|---|
| `n`, `answered`, `failed` | gold rows; rows with an answer; failed cells |
| `accuracy`, `interval` | correct / `n` (no answer counts as wrong); 95% Wilson interval |
| `kappa` | `bool`, `category`: Cohen's κ of gold against answers, `(no answer)` being a class of its own; null when undefined |
| `confusion` | gold × answer counts, for the same types |
| `mae` | `number`: mean absolute error over answered rows |
| `flagged`, `accuracy_unflagged` | flagged cells; accuracy over the others |
| `seconds_per_cell`, `tokens_per_cell` | mean per cell of the sum over its attempts |
| `projected_seconds` | `seconds_per_cell` × dataset rows / slots of the eligible machines |

`cells.value` is scored, never the effective value: a review must not raise a model's score. `text` matches
trimmed and case-folded; `json` by parsed equality, arrays of strings as sets.

## 22. Images (M4)

**Host kind `sd`** is `sd_server/`, unchanged: `odt host add NAME URL --kind sd`. Discovery is `GET /health`
and `GET /models` (downloaded ids are the machine's models). One machine per host, `slots` from
`max_concurrency` (default 1), trusted as an `ollama` host is. `plan()` runs once for chat calls with chat
hosts and once for image calls with `sd` hosts.

**Column:** `type: text`, `explain: false`, and `ColumnSpec.extra["image"]`:

```json
{"model": "<repo id>", "negative_prompt": "", "width": 512, "height": 512, "steps": 30, "guidance": 7.5,
 "seed": null, "num_images": 1, "loras": [{"id": "<repo id>", "scale": 1.0}], "scheduler": "default",
 "name_from": null, "format": "png"}
```

The prompt is rendered by the §7 rules and sent alone. The run's `models` do not apply to it.

**Call:** `POST {base}/generate` with `model_id, prompt, negative_prompt, width, height, steps,
guidance_scale, seed, num_images, loras, scheduler` → `{images: [base64 PNG], seed_used, elapsed_sec}`. ODT
chooses the seed when it is null, and a new one for every retry. A token is never stored in a spec or sent.
Timeout: the larger of the run's and 600 s. 400 or 422 → `bad_request`; other errors as §8; no image in the
reply → `invalid`. Stop sends `POST /cancel` only to a host with one of our generations in flight.

**Files:** `$ODT_DATA_DIR/files/<project_id>/images/<image_id>.<png|jpg>`. ODT chooses every name; row data is
never part of a path. Each image has an `images` row. The cell's value is the chosen image's path relative to
the data directory, its model the `sd` model, its tokens 0.

**Gallery.** Choosing another candidate is an `edit` review holding that image's path (it must belong to the
cell); approve is `accept`; reject is `reject`. A re-run keeps older images as history. Re-run takes
`{"same_seed": true}`; a new run with `seeds_from` reuses a run's seeds by row and column.

**Names** are made at export and zip time: the row's `name_from` value reduced to letters, digits, `_` and
`-`, 80 characters at most, else `row<idx>`; a collision adds `_row<idx>`, further images `_2`, `_3`. The CSV
export writes these names, and the zip holds `images/` beside it.

**Image inputs (optional).** A text column with `extra["images"] = ["<column>"]` sends those images with its
call: an earlier image column, or an imported image column of the data. `CompletionRequest.images` holds
`data:` URIs, appended to the user message as content parts: `ollama` hosts
`{"type":"image_url","image_url":"data:…"}` (as Ollama documents it), routers
`{"type":"image_url","image_url":{"url":"data:…"}}`. With no images the request body is unchanged. It needs a
vision model. Image files in data are copied in when a plan is submitted, under the path rules of PLANSPEC §5,
into `files/<project_id>/inputs/`; a path found in row data is never opened at run time.

**Make-and-check (optional).** `extra["image"]["check"] = {"models": ["<tag>"], "prompt": "…",
"max_attempts": 3}`. After generating, a chat call with the image asks a vision model:

```
system:
You check one generated image. Reply only with JSON that matches the given schema.

user:
The image was made from: <rendered image prompt>

Check: <check prompt>

Does the image pass? Reply with ok true or false and a short reason.
```

A pass finishes the cell. A fail marks the image rejected and generates again; after `max_attempts` the cell
is finished with the last image and flagged `check failed: <reason>`. A check given up flags `unchecked`.

Migration `0005_images.sql`:

```sql
-- hosts.kind gains 'sd'. SQLite cannot alter a CHECK, and dropping hosts cascades to machines,
-- so both are copied aside and put back inside the migration's transaction.
CREATE TABLE hosts_keep AS SELECT * FROM hosts;
CREATE TABLE machines_keep AS SELECT * FROM machines;
DROP TABLE hosts;
CREATE TABLE hosts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('ollama','router','sd')),
  base_url TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
INSERT INTO hosts SELECT id, name, kind, base_url, settings, enabled, created_at FROM hosts_keep;
INSERT INTO machines SELECT * FROM machines_keep;
DROP TABLE hosts_keep;
DROP TABLE machines_keep;

CREATE TABLE images (
  id TEXT PRIMARY KEY,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  file TEXT NOT NULL UNIQUE,                 -- relative to the data directory; ODT names it
  seed INTEGER NOT NULL,
  params TEXT NOT NULL,                      -- JSON, the request as sent
  machine_id TEXT NOT NULL,
  machine_name TEXT NOT NULL,
  served_model TEXT NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  current INTEGER NOT NULL DEFAULT 1,        -- 0 once the cell was re-run
  verdict TEXT CHECK (verdict IN ('accepted','rejected')),
  verdict_reason TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX images_cell ON images(cell_id);
CREATE TRIGGER images_rerun AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  UPDATE images SET current = 0 WHERE cell_id = NEW.id;
END;
ALTER TABLE cells ADD COLUMN seed INTEGER;   -- wanted seed for the next generation
ALTER TABLE runs ADD COLUMN seeds_from TEXT; -- run whose seeds to reuse
CREATE TABLE node_positions (
  column_id TEXT PRIMARY KEY REFERENCES columns(id) ON DELETE CASCADE,
  x REAL NOT NULL,
  y REAL NOT NULL
);
```

## 23. Reference documents and retrieval (M4)

A project holds reference files: `.csv` (one chunk per row, `name: value` lines), `.pdf` (page by page),
`.txt` and `.md`; prose in windows of 800 characters overlapping by 100. At most 50 MB a file and 20,000
chunks a project. Originals are kept in `files/<project_id>/reference/`, chunks and vectors in the database.

**Embeddings:** `POST {base}/api/embed {"model", "input": […]}` (16 texts at most) on `ollama` hosts only, and
only on machines the project allows (I4): both reference text and queries are project data. One embedding
model per project. Vectors are stored as unit-length float32; similarity is `math.sumprod`. The engine builds
the index and resumes it after a restart (I6).

**Column:** `ColumnSpec.extra["retrieval"] = {"top_k": 3}`. The query is the values of the cell's context
joined by spaces. The best chunks go into one block just before `Task:`:

```
Reference data:
  [1] (<source>) <text>
```

A run uses the files added before it was created and not removed before then (I2), and waits while one of
them is not ready. A failed retrieval is a failed attempt: the model is never asked without its references.
The sources are stored in `cells.sources`, shown in the inspector and exported as `name_sources`.

**Long code lists (optional).** A `category` column with no `options` and
`{"top_k": 20, "options_from": "<reference CSV column>"}` takes its answer enum from that column of the
retrieved rows.

Migration `0006_reference.sql`:

```sql
CREATE TABLE reference_files (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,                    -- a label, never used as a path
  file TEXT NOT NULL,                        -- relative to the data directory
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  embedding_model TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','ready','failed')),
  error TEXT,
  chunk_count INTEGER,
  added_at TEXT NOT NULL,
  removed_at TEXT
);
CREATE TABLE reference_chunks (
  file_id TEXT NOT NULL REFERENCES reference_files(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  source TEXT NOT NULL,
  text TEXT NOT NULL,
  embedding BLOB,                            -- float32, unit length; NULL until embedded
  PRIMARY KEY (file_id, ord)
);
ALTER TABLE cells ADD COLUMN sources TEXT;   -- JSON list of the sources the model saw
CREATE TRIGGER sources_rerun AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  UPDATE cells SET sources = NULL WHERE id = NEW.id;
END;
```

## 24. Night shift and graph view (M4)

`machines.hours` is JSON `[{"days": [0..6, Monday = 0], "from": "22:00", "to": "07:00"}]` in the server's
local time; `days` may be left out; NULL means always; `to` earlier than `from` crosses midnight. Outside its
hours a machine gets no new lease; calls in flight finish. Nothing is leased for a run before its
`start_after`. Either leaves the run `waiting` with the reason and the time. People set hours; a plan may set
a start time, never hours.

```sql
-- 0007_schedule.sql
ALTER TABLE machines ADD COLUMN hours TEXT;      -- JSON list of windows; NULL = any time
ALTER TABLE runs ADD COLUMN start_after TEXT;    -- ISO-8601 with offset
```

**Graph view** (D4): one node for the data's columns and one per output column; wires are `context` and
`condition.field`. Connecting or removing a wire edits the column, which creates a version. Positions live in
`node_positions`, so moving a node does not; they start from imported v1 `NodeX`/`NodeY`, else an automatic
layout. Library: `@xyflow/react`.

## 25. PlanSpec keys added by M3 and M4

PlanSpec v1 does not have these and rejects them. The task that builds a feature adds its key to
PLANSPEC.md, the schema and `capabilities()`, exactly as here.

| Key | Holds | Milestone |
|---|---|---|
| `columns[].quality` | at most one of `cascade`, `consensus`, `verify` as in §20 (compiles to `extra.quality`), and optionally `gold` | M3 |
| `columns[].quality.gold` | `{"source": "human"\|"agent", "labels": [{"row": 1, "value": "yes"}]}` or `{"source": …, "column": "<data column>"}`. `row` is the number `results` returns, from 1. Applied to the gold set, not part of the spec | M3 |
| `references` | `{"embedding_model": "<tag>", "files": ["./codebook.pdf"]}`, under the path rules of PLANSPEC §5 | M4 |
| `columns[].retrieval` | §23 | M4 |
| `columns[].image` | output: §22's `extra.image`, `check` included | M4 |
| `columns[].images` | input: names of image columns, §22 | M4 |
| `data.images` | names of data columns whose values are image files to import | M4 |
| `run.schedule` | `{"start_after": "<ISO-8601 with offset>"}` | M4 |

`gold.source` is what the file claims; through MCP it is always recorded as `agent` (§21).

## 26. Routes and commands added

```
M3  GET|POST /api/projects/{id}/gold          ?column_id ; POST {column_id, labels | from_run | from_column, dataset_id?}
    GET      /api/projects/{id}/gold/queue    ?column_id&limit → rows without a label
    GET|POST /api/projects/{id}/arenas        POST {column_id, contenders[], rows?}
             contender: {label?, models[], column_version_id?, image_model?}; image columns: §21
    GET      /api/arenas/{id}                 the report
    GET      /api/arenas/{id}/rows?offset&limit
    POST     /api/projects/{id}/runs/preview  {models[], sample_rows?, sample_mode?, sample_seed?, priority?} → what a run would do; writes nothing
M4  GET      /api/images?project_id&filter&offset&limit     GET /api/images/{id}/file
             also ?run_id and ?cell_id → {total, offset, counts, items[] of image cells with their images[]}
    GET      /api/images/options              models, LoRAs and schedulers of the image servers
    POST     /api/images/zip                  {project_id? | cell_ids?}
    POST     /api/cells/rerun                 {cell_ids, same_seed?} → {rerun[], refused[{cell_id, detail}]}
    POST     /api/cells/{id}/rerun            also {same_seed?}
    GET|POST /api/projects/{id}/references    DELETE /api/references/{id}
    GET      /api/runs/{id}/counts?column_id
    GET      /api/projects/{id}/graph         PUT /api/columns/{id}/position
    POST     /api/projects/{id}/config        a v1 config CSV
    GET      /api/planspec/schema
    GET      /api/machines/usage                        cells and tokens per machine
    GET      /api/projects/usage                        [{project_id, prompt_tokens, completion_tokens}]:
             every call of every run; a project whose calls reported no count is left out
    GET      /api/hosts/{id}/models           POST /api/hosts/{id}/models/pull {name, kind?: model|lora, token?}
    GET      /api/hosts/{id}/models/pull/{job}
    DELETE   /api/hosts/{id}/models?name=
    GET      /api/hosts/{id}/activity             an sd host: what it is doing, its log, its machine's load
    PATCH    /api/machines/{id}               also {hours?}
    POST     /api/projects/{id}/runs          also {seeds_from?, start_after?, sample_mode?, sample_seed?}; preview takes start_after too
    GET      /api/projects/{id}/runs          items also {sample_seed}
    GET      /api/schedule                    the server's time; each machine's hours and why they close it now
```

The gold POST's ``dataset_id?`` pins the labels to the data they are of; ``from_run`` takes none — a run's labels are of the run's own data.

```
odt mcp
odt plan validate|submit FILE
odt gold set PROJECT --column NAME (--file labels.csv | --from-column X | --from-run RUN)
odt gold show PROJECT --column NAME
odt arena PROJECT --column NAME --model A --model B … [--rows N] [--wait] ; odt arena report ID
odt ref add PROJECT FILE --embedding-model TAG ; odt ref list|remove
odt images zip RUN --out images.zip
odt machine hours HOST/MACHINE [22:00-07:00 …|always] ; odt run … --at TIME
```

Rows a person or an agent writes or reads by hand count from 1: a plan's gold, `results`, the labels file
(`row,value`) and `odt gold`. The HTTP API's `row` and `row_idx` count from 0.

## 27. Thinking text (issue #88)

A server sends a model's reasoning beside the completion, in `choices[0].message.reasoning` or
`reasoning_content` (§8). ODT counts its characters and drops the text. It now keeps both, per attempt.

**Storage: every attempt of a call that asked for thinking, capped.** Migration `0008_thinking.sql`:

```sql
-- The reasoning a server sent with a completion, for a call that asked for thinking.
-- Both NULL when the call did not ask, or the reply carried none.
ALTER TABLE attempts ADD COLUMN thinking TEXT;           -- at most the first 16384 characters
ALTER TABLE attempts ADD COLUMN thinking_chars INTEGER;  -- characters the server sent, before the cut
```

- The engine stores them when the call's `think` is not `off` and the reply carried reasoning. A call with
  thinking off stores nothing, even if the model sends reasoning all the same: nothing changes for it.
- A reply that was read counts whatever its outcome, so an `invalid` answer shows what the model was
  thinking. No reply (timeout, unreachable, an error status) means no thinking, and a reply thrown away
  under §9 leaves no thinking, as it leaves no answer. Thinking is never a value (I1).
- Characters are Unicode code points. A code point that cannot be stored (an unpaired surrogate) is replaced,
  so reasoning text never fails a cell.
- It may repeat the row's data. It stays in the database beside the rows and is never logged.

**The bound.** At most 16,384 characters (at most 64 KiB) for each attempt that has a reply, so N cells with
A such attempts add at most N·A·16,384 characters. The cap stops runaway reasoning; it does not shrink the
usual case. At the 5,700 characters an answer measured in issue #88, 630,000 thinking cells add about 3.6 GB
of mostly Latin text. Deleting the project frees that space for reuse; the database file does not shrink.

Keeping it only for samples, or only for failed or flagged cells, would leave an ordinary finished cell
with no thinking to show, which is what the issue asks for. A per-run switch is a new setting on the run
form, the API, the CLI and PlanSpec; it can be added later without changing what is stored here.

**Contract (§8).** `CompletionResult` gains `thinking: str = ""` as its last field: the first 16,384
characters of the reasoning, `""` when the reply carried none. `thinking_chars` stays the character count
of all of it, which `odt bench` uses.

**API (§11).** The attempts of `GET /api/cells/{id}` gain `thinking: string | null` and
`thinking_chars: number | null`. The grid (`GET /api/runs/{id}/cells`), SSE, `RunSummary` and MCP are
unchanged: they stay small, and thinking is read when a person opens one cell.

**Export.** Unchanged: thinking is not exported, in any format, with or without provenance. An export
carries answers, and on a large run the thinking is gigabytes. An export option is a later question.

**Token count.** The reply ODT reads (§8) gives one output count, `usage.completion_tokens`, for the
thinking and the answer together. So thinking is measured in **characters**, and no token count is estimated
from them. Reading a separate count that some servers send
(`usage.completion_tokens_details.reasoning_tokens`) would be a new wire-format fact, not verified here.

**UI (§13).** In the attempts list of the cell panel, an attempt with thinking has a disclosure, closed at
first. Its label gives the characters of thinking and says that the attempt's output tokens include it,
with no separate count; a cut text is labelled with both lengths. Opening it shows the text. An attempt
without thinking looks as before. The phone view is status only, so nothing is added there.
