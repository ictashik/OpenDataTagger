# Benchmarking your machines

For the operator. It measures how fast each of your machines fills cells with one model, then checks that a
real run survives your network. Both use made-up data only.

**Agents do not run this against real machines** ([RULES §5](RULES.md)).

## Before you start

You need the model already on each machine, and `uv`.

```bash
uv sync                                                  # in a checkout of v2
uv run odt host add NAME URL --kind ollama --slots 1     # one Ollama server
uv run odt host add NAME URL --kind router               # or a router (DESIGN §9)
uv run odt machine trust HOST/MACHINE                    # only an Ollama on this computer starts trusted
uv run odt host list
```

`--slots` is how many requests ODT sends a server at once. Set it to that server's `OLLAMA_NUM_PARALLEL`. A
router reports its own number.

Stop `odt serve` or `odt engine` first, and anything else that is using the machines.

## Measure

```bash
uv run odt bench --model TAG --cells 50              # a table
uv run odt bench --model TAG --cells 50 --json > bench.json
```

One model per call; run it again for each model you care about.

Machines are measured one after another, each with as many requests at once as it has slots. The cells are
built in: yes/no, a category, a number and a sentence, about short made-up delivery notes. No project is read
or written. A machine that is not trusted, down, drained or without the model is listed as not measured, and
gets nothing.

| Column | Meaning |
|---|---|
| OK | valid answers / cells asked |
| INVALID | share of replies that were not an answer of the column's type |
| FAILED | calls with no reply to judge: errors and timeouts |
| CELLS/MIN | valid answers per minute, time spent waiting for a busy router included |
| MEDIAN MS | the middle reply time |
| TOKENS IN, TOKENS OUT | mean per reply |
| WARM-UP S | the first, uncounted cell: mostly loading the model |

A machine is given up on after 5 failed calls in a row, or at once if it cannot be reached or refuses the
request; the reason is printed below the table. The command exits with 0 only if every machine it measured
answered and none was given up on.

A warning that replies carried reasoning means the model thought although ODT asked it not to. Expect slow,
and sometimes empty, answers from that machine.

## Smoke test

A small run on the real machines, with two interruptions. Make the files somewhere outside the repository:

```bash
{ echo note; for i in $(seq 1 200); do echo "synthetic note $i: the parcel arrived $((i % 9)) days late"; done; } > smoke.csv
printf 'OutputColumn,PromptTemplate\ntopic,What is the note about? One word.\nsummary,Summarise the note in one short sentence.\n' > columns.csv
uv run odt project create smoke --data smoke.csv --config columns.csv
uv run odt run smoke --model TAG --wait
```

While it runs, from another terminal (`uv run odt status RUN` shows progress):

1. Stop the model server on one machine for half a minute, then start it again. The run should carry on with
   the others, and the machine should get work again within about ten seconds of coming back.
2. Press Ctrl-C in the first terminal, then `uv run odt engine`. The run should continue where it was. The
   engine keeps working until you stop it with Ctrl-C, so do that once the run has finished.

When it has finished:

```bash
uv run odt status RUN
uv run odt export RUN --format csv --out smoke-out.csv --provenance
```

Expect 400 cells done, no failed cell, no empty value, and in `smoke-out.csv` the machine and model of every
value.

## What to send back

- `bench.json` for each model, and the table if you like. The JSON holds no address and no error text.
- For each machine: what it is (GPU or chip, memory), its Ollama version, `OLLAMA_NUM_PARALLEL`, and the
  model's quantisation.
- From the smoke test: the `odt status` output, how long it took, and whether both interruptions behaved as
  described.
- Anything printed starting `odt:`.

**This repository is public.** Before you post anything here, remove addresses, host names and user names. The
names you typed in `odt host add`, and a router's backend names, are in the JSON and in `odt status`: change
them if they identify a machine. Never send `~/.odt` (it holds your token and data).
