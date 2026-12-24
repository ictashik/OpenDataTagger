# PlanSpec: the job file an agent writes

A PlanSpec is one JSON file that describes a tagging job: the data, the columns to fill and how to run it. An
agent such as opencode reasons about what the user wants, writes the file, and hands it to ODT. ODT checks it,
shows what it will do, and runs it. This is a contract, like DESIGN §5–§12.

Schema: [planspec/planspec.schema.json](planspec/planspec.schema.json). Examples:
[planspec/examples/](planspec/examples/). Everything a PlanSpec says is turned into the types of DESIGN §8;
the engine does not know PlanSpec exists.

## 1. The loop

1. Look at a few rows of the data.
2. Write the plan.
3. **Validate.** No model is called. Errors name the place (a JSON pointer) and how to fix it. A good result
   shows the compiled columns, the exact messages for the first row, the number of calls, and which machines
   would take the work.
4. Submit with `run.sample` (20 to 50 rows).
5. Read the summary and a page of results. Fix prompts and labels. Submit again.
6. Remove `sample` and submit the full run.
7. Export.

## 2. Shape

```json
{
  "planspec": 1,
  "name": "ticket-triage",
  "data": { "file": "./tickets.csv" },
  "context": ["message"],
  "columns": [
    { "name": "topic", "type": "category", "prompt": "What is this about?",
      "options": [ {"value": "billing", "means": "charges and refunds"}, "bug", "other" ],
      "unsure": true },
    { "name": "refund_due", "type": "bool", "prompt": "Is the customer owed money?",
      "condition": {"field": "topic", "op": "==", "value": "billing", "default": "no"} }
  ],
  "run": { "models": ["<model tag>"], "sample": 20 }
}
```

Column keys with the same name as a `ColumnSpec` field mean exactly the same thing.

### Data: exactly one source

| Source | Rows | Input columns |
|---|---|---|
| `records` | inline objects, at most 5,000 | their keys; values become strings, `null` becomes empty |
| `file` | `.csv`, `.tsv`, `.jsonl`, `.xlsx` | header or keys |
| `folder` | one per text file | `path`, `name`, `text` |
| `lines` | one per non-blank line | `line_no`, `line` |
| `count` | that many, from nothing | `n` |

Applied in this order: `keep` (drop other columns), `split`, `window`, `limit`.

- `folder`: without `glob` every file, and without `max_file_bytes` up to 1,000,000 bytes each.
- `split`: a value of `column` longer than `max_chars` becomes several rows, with added columns `source_row`,
  `part`, `parts`. `overlap` is less than half of `max_chars`.
- `window`: column `as` holds the values of `column` from the `before` earlier and `after` later rows of the
  same `group_by` value, ordered by `order_by` (as numbers if all are numbers), one per line, marked `[-1]`,
  `[+1]` and so on.
- `images`: data columns, as they are after those steps, whose values are image files: PNG or JPEG, each at
  most 10 MB and 40 million pixels, 2 GB together. A relative path starts at the plan's folder; an empty value
  is a row without a picture. `validate` checks every file the data names and `submit` copies each into the
  project, whatever `run.sample` is; the stored data holds the copy's name, which follows from its content,
  not the path. A column sends the pictures with its own `images` (§3); leave the data column out of
  `context`.

### Column types

| `type` | The model may answer | Stored |
|---|---|---|
| `category` | one of `options` | the option |
| `labels` | any number of `options` | compact JSON list, e.g. `["auth","sql"]` |
| `bool` | yes or no | `yes` / `no` |
| `number` | a number, checked against `minimum` / `maximum` | shortest decimal |
| `text` | free text | the text |
| `json` | `fields` (or a full `json_schema`); `list: true` for many items | compact JSON |

A `text` column with `image` makes a picture instead (§3); its value is the stored file.

## 3. Compile rules

`compile(plan)` is pure and deterministic. Added text goes after `prompt`, sections separated by one blank
line, in this order, each only when present:

