"""Two OS processes writing concurrently never share a ``seq``.

DESIGN §5: "``seq`` is taken from ``counters`` inside that transaction, because
the CLI and the server may both write." This test proves it across process
boundaries: two real operating-system processes — ``multiprocessing`` with the
explicit "spawn" start method, so no fork-specific behaviour and the same
semantics on Ubuntu CI and macOS — each open their own connection to the same
database file and complete their half of the cells. The new seqs travel back
through a ``multiprocessing.Queue``.
"""

from __future__ import annotations

import multiprocessing
import sqlite3
from pathlib import Path

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs

N_PER_WRITER = 150


def _setup(db_path: Path) -> tuple[str, list[int]]:
    connection = open_db(db_path)
    try:
        project = projects.create(connection, "synthetic")
        dataset = datasets.create_dataset(
            connection, project.id, "synthetic.csv", ["notes"], N_PER_WRITER * 2, "0" * 64
        )
        datasets.insert_rows(
            connection, dataset.id, [{"notes": str(i)} for i in range(N_PER_WRITER * 2)]
        )
        spec = ColumnSpec(name="a", prompt="Answer in one word.")
        version = columns.create_column(connection, project.id, "a", 0, spec)
        run = runs.create_run(
            connection,
            project.id,
            dataset.id,
            1,
            RunSnapshot(
                columns=((version.column_id, version.id, version.spec),),
                context_columns=None,
                models=("synthetic",),
                machine_ids=("machine-1",),
            ),
        )
        cells.materialise(
            connection,
            run.id,
            [(idx, version.column_id, version.id) for idx in range(N_PER_WRITER * 2)],
        )
        rows = connection.execute(
            "SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run.id,)
        ).fetchall()
        return run.id, [int(row[0]) for row in rows]
    finally:
        connection.close()


def _writer(db_path: str, run_id: str, cell_ids: list[int], out: multiprocessing.Queue) -> None:
    """One writer process: complete ``cell_ids`` and send every new ``seq`` back.

    Module-level and picklable by reference: the spawn child imports this module
    by name (the parent's ``sys.path`` is inherited, so the test module is
    importable there). §6: done comes from leased, so the writer leases each
    cell before it completes it.
    """
    connection: sqlite3.Connection = open_db(db_path)
    try:
        seqs: list[int] = []
        for cell_id in cell_ids:
            leased = cells.lease(
                connection,
                run_id,
                cell_id,
                machine_id="machine-1",
                machine_name="synthetic-1",
                lease_seconds=60.0,
            )
            if leased is None:  # pragma: no cover — every cell is pending once
                raise RuntimeError(f"cell {cell_id} could not be leased")
            seqs.append(leased.seq)
            done = cells.complete_cell(
                connection,
                cell_id,
                value="alpha",
                machine_id="machine-1",
                machine_name="synthetic-1",
                served_model="synthetic",
                prompt_tokens=10,
                completion_tokens=2,
                elapsed_ms=5,
            )
            if done is None:  # pragma: no cover — the cell is leased above
                raise RuntimeError(f"cell {cell_id} could not be completed")
            seqs.append(done.seq)
        out.put(seqs)
    except BaseException as exc:  # pragma: no cover — surfaced in the parent
        out.put(exc)
        raise
    finally:
        connection.close()


def test_two_processes_writing_concurrently_never_share_a_seq(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    run_id, cell_ids = _setup(db_path)
    half = len(cell_ids) // 2
    batches = [cell_ids[:half], cell_ids[half:]]

    ctx = multiprocessing.get_context("spawn")  # never fork: CI and macOS alike
    queue: multiprocessing.Queue = ctx.Queue()
    processes = [
        ctx.Process(target=_writer, args=(str(db_path), run_id, batch, queue))
        for batch in batches
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=120)
        assert not process.is_alive(), "writer process hung"

    assert [process.exitcode for process in processes] == [0, 0], "a writer process failed"

    collected: list[int] = []
    for _ in processes:
        item = queue.get(timeout=30)
        if isinstance(item, BaseException):  # pragma: no cover — surfaced from a worker
            raise item
        collected.extend(item)

    # Every cell write — each lease and each completion — carries its own seq:
    # two processes never share one, and together they tile the counter.
    assert len(collected) == N_PER_WRITER * 2 * 2  # lease + complete per cell
    assert len(set(collected)) == len(collected), "two writes shared one seq"
    assert min(collected) >= 1
    assert sorted(collected) == list(range(min(collected), min(collected) + len(collected)))
