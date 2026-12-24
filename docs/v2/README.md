# OpenDataTagger v2

Fills columns of a CSV (or TSV, JSONL, XLSX) using language models on your own machines: a web app, an
engine that works through the rows, and a command line. Rows are sent only to machines you trust.

v2 is the current version. It replaces the v1 Django app, which still lives in [`AthensMT/`](../../AthensMT/README.md)
until the operator retires it; bringing v1's projects over is one command, [UPGRADE.md](UPGRADE.md).

> [!NOTE]
> How far to trust it: one trial of an earlier build (text columns, 12 synthetic rows) ran on real Ollama
> servers without failures. Image generation, reference lookups and the router have only run against the fake
> servers of the tests. The [demo](../../demo/README.md) and the screenshots use made-up data and stand-in
> servers; speeds, times and scores there measure nothing.

## Install

You need [uv](https://docs.astral.sh/uv/) (or pipx) and a running [Ollama](https://ollama.com) (or a router in
front of several) to answer. Install the wheel of the
[latest release](https://github.com/ictashik/OpenDataTagger/releases/latest); it has the web app in it:

```bash
uv tool install https://github.com/ictashik/OpenDataTagger/releases/download/v2.0.0/odt-2.0.0-py3-none-any.whl
odt serve
```

To build it yourself instead, with Node 22.22.2 or newer and `make`:

```bash
make dist                                              # dist/odt-2.0.0-py3-none-any.whl, web app included
uv tool install dist/odt-2.0.0-py3-none-any.whl        # or: pipx install dist/odt-2.0.0-py3-none-any.whl
```

If your shell then says `odt: command not found`, run `uv tool update-shell` (with pipx: `pipx ensurepath`)
and open a new terminal.

Or without installing: `uvx --from dist/odt-2.0.0-py3-none-any.whl odt serve`. The wheel is all another
computer needs; it runs on macOS and Linux with Python 3.12 or newer.

## First run

1. `odt serve` prints an admin token once and keeps it in `~/.odt/token`. Open <http://127.0.0.1:8600> and
   sign in with it.
2. **Fleet**: add your Ollama (`http://127.0.0.1:11434`) and probe it. One on this computer is trusted; any
   other machine starts untrusted until you say it may receive rows.
3. **Projects**: drop a file, add output columns, run a sample, then the whole file.
4. **Review** what needs a person, then **Export**.

The same from a terminal: `odt --help`. For a coding agent: [MCP.md](MCP.md) and [PLANSPEC.md](PLANSPEC.md).

## Settings

All are environment variables.

| Variable | Meaning |
|---|---|
| `ODT_DATA_DIR` | database and token; default `~/.odt` |
| `ODT_ADMIN_TOKEN` | use this token instead of a generated one |
| `ODT_ALLOWED_HOSTS` | host names the server answers to, besides IP addresses, `localhost` and its own name |
| `ODT_MAX_UPLOAD_MB` | largest upload; default 50 |
| `ODT_WEBHOOK_URL` | told when a run finishes, fails, waits or is paused by the engine |
| `ODT_PLAN_ROOTS` | folders `odt mcp` may read besides its own, see [MCP.md](MCP.md) |

## Being told when a run ends

- **In the browser:** the bell in the top bar. Browsers allow notifications on `localhost` or over HTTPS only,
  so a phone or another computer on plain HTTP has no bell.
- **By webhook:** set `ODT_WEBHOOK_URL` where the engine runs (`odt serve`, `odt engine`, `odt run --wait`).
  It receives a JSON `POST`:

  ```json
  {"event": "finished", "text": "OpenDataTagger: run 2 of notes finished: 40 of 40 cells answered, 0 failed.",
   "project": {"id": "…", "name": "notes"},
   "run": {"id": "…", "number": 2, "status": "finished", "wait_reason": null},
   "counts": {"total": 40, "done": 40, "skipped": 0, "failed": 0, "pending": 0}}
  ```

  `event` is `finished`, `failed` (finished with errors), `waiting` or `paused`. It never carries row data or
  answers.

## Other devices

`odt serve` answers this computer only. `odt serve --host 0.0.0.0` lets a phone on your network watch a run
(**Connect a phone** shows a one-time QR code). It is plain HTTP: anyone on the way can read what is sent, so
use it only on a network you trust.

## Docker

The second way to install. Ollama and the image server stay outside the container: a container on a Mac
cannot use the Apple GPU.

```bash
docker build -f Dockerfile.v2 -t odt:v2 .
docker run -d --name odt -p 127.0.0.1:8600:8600 -v odt-data:/data odt:v2
docker logs odt        # the admin token, once
```

- **Keep the data in a named volume** (`-v odt-data:/data`), not a folder shared from a Mac or Windows host:
  SQLite's write-ahead log and the engine's lock can be unreliable there.
- **Publish to this computer only** (`-p 127.0.0.1:8600:8600`). The app inside listens on all of the
  container's interfaces; `-p 8600:8600` would open it to your network.
- **Ollama on the same computer** is reached as `http://host.docker.internal:11434`. From inside a container
  that is not this computer's loopback, so **it starts untrusted and runs wait** until you trust it: in
  **Fleet**, or

  ```bash
  docker exec odt odt host add this-computer http://host.docker.internal:11434 --kind ollama
  docker exec odt odt machine trust this-computer/this-computer
  ```

  On Linux, add `--add-host=host.docker.internal:host-gateway` to `docker run`, and have Ollama listen where
  the container can reach it (`OLLAMA_HOST`), without opening it to your network.
- **Update:** build again, `docker rm -f odt`, run again. The volume keeps your projects.

### Try it with the demo

Twelve invented letters to a town council and a stand-in model server ([the demo](../../demo/README.md)), all
inside the container. The stand-in has to run there too: the demo's job only uses models on the server's own
computer, which to the container is the container. With the container running, from the repository folder:

```bash
docker cp demo odt:/tmp/demo
docker exec -it odt python /tmp/demo/fake_model.py   # the stand-in; leave it running
```

When it says it is up, in a second terminal in the same folder:

```bash
docker exec odt odt host add demo http://127.0.0.1:48802 --kind ollama
docker exec odt odt plan submit /tmp/demo/planspec.json        # prints the run's id
docker exec odt odt status                                     # repeat until it says finished
docker exec odt odt export RUN_ID --out /tmp/results.csv       # RUN_ID: that id, or its first 8 characters
docker cp odt:/tmp/results.csv .
```

The run is in the browser too, under **Projects** → **council-letters**, with its own CSV download. When you
are done, stop the stand-in with Ctrl-C, use **Delete project…** on the project's **Data** page, and remove the
`demo` host under **Fleet**.

## More

- [UPGRADE.md](UPGRADE.md): bringing v1's projects into v2, and upgrading a v2 folder.
- [The demo](../../demo/README.md): a synthetic dataset and a job file, run end to end without Ollama.
- [CONTRIBUTING.md](../../CONTRIBUTING.md): setting up the repository, the checks, and changing a contract.
- [PLANSPEC.md](PLANSPEC.md) and [MCP.md](MCP.md): the job file and the MCP server, for a coding agent.
- [DESIGN.md](DESIGN.md): what is being built, and the invariants (I1–I8).