```
<prompt>

Options:
- <value>: <means>            ("- <value>" without `means`)
- unsure: the record does not say enough to decide        (if `unsure`)

Choose every option that applies. Answer [] if none does.  (labels only)

Scale:
<key>: <text>                 (`anchors`, in file order)

Use at most <max_words> words.

Fields:
- <field>: <means>            (`fields` with `means`, one line each)

Use null for anything the record does not state.           (`fields` only)

Examples:
Record: <column>: <value>; <column>: <value>
Answer: <answer as compact JSON>
Why: <why>                    (if given)
```

- `unsure` adds the option `unsure`. It is an error if `unsure` is already an option.
- `labels` compiles to type `json` with `{"type":"array","items":{"type":"string","enum":[…]},"uniqueItems":true,
  "maxItems":<number of options>}`. Ollama enforces `maxItems` but not `uniqueItems`: without it a small model
  can repeat one label until the token limit. A repeated label is still an invalid answer.
- `fields` compiles to an object with every field required, nullable (`"type":[t,"null"]`; an `options` field
  gets `null` in its `enum`) and `additionalProperties: false`. `list: true` wraps it in an array.
- `{Column}` is substituted by DESIGN §7 in `prompt` only as usual. Added text containing `{name}` of a real
  column is a validation error, so nothing is substituted by accident.

### `quality`: a second opinion, and right answers

`columns[].quality` holds at most one of `cascade`, `consensus` and `verify`, and optionally `gold`. The
`run.models` give the first answer in all three; the other tags name further models (DESIGN §20).

```json
{ "name": "topic", "type": "category", "prompt": "What is this about?",
  "options": ["billing", "bug", "other"], "unsure": true,
  "quality": {
    "cascade": { "to": ["<a stronger tag>"], "values": ["unsure"], "not_sure": true },
    "gold": { "source": "agent", "labels": [ {"row": 1, "value": "billing"}, {"row": 2, "value": "bug"} ] }
  } }
```

