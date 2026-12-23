# Security review (T51)

What was checked for [M5](plan/M5.md), against the code on `integration/m4`
(T40–T48) and, read-only, the path handling of `task/T49`. Every line marked
*tested* has a test in [tests/security/](../../tests/security); the test names
are the claim, and a test that can fail does. Synthetic data only, fake servers
only, a new data directory per run (RULES §5).

Date of review: 23 December 2026. Checked at `integration/m4` `9062736` plus
`task/T49` `bfba6d4`.

## The checklist

| # | What | Verdict | Where |
|---|------|---------|-------|
| 1 | Every route refuses without a session or token | tested | `test_routes_refuse.py` walks the app's own route table, so a route added later is covered the day it is added; `test_signing_in.py` adds wrong-token, forged-cookie and rate-limit checks |
| 2 | Pairing codes expire and work once | tested | `test_signing_in.py` (once, expiry, typed loosely, only the latest 20 live, needs a signed-in computer to make one) |
| 3 | Upload and body limits | tested | `test_guard.py`: 2 MB JSON body → 413; upload over `ODT_MAX_UPLOAD_MB` → 413; a stranger's oversized body meets the 401 first, so no unauthenticated request is read |
| 4 | Path handling — uploads | tested | `test_path_handling.py`: the uploaded file's name is a label, never a path; nothing lands outside the database |
| 5 | Path handling — export | tested | The API export streams a response, never writes; the MCP `export` writes only through `jobs.new_file`, which refuses anything outside the plan's folders, inside the data directory, of the wrong suffix, or already there (`test_path_handling.py::TestMcpPlaces`) |
| 6 | Path handling — images | tested | ODT names every file itself, `files/<project>/images/<id>.<ext>`; `path_of` and `stored_file` accept only that shape and follow no link out (`test_path_handling.py::TestImageFiles`, `TestPathOf`) |
| 7 | Path handling — zip | tested | Zip member names are built from `safe_name` (letters, digits, `_`, `-` only) and from ODT's own names; the route's stem is reduced the same way (`routes_images.py`) |
| 8 | Path handling — reference files | tested | The name a file came with is a label (`label_of`); the file is kept under an ODT-chosen name (`test_path_handling.py::TestZipAndLabels`) |
| 9 | Path handling — PlanSpec sources | tested | A plan reads only inside its folders and outside the data directory; links are followed to their refusal; secret-looking names (`.env*`, `*.pem`, `*.key`, `id_*`) are never read (`test_path_handling.py::TestPlanFiles`) |
| 10 | Path handling — MCP | tested | As 5 and 9; `Place.broad` refuses relative paths when the working folder is the home folder or above it |
| 11 | Formula injection in CSV | tested | `test_formula_injection.py`: a value a model produced that starts `=`, `+`, `@`, tab or CR is prefixed with `'`; a plain number such as `-2` is not touched |
| 12 | Formula injection in XLSX | tested | Every cell is written with `data_type = "s"` (text), and the `'` prefix is applied as well |
| 13 | No request to an address that is not a configured host | tested | Providers build their clients with `trust_env=False` and `follow_redirects=False`, and only ever use a host row's `base_url` (`test_outbound.py` shows a poisoned `HTTP_PROXY` changes nothing); the webhook goes only where `ODT_WEBHOOK_URL` points and its address is never logged (`test_outbound.py`); host addresses are set only by a signed-in admin (`routes_hosts.py`, `test_routes_refuse.py`) |
| 14 | Logs without row data or tokens | tested, with finding F1 | `test_logs.py`: an MCP tool that raises says the type and nothing of the row; a validation error on the models route does not echo a download token; the engine logs ids and type names; the webhook failure logs no address. **But see F1: the first start prints the token to stderr, and a service that keeps stderr keeps the token.** |
| 15 | The MCP tool list against DESIGN §18 | tested | `test_mcp_tools.py`: the list is exactly §18's table plus the `arena`/`arena_report` pair §21 and §26 added; no tool for hosts, trust, drain, hours or deletion (D12); the tools need no internet socket. `tests/integration/mcp/test_mcp.py` pins the same list from the other side |
| 16 | Dependencies with known vulnerabilities | audited | See the table below (23 December 2026) |
| 17 | DNS rebinding, CSRF, cookie flags, security headers | tested | `test_guard.py` (Host check, Origin/Sec-Fetch-Site check, no CORS header ever), `test_signing_in.py` (HttpOnly, SameSite=Strict, Secure over HTTPS), `test_routes_refuse.py` (nosniff, X-Frame-Options, CSP) |
| 18 | Image inputs never open paths found in row data (I4) | tested | A row value is only ever a file if it is, to the letter, a name ODT gave (`is_stored_name`/`stored_file`); plan-supplied image paths are read under the PLANSPEC §5 rules (`test_path_handling.py::TestImageFiles`; T49 keeps this — its `check_images` goes through `checked_file`) |
| 19 | Webhook content | tested | It carries the project, the run, its counts and, waiting only, the wait reason — never row data (`test_outbound.py`; `tests/integration/engine/test_webhook.py` covers the sending side) |

## Findings

