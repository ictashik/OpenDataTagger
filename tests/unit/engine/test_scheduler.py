"""DESIGN §10 scheduling rules, one test per rule, plus the I4 property test.

Synthetic data only. Every test here fails if ``plan`` in
``src/odt/engine/scheduler.py`` changes behaviour.
"""

import random
from collections import Counter

from odt.contracts import ReadyCell, Target
from odt.engine.scheduler import plan


def make_cell(
    cell_id: int,
    *,
    priority: int = 0,
    row_idx: int = 0,
    position: int = 0,
    models: tuple[str, ...] = ("m1",),
    machine_ids: tuple[str, ...] = ("g1",),
    est_tokens: int = 100,
    avoid: tuple[str, ...] = (),
) -> ReadyCell:
    return ReadyCell(
        cell_id=cell_id,
        run_id="run-1",
        priority=priority,
        row_idx=row_idx,
        position=position,
        models=models,
        machine_ids=machine_ids,
        est_tokens=est_tokens,
        avoid=avoid,
    )


def make_target(
    host_id: str,
    *,
    machine_ids: tuple[str, ...] = ("g1",),
    free_slots: int = 1,
    in_flight: int = 0,
    models: tuple[str, ...] = ("m1",),
    context_length: int | None = None,
    busy_model: str | None = None,
) -> Target:
    return Target(
        host_id=host_id,
        machine_ids=machine_ids,
        free_slots=free_slots,
        in_flight=in_flight,
        models=models,
        context_length=context_length,
        busy_model=busy_model,
    )


# --- rule 1: cells in order of (-priority, row_idx, position) ---------------


def test_rule1_cells_are_considered_in_priority_row_position_order():
    # One target with two free slots: exactly the two cells with the lowest
    # sort keys (-priority, row_idx, position) may run, in that order.
    cells = [
        make_cell(1, priority=0, row_idx=0, position=0),  # key (0, 0, 0)
        make_cell(2, priority=5, row_idx=0, position=0),  # key (-5, 0, 0)
        make_cell(3, priority=0, row_idx=0, position=1),  # key (0, 0, 1)
        make_cell(4, priority=0, row_idx=1, position=0),  # key (0, 1, 0)
        make_cell(5, priority=5, row_idx=0, position=1),  # key (-5, 0, 1)
        make_cell(6, priority=1, row_idx=0, position=0),  # key (-1, 0, 0)
    ]
    target = make_target("h1", free_slots=2)
    assert [a.cell_id for a in plan(cells, [target])] == [2, 5]


def test_rule1_ordering_falls_back_to_input_order_on_identical_keys():
    cells = [make_cell(10), make_cell(11), make_cell(12)]  # identical keys
    target = make_target("h1", free_slots=3)
    assert [a.cell_id for a in plan(cells, [target])] == [10, 11, 12]


# --- rule 2: eligibility --------------------------------------------------


def test_rule2_free_slot_required():
    cells = [make_cell(1), make_cell(2)]
    assert plan(cells, [make_target("h1", free_slots=0)]) == []
    # Exactly one free slot: only the first cell in rule-1 order runs.
    assigned = plan(cells, [make_target("h1", free_slots=1)])
    assert [a.cell_id for a in assigned] == [1]


def test_rule2_target_must_serve_one_of_the_cells_models():
    cells = [make_cell(1, models=("m1",))]
    assert plan(cells, [make_target("h1", models=("m2",))]) == []
    # Overlap is enough: one shared model makes the target eligible.
    cells = [make_cell(1, models=("m1", "m2"))]
    assert len(plan(cells, [make_target("h1", models=("m2", "m3"))])) == 1


def test_rule2_target_must_overlap_the_cells_allowed_machines():
    cells = [make_cell(1, machine_ids=("g1", "g2"))]
    assert plan(cells, [make_target("h1", machine_ids=("g9",))]) == []
    assigned = plan(cells, [make_target("h1", machine_ids=("g2", "g9"))])
    assert [a.allow_machine_ids for a in assigned] == [("g2",)]


def test_rule2_context_length_must_cover_est_tokens_when_known():
    cells = [make_cell(1, est_tokens=200)]
    assert plan(cells, [make_target("h1", context_length=199)]) == []
    # Exactly enough context is enough (the rule is >=).
    assert len(plan(cells, [make_target("h1", context_length=200)])) == 1
    # An unknown context length never blocks.
    assert len(plan(cells, [make_target("h1", context_length=None)])) == 1


