"""Performance of the hot paths (brief T11): materialising 10,000 cells and
leasing one must stay fast. Run with ``uv run pytest -s tests/unit/db/test_perf.py``
to see the printed timings."""

from __future__ import annotations

import time
from pathlib import Path

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs

N_CELLS = 10_000


def test_materialise_10k_cells_and_lease_one_stay_fast(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    connection = open_db(db_path)
    try:
        project = projects.create(connection, "synthetic")
        dataset = datasets.create_dataset(
            connection, project.id, "synthetic.csv", ["notes"], N_CELLS, "0" * 64
        )
        datasets.insert_rows(connection, dataset.id, [{"notes": str(i)} for i in range(N_CELLS)])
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

        payload = [(idx, version.column_id, version.id) for idx in range(N_CELLS)]
        started = time.perf_counter()
        inserted = cells.materialise(connection, run.id, payload)
        materialise_seconds = time.perf_counter() - started
        assert inserted == N_CELLS

        rows = connection.execute(
            "SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run.id,)
        ).fetchall()
        cell_ids = [int(row[0]) for row in rows]

        started = time.perf_counter()
        leased = cells.lease(
            connection,
            run.id,
            cell_ids[0],
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )
        lease_seconds = time.perf_counter() - started
        assert leased is not None and leased.status == "leased"

        # A second lease of another cell, to show it is not a one-off.
        started = time.perf_counter()
        for cell_id in cell_ids[1:101]:
            assert (
                cells.lease(
                    connection,
                    run.id,
                    cell_id,
                    machine_id="machine-1",
                    machine_name="synthetic-1",
                    lease_seconds=60.0,
                )
                is not None
            )
        hundred_leases_seconds = time.perf_counter() - started

        print(
            f"TIMING materialise {N_CELLS} cells: {materialise_seconds:.3f} s "
            f"({N_CELLS / materialise_seconds:,.0f} cells/s)"
        )
        print(f"TIMING lease one cell: {lease_seconds * 1000:.1f} ms")
        print(f"TIMING 100 sequential leases: {hundred_leases_seconds:.3f} s")

        # Loose ceilings: these guard against a regression of orders of magnitude,
        # not against noise.
        assert materialise_seconds < 10.0, "materialising 10k cells took too long"
        assert lease_seconds < 1.0, "leasing one cell took too long"
    finally:
        connection.close()