Severities are this reviewer's. F1–F4 are listed for the lead; none of them is
fixed by a code change inside a task PR, because each one changes what DESIGN
§15 (or the export contract of §12) says, and RULES §5.6 forbids that here.

| # | Finding | Severity | Why it stands |
|---|---------|----------|---------------|
| F1 | **The admin token printed on first start ends up in service log files.** `odt serve` prints the generated token to stderr once (DESIGN §15: "printed once"). Under a service manager, `nohup` or a container log, stderr is kept — and the token does not expire, so the log file becomes a permanent admin credential for anyone who can read it. | medium | The design says "printed once", not where. Options: print only when stderr is a terminal; print to stdout and let the operator redirect; or write it to a 0600 file and say so. That is a §15 contract change — for the lead. The mode-0600 token file already exists, so the printed copy is a convenience. |
| F2 | **Input columns are exported unguarded.** The CSV/XLSX formula guard covers values a model or reviewer produced; the operator's own input columns are written exactly as uploaded (documented in `ingest/export.py`). Opening an export whose *input* column holds `=cmd\|…` runs it in the spreadsheet. | low (accepted by design) | Changing it would contradict the export's stated contract (§12: input columns in original order, values as they are). If the lead wants inputs guarded too, that is a contract decision. The warning belongs in the export screen and the docs. |
| F3 | **Plain-HTTP LAN exposure.** `odt serve --host 0.0.0.0` warns on start, and the session cookie is only `Secure` over HTTPS — over plain HTTP the token and the cookie travel in the clear to anyone on the path. | medium (operational) | The warning exists (`serve.py`). The fix is operational, not code: serve behind TLS, or bind loopback and tunnel. Worth a README paragraph in T50/T52 rather than a contract change. |
| F4 | **A machine reached through a tunnel looks like this computer.** A tunneled host has a loopback `base_url`, so its machines start trusted and the Models page shows this computer's hardware and "fits" for them (the handoff lists this too). | medium (known gap) | Trust at a loopback address is §15's rule; a tunnel is indistinguishable from a local server by address alone. A contract question for the lead (e.g. mark loopback hosts that answer as a different machine, or let the operator flag a host as remote). |
| F5 | **`pillow 13.0.0` has one known advisory (CVE-2026-137940) and no fixed release exists.** See the table below. | low | ODT never imports `Pillow.ImageMath`, where the bug lives; image bytes are read behind the upload, import and pixel limits. Takes a lock change when a fixed Pillow lands. |

## Dependencies (audited 23 December 2026)

- **Python (v2, `uv.lock`, 54 packages):** `pip-audit` against the exported
  lock found **one** known vulnerability:
  `pillow 13.0.0 — CVE-2026-137940` (GHSA-rr9w-vmjp-9cg9, *ImageMath integer
  division and modulo can trigger a hardware exception*; every release up to and
  including 13.0.0 is affected, and **no fixed release exists yet**). Risk: low
  for ODT — the bug is in `Pillow.ImageMath`, which ODT never imports; ODT uses
  Pillow to open PNG/JPEG and to save JPEG, behind the upload and import limits.
  Listed as a finding (F5) because a fix means waiting for, then taking, a new
  Pillow; re-run `pip-audit` when one lands.
- **Web (`web/package-lock.json`):** `npm audit` reports 0 vulnerabilities; the
  122 production packages were cross-checked against the OSV advisory database
  directly (the machine this ran on could not reach `registry.npmjs.org`; the
  audit ran through a mirror, so the cross-check is the stronger of the two).
- **v1 (`AthensMT/requirements.txt`):** the same single pillow advisory, no
  other. v1 is unchanged by this review (read as reference only).
- Re-run with:
  `uv export --locked -o /tmp/reqs.txt && uv tool run pip-audit -r /tmp/reqs.txt`
  and `cd web && npm audit`.

## What was checked and found sound (no test added: covered above or by construction)

- **Stateless sessions.** The cookie carries its expiry and a MAC under a key
  derived from the token (scrypt); changing the token signs everybody out
  (`test_signing_in.py`). A restart signs nobody out — by design.
- **Login guessing.** Ten refusals per client a minute (`LoginLimiter`), and
  the comparison of tokens and signatures is constant-time (`same_secret`).
- **Host addresses.** Only a signed-in admin sets one; no endpoint fetches a
  URL from row data; a host whose address changes loses its machines' trust
  (I4, `routes_hosts.py`).
- **Cloud models (I4).** Refused at run creation, preview and dispatch unless
  `ODT_ALLOW_CLOUD_MODELS=1` is in the environment of the process; no plan key,
  API call or MCP tool can turn it on (`odt/config.py`, tested elsewhere).
- **XLSX upload bombs.** An uploaded workbook is limited in unpacked size,
  rows, text and cells (`ingest/tables.py`).
- **The MCP server** makes no network requests and never starts a process
  (§18, D12): the tools open the database and read files, and
  `test_mcp_tools.py` shows an internet socket is not needed.
- **Upload limits** apply to both upload routes (dataset and references)
  through the guard's `_UPLOAD_PATH`, with room for the multipart framing.

## How to re-run

```sh
make setup
uv run --locked pytest tests/security      # the tests in this review
make check                                 # everything, including these
```
