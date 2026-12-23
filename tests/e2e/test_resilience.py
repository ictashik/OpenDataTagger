"""The exit test of milestone 1 (T18): a large run that survives kills.

3,400 rows by 3 columns on two fake ``ollama`` machines and a fake router.
While it runs, one machine is killed and started again, and the engine is
killed with ``SIGKILL`` and started again. Every process is a real one, and
everything goes through the ``odt`` command.

It passes when every cell is done, every stored value is the answer that the
machine named on the cell gave to that cell's own prompt, nothing finished was
asked again or changed, and it all took under three minutes.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import time

from conftest import TASKS
from e2e_machine import MODEL, explanation_for
from e2e_world import Asked, Machine, World

from odt.db import repo_attempts, repo_cells, repo_runs
from odt.engine import open_database

ROWS = 3400
TOTAL = ROWS * len(TASKS)
#: Long enough per call that a kill always lands on requests in flight.
DELAY_S = 0.04
LIMIT_S = 180.0

Cells = dict[tuple[int, str], repo_cells.CellView]


def make_project(world: World, name: str, rows: int) -> None:
    data, config = world.root / "notes.csv", world.root / "config.csv"
    with data.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["note"])
        writer.writerows([f"synthetic note {i:05d}"] for i in range(rows))
    with config.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["OutputColumn", "PromptTemplate"])
        writer.writerows(TASKS.items())
    world.odt("project", "create", name, "--data", data, "--config", config)


def cells_of(conn: sqlite3.Connection, run_id: str) -> Cells:
    names = {
        column_id: spec.name
        for column_id, _, spec in repo_runs.get_run(conn, run_id).snapshot.columns
    }
    found = repo_cells.cells_by_row_range(conn, run_id, 0, 10**9)
    return {(cell.row_idx, names[cell.column_id]): cell for cell in found}


def assert_nothing_invented(cells: Cells, asked: list[Asked]) -> None:
    """Every done cell holds the answer its machine gave to its own prompt, and
    that request is the last one ever made for the cell."""
    requests: dict[tuple[int, str], list[Asked]] = {}
    for one in asked:
        requests.setdefault((one.row, one.column), []).append(one)
    for (row, column), cell in cells.items():
        assert cell.status == "done", (row, column, cell.status, cell.error)
        history = requests[row, column]
        source = history[-1]
        assert source.status == 200, (row, column, source.status)
        assert cell.value is not None and source.answers.get(cell.value) == cell.machine, (
            f"row {row}, {column}: {cell.value!r} of {cell.machine} is not what was answered"
        )
        assert cell.explanation == explanation_for(cell.value)
        for earlier in list(TASKS)[: list(TASKS).index(column)]:
            assert f"\n  {earlier}: {cells[row, earlier].value}\n" in source.prompt, (
                f"row {row}, {column} was asked with a value of {earlier} that was not kept"
            )


def test_i1_i3_i6_a_large_run_survives_a_dead_machine_and_a_killed_engine(
    world: World,
) -> None:
    started = time.monotonic()
    one = world.add_machine("one", delay_s=DELAY_S)
    two = world.add_machine("two", delay_s=DELAY_S)
    router = world.add_machine("router", delay_s=DELAY_S, backends={"alpha": 3, "beta": 2})
    for machine in (one, two):
        world.odt("host", "add", machine.name, machine.url, "--kind", "ollama", "--slots", 4)
    world.odt("host", "add", "router", router.url, "--kind", "router")
    for backend in router.machines:
        world.odt("machine", "trust", f"router/{backend}")
    make_project(world, "notes", ROWS)
    run_id = world.odt_json("run", "notes", "--model", MODEL)["id"]
    world.start_engine()
    conn = open_database(world.data_dir)

    def done() -> int:
        return repo_cells.status_counts(conn, run_id).get("done", 0)

    def reaches(share: float) -> None:
        world.wait_for(lambda: done() >= TOTAL * share, f"{share:.0%} of the cells")

    # A machine dies in the middle of its work, and comes back at its address.
    reaches(0.10)
    two.kill()
    reaches(0.20)
    size_when_back = two.log.stat().st_size
    two.start()
    _wait_for_work(world, two, size_when_back)

    # The engine dies, taking no leave of anything.
    reaches(0.65)
    world.kill_engine()
    killed_at = time.time()
    before = {key: cell for key, cell in cells_of(conn, run_id).items() if cell.status == "done"}
    assert 0 < len(before) < TOTAL, "the engine was not killed during the run"
    assert repo_cells.status_counts(conn, run_id).get("leased", 0) > 0, "nothing was in flight"

    restarted_at = time.time()
    world.start_engine()

    def finished() -> bool:
        return repo_runs.get_run(conn, run_id).status.startswith("finished")

    world.wait_for(finished, "the run to end")
    assert world.stop_engine() == 0, world.engine_logs()[-3000:]

    # Every cell is done, and nothing is invented.
    assert repo_runs.get_run(conn, run_id).status == "finished"
    assert repo_cells.status_counts(conn, run_id) == {"done": TOTAL}
    cells = cells_of(conn, run_id)
    asked = world.asked()
    # Only the engine that was killed may have left a request half sent.
    assert all(when < restarted_at for when in world.cut_short), world.cut_short
    assert_nothing_invented(cells, asked)
    used = {cell.machine for cell in cells.values()}
    assert used == {"one", "two", "alpha", "beta"}

    # I6: what was finished when the engine died is as it was, and was not asked again.
    for key, cell in before.items():
        assert cells[key] == cell, f"{key} changed after the restart"
    again = [a for a in asked if a.received_at > killed_at and (a.row, a.column) in before]
    assert not again, f"{len(again)} finished cells were requested again"
    outcomes = repo_attempts.count_outcomes(conn, run_id)
    assert outcomes["ok"] == TOTAL, outcomes

    # The kill of the machine was seen for what it was, not held against cells.
    assert outcomes.get("unreachable", 0) > 0, outcomes
    assert max(cell.tries for cell in cells.values()) == 1, outcomes
    conn.close()

    out = world.root / "results.csv"
    world.odt("export", run_id, "--out", out)
    exported = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert len(exported) == ROWS
    assert all(
        line[column] == cells[i, column].value
        for i, line in enumerate(exported)
        for column in TASKS
    )

    took = time.monotonic() - started
    print(f"\n{TOTAL} cells in {took:.0f} s; attempts {outcomes}")
    assert took < LIMIT_S


def _wait_for_work(world: World, machine: Machine, offset: int) -> None:
    """Until the restarted machine is sent a cell again: the engine must find
    out by itself that it is back."""

    def sent() -> bool:
        with machine.log.open("rb") as log:
            log.seek(offset)
            return b"/v1/chat/completions" in log.read()

    world.wait_for(sent, f"{machine.name} to be given work again", timeout=30)
