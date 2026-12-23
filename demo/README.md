# The demo

Twelve invented letters to a town council, a job file that says what to fill in,
and a stand-in model server. It runs end to end on one computer, with no
Ollama, no network and no real data: the letters were written for this demo and
the stand-in looks each answer up in a table. With a real Ollama the same
commands give real answers (at the bottom).

## What is here

| File | What it is |
|---|---|
| `data/letters.csv` | 12 letters, written for this demo: residents, a shopkeeper, a cafe owner and others write to a town council about potholes, bins, noise, a licence… |
| `planspec.json` | the job: four columns to fill — `topic` (a category, with an *unsure* option), `priority` (a number), `keywords` (several labels per row) and `reply_this_week` (yes/no, but only asked where the topic is `planning`). The run asks one model, `tiny:1b`, and may only use machines on this computer. |
| `fake_model.py` | the stand-in model server: the fake server of the tests (`odt.testing.fake_server`) with a table of answers written for the letters above. It is not a model; it answers each letter from the table and any other prompt with the first valid answer. |

## Requirements

A clone of this repository, with `make setup` done once (it needs [uv](https://docs.astral.sh/uv/)
and Node 22). Everything below runs from the repository root.

## Run it

```bash
# 1. The stand-in model server, in the background:
uv run --locked python demo/fake_model.py --port 48802 &

# 2. A fresh data folder for this demo. Every demo gets a new one, and
#    deleting the folder deletes the demo:
export ODT_DATA_DIR=$(mktemp -d)

# 3. Tell ODT about the stand-in. An ollama host on this computer is
#    trusted at once:
uv run --locked odt host add demo http://127.0.0.1:48802 --kind ollama

# 4. Look at what the plan would do. No model is called:
uv run --locked odt plan validate demo/planspec.json

# 5. Submit it. This makes the project, loads the letters and starts the run:
uv run --locked odt plan submit demo/planspec.json

# 6. Do the work. The engine prints one line when the run is finished;
#    then press Ctrl-C:
#        … INFO run <id> is finished
uv run --locked odt engine

# 7. The results as a CSV. The run id is the one step 5 printed; its first
#    letters are enough. (--provenance adds the machine and model of each
#    value; leave it out for just the answers.)
uv run --locked odt export 5331ac9c --out results.csv --provenance

# 8. Clean up: stop the stand-in and delete the data folder.
kill %1
rm -rf "$ODT_DATA_DIR"
```

The run id in step 7 differs every time; copy yours from step 5.

## What you should see

- **Step 4** prints the columns the plan compiles to and the exact message the
  first letter would be asked with, ending `Machines:` and `demo/demo: will be
  used`.
- **Step 5** prints the project and the run: `Run 1 (…): running, 48 cells.`
  That is 12 letters × 4 columns. `reply_this_week` is only asked where the
  topic is `planning`, so 11 of those cells are skipped by the condition and
  never ask anything: the run answers 37 and skips 11.
- **Step 6** finishes in a few seconds on one machine. `odt status` agrees:
  `finished 48/48` (37 answered, 11 skipped by the condition — the done count
  in the table counts both).
- **Step 7** writes `results.csv`: the letters beside their topic, priority,
  keywords and reply, and with `--provenance` the machine and model of each
  value.

To watch the run fill in the browser instead of the terminal, start
`uv run --locked odt serve` (with the same `ODT_DATA_DIR`) in place of step 6
and open the address it prints; the run screen shows every cell as it lands.

## With a real model

The stand-in answers from a table, so speeds and answers here measure nothing.
With [Ollama](https://ollama.com) running and a model pulled, add it as a host
and name its model in `planspec.json` (`run.models`) instead:

```bash
uv run --locked odt host add mine http://127.0.0.1:11434 --kind ollama
```

Everything else is the same: the plan says `this_computer` for the machines, so
a host on another computer stays out of the run until you allow it (PLANSPEC
§5 in [docs/v2/PLANSPEC.md](../docs/v2/PLANSPEC.md)).
