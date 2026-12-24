<p align="center">
  <img src="docs/images/logo.svg" width="88" height="88" alt="">
</p>

<h1 align="center">OpenDataTagger</h1>

<p align="center"><b>Fill CSV columns with AI, on your own machines.</b></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-Apache--2.0-2ea87a" alt="Licence: Apache-2.0"></a>
  <a href="../../actions/workflows/ci.yml"><img src="../../actions/workflows/ci.yml/badge.svg?branch=main" alt="Tests"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab" alt="Python 3.12 or newer">
  <img src="https://img.shields.io/badge/runs-on%20your%20machines-2ea87a" alt="Runs on your machines">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/run-dark.png">
    <img src="docs/images/run-light.png" width="100%" alt="A run part-way through. A grid of support tickets fills with category, urgency and summary; each answer names the machine that gave it, two are marked for review, and lanes below show three machines working.">
  </picture>
</p>

Give it a table and say what each new column should hold. It asks the language models on your computers, one
cell at a time, shares the work between them, and shows you every answer as it lands.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com) with a model pulled (the demo below
needs no Ollama). macOS and Linux.

```bash
uv tool install https://github.com/ictashik/OpenDataTagger/releases/download/v2.0.0/odt-2.0.0-py3-none-any.whl
odt serve   # start it, and leave it running
```

To build it yourself instead, you also need Node 22.22.2 or newer and `make`: clone this repository, then run
`make dist` and `uv tool install dist/odt-*.whl`.

If your shell says `odt: command not found`, run `uv tool update-shell` and open a new terminal.

Open <http://127.0.0.1:8600> and sign in with the token `odt serve` printed the first time. Add your Ollama
(`http://127.0.0.1:11434`) under **Fleet** and probe it. Then, under **Projects**, drop in a file, add the
columns you want, try a sample and run it all.

### No Ollama to hand? Run the demo

Twelve invented letters to a town council, answered by a stand-in model server. Clone this repository for the
demo's files. With `odt serve` still running, open a second terminal in the clone:

```bash
uvx --from https://github.com/ictashik/OpenDataTagger/releases/download/v2.0.0/odt-2.0.0-py3-none-any.whl python demo/fake_model.py   # the stand-in; leave it running
```

When it says it is up, in a third terminal, again in that folder:

```bash
odt host add demo http://127.0.0.1:48802 --kind ollama
odt plan submit demo/planspec.json     # makes the project, starts the run, prints the run's id
odt status                             # repeat until it says finished
odt export RUN_ID --out results.csv    # RUN_ID: that id, or its first 8 characters
```

The run is in the browser too, under **Projects** → **council-letters**. When you are done, stop the stand-in
with Ctrl-C, use **Delete project…** on the project's **Data** page, and remove the `demo` host under **Fleet**.
More about [the demo](demo/README.md).

Docker (with its own demo steps), settings and using a phone: [install guide](docs/v2/README.md).

> [!NOTE]
> How far to trust it: one trial of an earlier build (text columns, 12 synthetic rows) ran on real Ollama
> servers without failures. Image generation, reference lookups and the router have only run against the fake
> servers of the tests.

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Typed columns</b><br>
      Text, yes/no, category, number or JSON. A column can build on earlier answers, or be skipped by a
      condition.
    </td>
    <td width="50%" valign="top">
      <b>All your machines at once</b><br>
      Several Ollama hosts share the work. Pause and resume when you like; a restart loses no finished
      work.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Your rows stay where you say</b><br>
      Only machines you trust receive data, and another computer starts untrusted. Ollama's cloud models are
      refused unless you allow them.
    </td>
    <td valign="top">
      <b>Answers you can trace</b><br>
      Each records its machine, model, tokens and time. A failure is never stored as a value. Accept, edit,
      reject or ask again.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Second opinions</b><br>
      Pass unsure answers to a bigger model, let several vote, or have one check another. Disagreements are
      flagged for you.
    </td>
    <td valign="top">
      <b>Measure before you trust</b><br>
      Label some rows yourself, then compare models in the Arena: accuracy with its 95% interval, and where
      each one goes wrong.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Pictures, under your hand</b><br>
      A column can make images on your own image server: style and aspect presets, retries, and a gallery to
      approve, reject or zip.
    </td>
    <td valign="top">
      <b>Answers from your documents</b><br>
      Attach reference files to a project; a column can look things up in them as it works, and record which
      files it used.
    </td>
  </tr>
</table>

Also: CSV, TSV, JSONL or XLSX in and CSV, XLSX or JSONL out; a graph view of the columns and their wires; a
Models page that pulls and removes models on your hosts; a night shift that works only inside machine hours;
a command line (`odt`); an [MCP server](docs/v2/MCP.md) so a coding agent can run jobs from a [job
file](docs/v2/PLANSPEC.md); run status on your phone; and a webhook when a run ends.

## Screenshots

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/gold-dark.png">
    <img src="docs/images/gold-light.png" width="320" alt="Gold set: one ticket with five category buttons, labelled without seeing any model's answer. 36 of 60 rows are done.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/arena-dark.png">
    <img src="docs/images/arena-light.png" width="320" alt="Arena: three models scored on 36 labelled rows, with accuracy, interval, speed and a confusion table for each.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/phone-dark.png">
    <img src="docs/images/phone-light.png" width="136" alt="On a phone: the run is 63% done, with time left, machines working, rows to review, and Pause and Stop buttons.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/gallery-dark.png">
    <img src="docs/images/gallery-light.png" width="320" alt="Gallery: made-up pictures from the fake image server, each card with Approve, Reject, Retry and Same seed buttons.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/graph-dark.png">
    <img src="docs/images/graph-light.png" width="320" alt="Graph view: the project's columns as nodes, and the wires that say which column each one builds on.">
  </picture>
</p>

<p align="center">
  <sub>Gold set · Arena · Run status on a phone · Gallery · Graph view<br>
  The tickets are invented and a stand-in server answers them, so speeds and scores here measure nothing.</sub>
</p>

## Version 1

The Django app you may already be running is still here, in [`AthensMT/`](AthensMT/README.md), until the
operator retires it. Its projects — the data and the columns, not the results — come into v2 with one
command: `odt import-v1 path/to/your/AthensMT`. [Upgrade notes](docs/v2/UPGRADE.md).

## Licence

[Apache-2.0](LICENSE). How it is built: [design](docs/v2/DESIGN.md). Want to help?
[CONTRIBUTING.md](CONTRIBUTING.md).