# --- rule 3: an ollama target never runs two different models at once --------


def test_rule3_busy_ollama_target_only_takes_its_own_model():
    target = make_target("h1", free_slots=2, models=("mA", "mB"), busy_model="mA")
    cells = [make_cell(1, models=("mA",)), make_cell(2, models=("mB",))]
    assigned = plan(cells, [target])
    assert [a.cell_id for a in assigned] == [1]
    assert assigned[0].model == "mA"


def test_rule3_idle_ollama_target_runs_one_model_for_the_whole_tick():
    # No busy_model given: the first cell fixes the model for the whole tick,
    # so a cell with a different model stays pending.
    target = make_target("h1", free_slots=2, models=("mA", "mB"))
    cells = [make_cell(1, models=("mA",)), make_cell(2, models=("mB",))]
    assigned = plan(cells, [target])
    assert [a.cell_id for a in assigned] == [1]
    assert assigned[0].model == "mA"


def test_rule3_a_router_target_may_run_several_models_at_once():
    target = make_target(
        "h1", machine_ids=("g1", "g2"), free_slots=2, models=("mA", "mB")
    )
    cells = [make_cell(1, models=("mA",)), make_cell(2, models=("mB",))]
    assigned = plan(cells, [target])
    assert [a.cell_id for a in assigned] == [1, 2]
    assert [a.model for a in assigned] == ["mA", "mB"]


# --- rule 4: most free slots, then least in flight, then lowest host id ------


def test_rule4_most_free_slots_wins():
    cells = [make_cell(1)]
    targets = [
        make_target("h1", free_slots=1),
        make_target("h2", free_slots=3),
    ]
    assert [a.host_id for a in plan(cells, targets)] == ["h2"]


def test_rule4_least_in_flight_breaks_a_free_slots_tie():
    cells = [make_cell(1)]
    targets = [
        make_target("h1", free_slots=2, in_flight=5),
        make_target("h2", free_slots=2, in_flight=0),
    ]
    assert [a.host_id for a in plan(cells, targets)] == ["h2"]


def test_rule4_lowest_host_id_breaks_every_other_tie():
    cells = [make_cell(1)]
    targets = [
        make_target("hb", free_slots=1),
        make_target("ha", free_slots=1),
    ]
    assert [a.host_id for a in plan(cells, targets)] == ["ha"]


def test_rule4_preferences_use_capacity_consumed_so_far_in_this_tick():
    # h1 starts with more free slots but h2 has none in flight; after one
    # assignment h1 has 1 free slot left and h2 still has 2, so the second
    # cell goes to h2.
    cells = [make_cell(1), make_cell(2)]
    targets = [
        make_target("h1", free_slots=2, in_flight=9),
        make_target("h2", free_slots=2, in_flight=9),
    ]
    assigned = plan(cells, targets)
    # Tie on free slots, tie on in flight: lowest host id first, then capacity
    # moves to h2 for the second cell.
    assert [a.host_id for a in assigned] == ["h1", "h2"]


# --- rule 5: skip avoid machines when any other eligible target exists -------


def test_rule5_avoided_machine_is_skipped_when_another_target_is_eligible():
    cells = [make_cell(1, machine_ids=("g1", "g2"), avoid=("g1",))]
    targets = [
        make_target("h1", machine_ids=("g1",)),
        make_target("h2", machine_ids=("g2",), free_slots=1),
    ]
    assigned = plan(cells, targets)
    assert [a.host_id for a in assigned] == ["h2"]


def test_rule5_avoided_target_is_used_when_it_is_the_only_eligible_one():
    cells = [make_cell(1, machine_ids=("g1",), avoid=("g1",))]
    targets = [make_target("h1", machine_ids=("g1",))]
    assigned = plan(cells, targets)
    assert [a.host_id for a in assigned] == ["h1"]