| Mode | What happens | Keys |
|---|---|---|
| `cascade` | the `to` models answer again when the first answer is invalid, is one of `values`, or (with `not_sure`) the model says it is not sure | `to`; `values` (`category` and `bool` only); `not_sure` |
| `consensus` | one more call per voter; the most frequent answer wins, a tie takes the earliest; flagged when fewer than `min_agree` (default: all) agree | `voters` (tags, or `"same"` for the run's model again); `min_agree`. `category`, `bool`, `number`, `labels`, or a `json_schema` list of strings |
| `verify` | a second model says whether the answer is right; "no" flags the cell and keeps the answer | `by`; `think` (`off`, `low`, `medium` or `high`; default `low`, whatever the column's `think` is); `max_tokens` (default: automatic); `items` (`true`: each item of a list is checked with its own call; `labels`, or another array answer) |

The modes compile to the column's `extra.quality`. `gold` does not: it is applied to the project's gold set,
which no model is shown and which the Arena scores against.

- `source` is who decided the answers, `human` or `agent`. **Through MCP they are recorded as `agent`
  whatever the file says**; `odt plan submit` keeps the file's. An agent's label never replaces a person's.
- `labels` are written in the plan. `row` is the number `results` returns, **counting from 1**, in the data
  after `keep`, `split`, `window` and `limit`. A value is written as the column answers (`true` or `"yes"`, a
  number, a list for `labels`).
- `column` names a data column that already holds the answers, instead of `labels`. It is refused when the
  model that fills this column, or one it depends on, would be shown it: leave it out with `context`.
- Nothing is ever removed by submitting a plan.

Checks beyond the schema: output names are unique and collide with no input column or `<name>_exp`;
the plan's `context` names input columns; a column's `context` and `condition.field` name an input column or an
**earlier** output; options are unique ignoring case; an example's `answer` is valid for its column (a `bool`
answer may be written `true` or `false`); every `keep`, `split`, `window` and `data.images` column exists.

### `references` and `retrieval`: looking things up

```json
"references": { "embedding_model": "<an embedding tag>", "files": ["./codebook.pdf"] },
"columns": [
  { "name": "theme", "type": "category", "prompt": "Which theme of the codebook is this?",
    "options": ["delivery", "billing", "other"], "retrieval": { "top_k": 3 } }
]
```

- `retrieval` compiles to the column's `extra.retrieval` (DESIGN §23): before the model answers, the `top_k`
  passages (3 when omitted, at most 100) closest to the column's context are added to the message. `validate`
  makes no vectors, so its messages show a placeholder for them.
- `files`: `.csv` (a passage per row), `.pdf`, `.txt` or `.md`, at most 50 MB each and 20,000 passages in a
  project. `submit` copies them in; the engine makes their vectors with `embedding_model` on `ollama` machines
  the project allows, and the run waits until it has.
- `options_from`: a `category` column without `options`, whose answers are the values of that column in the
  CSV rows found. It is for code lists too long to write out.
- A plan may leave `references` out when its project has the files already. A project has one embedding model.
- Submitting never removes or replaces a file. A file with the name of one attached already and other content
  is refused (give it another name, and both are looked up, or a person runs `odt ref remove PROJECT FILE`).
  A file attached earlier that `references` leaves out is still looked up, and `submit` warns. `references`
  that no column reads are refused.

### `image`: a column that makes pictures

```json
{ "name": "card", "type": "text", "prompt": "A simple illustration of a {word}",
  "image": { "model": "<an image model>", "width": 512, "height": 512, "name_from": "word",
             "check": { "models": ["<a vision tag>"], "prompt": "Does it show a {word}?" } } }
```

- `image` compiles to `extra.image`, with the keys and defaults of DESIGN §22. The column's `type` is `text`
  and `explain` is off; `max_words`, `examples`, `think`, `temperature`, `max_tokens`, `quality`, `retrieval`
  and `images` do not apply.
- The rendered prompt is all an image server is sent. The image model and the check models are named on the
  column, so `run.models` may be left out when every column makes pictures.
- `check`: a vision model is asked `prompt` about each picture, and a rejected one is made again, up to
  `max_attempts` generations (3 when omitted, at most 20).
- `name_from`, a data column or another output, names the files of an export.
- The model is one a host of kind `sd` lists (the `models` tool; a person adds the host with
  `odt host add NAME URL --kind sd`). No key holds a Hugging Face token: the image server has its own.

### `images`: pictures sent with a call

```json
{ "name": "caption", "type": "text", "prompt": "Describe the picture.", "context": [], "images": ["card"] }
```

It compiles to `extra.images`: the pictures of those columns go with every call of this one. Each name is an
earlier image column or a column of `data.images`. The model must be able to see, which ODT cannot tell from
its tag. A row without a picture for a named column is not asked about: its cell fails, unless a `condition`
(such as `is_not_empty`) skips it.

### `run.schedule`: a run that starts later

```json
"run": { "models": ["<tag>"], "schedule": { "start_after": "2026-12-24T22:00:00+01:00" } }
```

The run is `waiting` from creation and takes no work until `start_after` (DESIGN §24); `status` says until
when. It is an ISO-8601 time **with an offset**, so it means one instant; one that has passed starts the run
at once. A different start time makes a different run: submitting the same plan with and without the schedule
does not reuse one run for the other. Machine hours are a person's ( `odt machine hours`, the Fleet page);
no plan key sets them, and a plan never widens where its rows may go (§5).

## 4. Submitting

A plan is applied, not just run, so submitting twice is safe (agents retry).

| Part | What happens |
|---|---|
| `name` | the project of that name, created if missing |
| columns | a changed spec becomes a new column version; a missing one is archived only when the submission says so (below), and `validate` and `submit` name it; nothing is deleted |
| data | same content → same dataset; otherwise a new dataset. Earlier runs keep theirs |
| `data.images` | the files are copied into the project before anything else changes; a refused plan leaves no copy |
| `references` | the files are attached; one attached already, with the same content, is left as it is |
| `quality.gold` | its labels are set on that dataset. A changed `quality` mode is a new column version; changed labels are not |
| `run` | if an identical run (specs, dataset, models, sample, the reference files if a column looks things up, and the start time) exists and is not stopped, it is returned with `existing: true`; `force_new_run` starts another. A `sample` of every row is the full run, and an unfinished run none of whose machines is still allowed is not reused |
| no `run` | the project is set up and nothing is called |

To tag new rows later, submit the same plan with only the new rows: same project, new dataset, new run.

### Archiving needs a yes

A project can hold columns a plan does not list: a person added one in the web app, or the plan was written to
add columns. `submit` archives such a column only when this submission says so.

| Surface | Says so with |
|---|---|
| `odt plan submit FILE` | `--archive-unlisted` |
| MCP `submit` | `archive_unlisted: true` (default `false`) |

Without it, a plan that would archive an active column is refused at `/columns`, naming each one, and nothing
changes. With it, the columns are archived and the result names them. `validate` names them either way, and
they are not one of its problems. It is not a plan key: it answers for the project as it is at this
submission, and a saved plan file must not carry leave to remove columns added later.

## 5. Safety

- **A plan can only narrow where data goes (I4).** `run.machines` is intersected with what the project already
  allows. `this_computer` means machines of `ollama` and `sd` hosts on a loopback address: a router passes
  work on to other machines, so its machines never count, and a model tag ending `-cloud` or `:cloud` is
  refused, the models of `quality` and of `image.check` included (refused in every plan unless a person
  allowed cloud models, DESIGN §15). A plan cannot add a host, trust a machine or widen an earlier
  restriction; a person does that with the CLI or the web app.
- A plan that narrows the machines so far that none is left for a kind of request it makes (chat, images, or
  the vectors of a lookup) is refused: its run would wait for good.
- Reference files and pictures are project data, like rows: their vectors are made, and they are sent, only
  on machines the project allows. `submit` narrows the machines in the same step as it attaches the files. A
  plan without `run` has no `machines`: the project keeps the ones it has.
- **Paths** are resolved, symlinks included, and must lie under the plan file's folder (CLI), the MCP server's
  working folder, or a folder listed in `ODT_PLAN_ROOTS`. `folder` skips hidden files, binary files, files over
  `max_file_bytes`, and `.env*`, `*.pem`, `*.key`, `id_*`. Skipped files are listed. `file` and `lines` refuse
  `.env*`, `*.pem`, `*.key` and SSH keys too, and no source reads inside `ODT_DATA_DIR`. `references.files`
  and the files `data.images` names follow the same rules. A path the data holds is followed only when a plan
  is validated or submitted, never while it runs, and a refusal names the row and column, not the path. Under
  an MCP server started in the home folder or above, a plan given inline needs absolute paths, the data's
  included.
- **What the agent reads leaves ODT.** If the agent's own model is a cloud model, anything a tool returns goes
  to that provider. So results give row numbers and outputs by default; input values only with
  `include_inputs: true`. Outputs can still quote the data.
- A plan cannot run commands, fetch URLs or write files. Export is a separate call to a named path.

## 6. What the agent gets back

- `summary(run)`: per column, counts per value (top 30; `labels` counted per label; none for image columns),
  min/mean/max for numbers, and counts of failed, blocked, skipped, unsure and pending cells.
- An export names the pictures of an image column; the files themselves come from the gallery or
  `odt images zip`.
- `validate` counts the calls at most, tries again and the requests for vectors not included: a checked image
  column takes up to `max_attempts` × (1 + `num_images`) per row.
- `results(run, filter, offset, limit, columns, include_inputs)`: `filter` is `all`, `failed`, `blocked`,
  `flagged` or `unsure`.

## 7. Uses

**v1** works on the M1 engine. **M3** adds `quality` and the Arena, **M4** reference files, images and
`run.schedule`; all are built. Keys are added to the schema with the feature; until then the compiler rejects
them, and `capabilities` says what this build supports.

| Someone wants to | How | When |
|---|---|---|
| Sentiment, topic, intent, priority | `category` | v1 |
| Several tags per item | `labels` | v1 |
| Screen items against criteria, with a reason | `category` + conditional reason | v1 |
| Score against a rubric, several criteria | one `number` column each, with `anchors` | v1 |
| Pull fields out of free text | `json` + `fields` | v1 |
| Pull many items (entities, line items) | `json` + `fields` + `list` | v1 |
| Extract from a folder of documents | `folder` source | v1 |
| Long documents | `split`; combine afterwards with a second plan | v1 |
| Summarise, translate, rewrite, normalise | `text` | v1 |
| Redact personal details | `text` | v1 |
| Label source files (audit, ownership, TODOs) | `folder` + `labels` / `bool` | v1 |
| Triage log lines, errors, CI failures | `lines` source | v1 |
| Classify commits, issues, reviews | the agent gathers them into `records` | v1 |
| Label turns of a conversation or events in sequence | `window` | v1 |
| Match records, find whether two rows are the same thing | `bool` over pairs the agent prepares | v1 |
| Judge or rank model answers | `category` a / b / tie | v1 |
| Check claims against a source | `bool` with a narrow `context` | v1 |
| Moderation and safety labels | `labels` | v1 |
| Follow-up questions only when relevant | `condition` | v1 |
| Two-level taxonomy | level 1 column, then one conditional column per branch | v1 |
| Find the categories first (open coding) | plan 1: `text` codes on a sample; the agent groups them; plan 2: `category` | v1 |
| Map-reduce over groups | plan 1 per row; the agent builds `records` per group; plan 2 | v1 |
| Generate synthetic or augmented data | `count` source or `text` with `temperature` | v1 |
| Harder judgements | `think` | v1 |
| Test prompts before spending time | `validate`, then `sample` | v1 |
| Tag new rows later | submit again with the new rows | v1 |
| Keep sensitive data on this computer | `run.machines: "this_computer"` | v1 |
| Self-agreement or agreement between models | `quality.consensus` | M3 |
| Second model checks the first | `quality.verify` | M3 |
| Cheap model first, strong one for hard rows | `quality.cascade` | M3 |
| Measure accuracy and choose a model | `quality.gold`, then the `arena` and `arena_report` tools | M3 |
| Huge code lists (thousands of options) | `references` with a CSV, `retrieval.options_from` | M4 |
| Tag against a policy or codebook document | `references`, `retrieval` | M4 |
| Caption, read or classify pictures | `data.images`, `images` | M4 |
| Make pictures, keep those that pass a test | `image`, `image.check` | M4 |
| Run overnight | `run.schedule` | M4 |

### Not planned

Conditions joined with and/or (use a helper `bool` column); computed columns such as a sum of scores (the
agent computes it from the export); comparing every row with every other (deduplication, clustering); web
lookup per row; audio and video.

## 8. Writing a good plan (shipped to the agent)

- Say what each option means, and give the model a way out (`unsure`, or an `other` option).
- One judgement per column. Later columns can read earlier ones.
- Keep `context` to what the judgement needs: cheaper, and less data travels.
- `explain: false` for extraction and bulk labels; keep it where a person will review.
- `think: off` first. Raise it only if the sample shows wrong answers.
- Always validate, then sample. Look at the value counts before the full run.
- `quality` costs extra calls. Use it on the judgement that matters, after a sample shows why.
- Files in `references` are read only by columns with `retrieval`.
- Leave an image column of the data out of `context`; send the picture with `images`.
- Never put personal data into `examples`.
