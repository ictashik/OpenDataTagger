# Upgrading

Two different upgrades, and they are not each other's business:

1. **From v1** (the Django app in `AthensMT/`) into v2: `odt import-v1`.
2. **A v2 folder onto a newer v2 build**: back it up first; migrations run by
   themselves, and they only move forward.

## From v1

```bash
odt import-v1 path/to/your/AthensMT
```

The folder is the one v1 keeps its projects in: the one holding `projects.csv`
and `media/`. The command reads it, never writes to it.

**What comes over**, per project v1 lists: its data file, its output columns
(prompts, conditions, the graph positions v1 stored) and, for an image project,
the image settings (size, naming column, format). A project whose data file is
gone is skipped by name, and the command exits 1 so you notice. Importing twice
is safe: a project that is already there is reported as `existing`, never
duplicated.

**What does not come over:**

- **Results.** v1 did not record what produced its answers, so none are brought
  over; the `_tagged.csv` files stay where they are. Run the project in v2 if
  you want answers v2 stands behind (machine, model, tokens and time per cell).
- **Server settings.** v1's connections (host, port, model, from its
  Connections & Models page) stay in v1. In v2, hosts are rows of the database:
  add them with `odt host add` or on the Fleet page.
- **The choice of context columns.** v1 kept it only in the browser session;
  imported projects use all columns. Narrow it on the project or per column.
- **Runs.** v1's run history stays in v1.

On the synthetic fixture of the tests:

```
$ odt import-v1 tests/fixtures/v1/AthensMT
odt: 1 project(s) were not imported
imported: toy reviews (3 rows)
imported: moved project (2 rows)
skipped: lost project: data file not found: /no/such/folder/AthensMT/media/33333333-3333-4333-8333-333333333333/gone.csv
imported: toy pictures (1 rows)
  warning: output column 'picture' names no image model (v1 used the image server's default): choose one before running it
v1 kept the choice of context columns only in the browser session: imported projects use all columns. Change it on the project or per column.
Results were not imported, because v1 did not record what produced them. The _tagged.csv files stay where they are.
```

## Running v1 and v2 side by side

Nothing forces a cut-over, and the two share nothing:

| | v1 | v2 |
|---|---|---|
| What it is | Django, `AthensMT/` | the rebuild, `src/odt/` and `web/` |
| Its data | `db.sqlite3`, `projects.csv`, `media/` in its folder | `ODT_DATA_DIR` (default `~/.odt`) |
| Started with | as [AthensMT/README.md](../../AthensMT/README.md) describes, on port 8000 | `odt serve`, on port 8600 |

Both can talk to the same Ollama at the same time; neither reads the other's
files. Import the projects you want when you want; v1 keeps working until the
operator retires it.

## A v2 folder onto a newer build

A newer build applies whatever migrations its data folder is missing the first
time it opens it. Migrations only move forward — an older build cannot undo one
— so **copy the data folder before you upgrade**:

```bash
cp -a ~/.odt ~/.odt.backup     # or wherever ODT_DATA_DIR points
```

One migration is worth knowing about: `0005_images` rebuilds the `hosts` table
(SQLite cannot alter a column's check, and dropping `hosts` cascades to
`machines`, so both are copied aside and put back inside one transaction). It
keeps every host and machine, with its id, trust and drain flags — but the
backup is what you fall back on if anything looks wrong.