def test_rule5_avoid_removes_machines_not_whole_targets_of_a_router():
    # The router target stays eligible through its untouched machine g2.
    cells = [make_cell(1, machine_ids=("g1", "g2"), avoid=("g1",))]
    targets = [
        make_target("h1", machine_ids=("g1",), free_slots=1),
        make_target("h2", machine_ids=("g1", "g2"), free_slots=1),
    ]
    assigned = plan(cells, targets)
    # h1 avoided entirely; h2 kept, restricted to the non-avoided machines.
    assert [a.host_id for a in assigned] == ["h2"]
    assert assigned[0].allow_machine_ids == ("g2",)


# --- the I4 property test ------------------------------------------------


def test_i4_no_assignment_leaves_allowed_machines_or_overloads_a_target():
    """I4: row data only goes to machines the project allows.

    Over many random inputs (fixed seeds, so this is reproducible): every
    assignment stays inside the cell's allowed machines, never exceeds a
    target's free slots, uses a model the target serves, and never mixes two
    models on a one-machine (ollama) target.
    """
    rng = random.Random(20261222)
    machine_pool = tuple(f"g{i}" for i in range(6))
    model_pool = tuple(f"model-{i}" for i in range(4))

    for _trial in range(300):
        cells = _random_cells(rng, machine_pool, model_pool)
        targets = _random_targets(rng, machine_pool, model_pool)
        assignments = plan(cells, targets)

        cell_by_id = {c.cell_id: c for c in cells}
        target_by_host = {t.host_id: t for t in targets}
        per_host: Counter[str] = Counter()
        models_on_single_machine: dict[str, set[str]] = {}

        for assignment in assignments:
            cell = cell_by_id[assignment.cell_id]
            target = target_by_host[assignment.host_id]
            per_host[assignment.host_id] += 1

            # I4: only machines the project allows, and only the target's own.
            assert assignment.allow_machine_ids
            assert set(assignment.allow_machine_ids) <= set(cell.machine_ids)
            assert set(assignment.allow_machine_ids) <= set(target.machine_ids)

            # The model must be one the cell wants and the target serves.
            assert assignment.model in cell.models
            assert assignment.model in target.models

            # Capacity is never exceeded.
            assert per_host[assignment.host_id] <= target.free_slots

            # Rule 3: a one-machine target runs one model for the whole tick.
            if len(target.machine_ids) == 1:
                models_on_single_machine.setdefault(assignment.host_id, set()).add(
                    assignment.model
                )
                if target.busy_model is not None:
                    assert assignment.model == target.busy_model

        for host_id, models in models_on_single_machine.items():
            assert len(models) == 1, f"model mixing on {host_id}"

        # Determinism: the same input produces the same output.
        assert plan(cells, targets) == assignments


def _random_cells(
    rng: random.Random, machine_pool: tuple[str, ...], model_pool: tuple[str, ...]
) -> list[ReadyCell]:
    cells = []
    for cell_id in range(rng.randint(0, 8)):
        models = tuple(rng.sample(model_pool, rng.randint(0, len(model_pool))))
        machines = tuple(rng.sample(machine_pool, rng.randint(0, len(machine_pool))))
        avoid = tuple(rng.sample(machine_pool, rng.randint(0, len(machine_pool))))
        cells.append(
            make_cell(
                cell_id,
                priority=rng.randint(0, 3),
                row_idx=rng.randint(0, 4),
                position=rng.randint(0, 3),
                models=models,
                machine_ids=machines,
                est_tokens=rng.randint(0, 400),
                avoid=avoid,
            )
        )
    return cells


def _random_targets(
    rng: random.Random, machine_pool: tuple[str, ...], model_pool: tuple[str, ...]
) -> list[Target]:
    targets: list[Target] = []
    host_ids = rng.sample(range(5), rng.randint(0, 4))
    for host_id in host_ids:
        single = rng.random() < 0.5
        if single:
            machines = (rng.choice(machine_pool),)
        else:
            machines = tuple(rng.sample(machine_pool, rng.randint(2, len(machine_pool))))
        models = tuple(rng.sample(model_pool, rng.randint(0, len(model_pool))))
        busy_model = rng.choice(models + (None,)) if single else None
        targets.append(
            make_target(
                f"h{host_id}",
                machine_ids=machines,
                free_slots=rng.randint(0, 3),
                in_flight=rng.randint(0, 2),
                models=models,
                context_length=rng.choice([None, rng.randint(0, 400)]),
                busy_model=busy_model,
            )
        )
    return targets
