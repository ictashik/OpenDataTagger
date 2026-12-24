# `odt mcp`: tagging jobs from your coding agent

A coding agent such as opencode writes a job file ([PlanSpec](PLANSPEC.md)), `odt mcp` takes it over stdio,
and the engine on your computer runs it. The server opens no socket, makes no request and starts no process
(DESIGN §18).

**Privacy.** Whatever a tool returns goes to the model opencode itself is using. For nothing to leave your
machines, run opencode with a local model.

## Setup

1. Install ODT.
2. In a terminal, yourself: `odt host add NAME URL --kind ollama`, for Ollama on this computer
   `odt host add local http://127.0.0.1:11434 --kind ollama`. For pictures, add the image server (`sd_server/`)
   with `--kind sd`. A machine that is not on this computer also needs `odt machine trust HOST/MACHINE`.
3. Start the engine and leave it running: `odt serve` or `odt engine`.
4. Add this to `opencode.json` in the folder you work in, or to `~/.config/opencode/opencode.json` for every
   folder:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "odt": {
        "type": "local",
        "command": ["odt", "mcp"]
      }
    }
  }
}
```

   - `odt` not on PATH, running from a checkout:
     `"command": ["uv", "run", "--project", "<path to the checkout>", "odt", "mcp"]`. `--project` keeps the
     working folder, which decides which files may be read.
   - A data directory or data folders elsewhere:
     `"environment": {"ODT_DATA_DIR": "<folder>", "ODT_PLAN_ROOTS": "<folder>"}`. Use the same
     `ODT_DATA_DIR` for the engine.
5. `opencode mcp list` shows `odt` connected. Its tools are named `odt_<tool>`. opencode reaches MCP tools
   through its code mode by default; `"codemode": false` beside `"command"` lists them directly, which may
   suit a small local model.

Then ask, for example: "Use odt to tag the sentiment of every row of `reviews.csv`. Sample five rows first."

## Tools

| Tool | Does |
|---|---|
| `capabilities` | the plan's JSON schema, an example, which plan suits which job, how to write a good one |
| `models` | hosts and machines, their model tags and state |
| `validate` | every problem of a plan with where it is and how to fix it, or what the plan would do |
| `submit` | creates or updates the plan's project and starts its run; safe to repeat. Copies in the plan's `references` and `data.images`. A plan that leaves out a column of the project is refused unless `archive_unlisted` is true |
| `projects`, `runs` | lists |
| `status` | counts, why a run waits, and whether an engine is running |
| `summary` | how often each value occurs per column, and failed, blocked, unsure and pending cells |
| `results` | one page of rows; input values only with `include_inputs` |
| `pause`, `resume`, `stop`, `retry_failed` | run control; `retry_failed` is refused when a person reviewed a failed cell |
| `arena` | compares models on one column: a run per model over the rows with a gold label, or over `rows` rows without scores |
| `arena_report` | each model's accuracy and interval, kappa, failures and seconds per cell, best first |
| `export` | CSV, XLSX or JSONL to a new file |

Adding hosts, trusting or draining a machine, setting a machine's hours, widening where a project's data
may go and deleting are not tools: a person does them. A plan's `run.schedule` only says when a run may
start; it never changes a machine's hours.

Gold labels in a submitted plan are recorded as an agent's, whatever the plan says, and never replace a
person's; agreement with them is reported apart and is not accuracy.

## Reference files and pictures

A plan can attach reference files (`references`, read by columns with `retrieval`), make pictures (`image`)
and send pictures to a vision model (`images`, `data.images`); see [PLANSPEC §3](PLANSPEC.md#3-compile-rules).
The server copies the files; the engine makes the vectors and the pictures.

- `submit` answers with `references` (each file, its passages and whether it was added now) and `image_files`
  (how many pictures of the data the project keeps).
- No tool removes a reference file, and `export` writes no pictures: a person uses `odt ref remove`, the
  gallery or `odt images zip`.
- `models` shows the tags each machine has. It does not list an image server's LoRAs or schedulers: the MCP
  server asks no machine anything.

## Cloud models are off

Ollama runs some tags in its cloud (names ending `-cloud` or `:cloud`) even through the Ollama on your own
computer. ODT refuses them: a plan that names one does not validate, and no run sends it a row. No tool or
plan key changes that. A person who wants them sets `ODT_ALLOW_CLOUD_MODELS=1` for the ODT processes, the
engine included; a plan with `machines: this_computer`, and `arena` on a project whose machines are all on
this computer, refuse them even then.

## Files

- Plans, data, reference files and the pictures data names are read only under the folder the server was
  started in, or a folder listed in `ODT_PLAN_ROOTS` (several separated by `:`), links followed, and never
  inside ODT's data directory.
- Started in your home folder or above it, only `ODT_PLAN_ROOTS` counts and paths must be absolute.
- `export` writes under the same folders, only a name ending in its format, and never over an existing file.

## Without an agent

`odt plan validate FILE` and `odt plan submit FILE` (with `--json` for scripts) do what `validate` and
`submit` do, with the plan file's folder as the starting point. `submit --archive-unlisted` is
`archive_unlisted`.
