"""What the agent is told: the loop of PLANSPEC §1, the advice of §8 and the
uses of §7 that this build can carry out."""

from __future__ import annotations

from typing import Any

INSTRUCTIONS = """\
OpenDataTagger (odt) fills columns of a dataset using language models on the user's own machines.
You write a plan (PlanSpec, JSON); odt runs it. Work in this order:
1. Call `capabilities` for the plan format, and `models` for the model tags you may name.
2. Look at a few rows of the data.
3. Write the plan and call `validate`. Fix every problem it reports. No model is called.
4. `submit` with run.sample set to 20 to 50.
5. Call `status` until the run is finished, then `summary` and `results`. Fix prompts and labels
   and submit again.
6. Remove run.sample and submit the full run.
7. `export` the results to a new file.
To choose a model on evidence: label a few rows (a column's quality.gold), then `arena` and
`arena_report`.
A plan can also look things up in reference files, make images, and send images to a vision model
(see `capabilities`). `models` lists which machines have an image, embedding or vision model.
If a result says the engine is not running, ask the person to start it; nothing runs until then.
Adding hosts, trusting machines and widening where data may go are for a person, with the odt
command. Whatever a tool returns reaches the model you are running on."""

GOOD_PLAN = (
    "Say what each option means, and give the model a way out (`unsure`, or an `other` option).",
    "One judgement per column. Later columns can read earlier ones.",
    "Keep `context` to what the judgement needs: cheaper, and less data travels.",
    "`explain: false` for extraction and bulk labels; keep it where a person will review.",
    "`think: off` first. Raise it only if the sample shows wrong answers.",
    "Always validate, then sample. Look at the value counts before the full run.",
    "Never put personal data into `examples`.",
    "`quality` costs extra calls. Use it on the judgement that matters, after a sample shows why.",
    "Files in `references` are read only by columns with `retrieval`.",
    "Leave an image column of the data out of `context`; send the picture with `images`.",
)

USES = (
    ("Sentiment, topic, intent, priority", "a `category` column"),
    ("Several tags per item", "`labels`"),
    ("Screen items against criteria, with a reason", "`category` plus a conditional reason"),
    ("Score against a rubric", "one `number` column per criterion, with `anchors`"),
    ("Pull fields out of free text", "`json` with `fields`"),
    ("Pull many items (entities, line items)", "`json` with `fields` and `list`"),
    ("Extract from a folder of documents", "the `folder` source"),
    ("Long documents", "`split`; combine afterwards with a second plan"),
    ("Summarise, translate, rewrite, normalise, redact", "`text`"),
    ("Label source files (audit, ownership, TODOs)", "`folder` with `labels` or `bool`"),
    ("Triage log lines, errors, CI failures", "the `lines` source"),
    ("Classify commits, issues, reviews", "gather them into `records` yourself"),
    ("Label turns of a conversation or events in sequence", "`window`"),
    ("Match records, find duplicates", "`bool` over pairs you prepare"),
    ("Judge or rank model answers", "`category` a / b / tie"),
    ("Check claims against a source", "`bool` with a narrow `context`"),
    ("Moderation and safety labels", "`labels`"),
    ("Follow-up questions only when relevant", "`condition`"),
    ("Two-level taxonomy", "level 1 column, then one conditional column per branch"),
    ("Find the categories first", "plan 1: `text` codes on a sample; group them; plan 2: category"),
    ("Map-reduce over groups", "plan 1 per row; you build `records` per group; plan 2"),
    ("Generate synthetic or augmented data", "the `count` source, or `text` with `temperature`"),
    ("Keep sensitive data on this computer", '`run.machines: "this_computer"`'),
    ("Tag new rows later", "submit the same plan with only the new rows"),
    ("Cheap model first, a strong one for doubtful rows", "`quality.cascade` with `unsure`"),
    ("Agreement between models, or of a model with itself", "`quality.consensus`"),
    ("A second model checks the first", "`quality.verify`; disagreements are flagged"),
    ("Measure accuracy and choose a model", "`quality.gold`, then the `arena` tool"),
    ("Tag against a policy or codebook document", "`references` and a column's `retrieval`"),
    ("Code with a list of thousands", "`references` with a CSV and `retrieval.options_from`"),
    ("Caption, read or classify pictures", "`data.images` and a column's `images`"),
    ("Make pictures from text", "a `text` column with `image`"),
    ("Keep only pictures that pass a test", "`image.check` with a vision model"),
    ("Run overnight", "`run.schedule` with `start_after`"),
)

EXAMPLE: dict[str, Any] = {
    "planspec": 1,
    "name": "ticket-triage",
    "data": {"file": "./tickets.csv"},
    "context": ["message"],
    "columns": [
        {
            "name": "topic",
            "type": "category",
            "prompt": "What is this about?",
            "options": [{"value": "billing", "means": "charges and refunds"}, "bug", "other"],
            "unsure": True,
        },
        {
            "name": "refund_due",
            "type": "bool",
            "prompt": "Is the customer owed money?",
            "condition": {"field": "topic", "op": "==", "value": "billing", "default": "no"},
        },
    ],
    "run": {"models": ["<a tag from the models tool>"], "sample": 20},
}
