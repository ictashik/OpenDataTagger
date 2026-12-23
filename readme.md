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

You need [uv](https://docs.astral.sh/uv/), Node 22.22.2 or newer, `make`, and [Ollama](https://ollama.com)
with a model pulled. Clone this repository, then in its folder:

```bash
make dist                        # build, web app included
uv tool install dist/odt-*.whl   # install the odt command
odt serve                        # start it
```

Open <http://127.0.0.1:8600> and sign in with the token `odt serve` printed the first time. Add your Ollama
(`http://127.0.0.1:11434`) under **Fleet** and probe it. Then, under **Projects**, drop in a file, add the
columns you want, try a sample and run it all.

Docker, settings and using a phone: [install guide](docs/v2/README.md).

> [!NOTE]
> v2 is new. So far it has been tested against stand-in model servers, not against a real set of machines.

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
</table>

Also: CSV, TSV, JSONL or XLSX in and CSV, XLSX or JSONL out; a command line (`odt`); an
[MCP server](docs/v2/MCP.md) so a coding agent can run jobs from a [job file](docs/v2/PLANSPEC.md); run status
on your phone; and a webhook when a run ends.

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
</p>

<p align="center">
  <sub>Gold set · Arena · Run status on a phone<br>
  The tickets are invented and a stand-in server answers them, so speeds and scores here measure nothing.</sub>
</p>

## Version 1

The Django app you may already be running is still here, in [`AthensMT/`](AthensMT/README.md). It has what v2
does not do yet, such as generating images and answering from reference files. To bring its projects into v2,
without their results: `odt import-v1 path/to/your/AthensMT`.

## Licence

[Apache-2.0](LICENSE). How it is built: [design](docs/v2/DESIGN.md).
