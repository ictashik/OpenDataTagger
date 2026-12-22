"""Pure scheduling: DESIGN §10 rules 1-5.

``plan(ready, targets)`` assigns ready cells to targets. No clock, no I/O, no
randomness: the same input always produces the same output.

Where the router reduction lives
--------------------------------
DESIGN §10 says that for a ``router`` target, ``free_slots`` is the sum of
``batch_slots`` over its allowed, healthy, undrained machines minus requests in
flight, and ``context_length`` is the largest among them. That reduction is
applied by the caller (the dispatcher, T15) when it builds each ``Target``,
not here: ``MachineInfo`` (§8, frozen) carries no machine id and no
drained/trusted state, so the scheduler cannot compute the reduction from the
frozen contracts alone without guessing at machine ids. The scheduler takes
``Target.free_slots`` and ``Target.context_length`` as given.

Ollama targets and rule 3
-------------------------
``Target`` (§8) has no ``kind`` field, so the scheduler treats a target with
exactly one machine as the ollama case for rule 3 ("never runs two different
models at once") and tracks one model per such target within a single ``plan``
call, starting from ``Target.busy_model``. A target with several machines (a
router) may serve several models at once and is not model-serialised. A router
target restricted to one machine is therefore treated conservatively as an
ollama target; that can only lose parallelism, never correctness.

Avoid and rule 5
----------------
``ReadyCell.avoid`` is applied per machine: a target whose usable machines
(the overlap of the target's machines with the cell's allowed machines) are all
avoided is skipped while any other eligible target exists, and
``Assignment.allow_machine_ids`` then never names an avoided machine. When the
avoided targets are the only eligible ones they are used anyway, so a cell can
always move; it fails again and finally fails at ``max_tries``.
"""

from collections.abc import Sequence

from odt.contracts import Assignment, ReadyCell, Target


def plan(ready: Sequence[ReadyCell], targets: Sequence[Target]) -> list[Assignment]:
    """Assign ready cells to targets, exactly as DESIGN §10 rules 1-5.

    Cells are considered in order of ``(-priority, row_idx, position)``; each
    cell goes to at most one target; a cell with no eligible target is left out
    (it stays pending for the next tick). Capacity is simulated: each assignment
    consumes one free slot of its target, so later cells see the effect.
    """
    tick = _Tick(targets)
    assignments: list[Assignment] = []
    for cell in _cell_order(ready):
        target, allowed_machines = _choose_target(cell, targets, tick)
        if target is None:
            continue
        model = _pick_model(cell, target, tick)
        assignments.append(
            Assignment(
                cell_id=cell.cell_id,
                host_id=target.host_id,
                model=model,
                allow_machine_ids=allowed_machines,
            )
        )
        tick.consume(target, model)
    return assignments


def _cell_order(ready: Sequence[ReadyCell]) -> list[ReadyCell]:
    """DESIGN §10 rule 1: order of ``(-priority, row_idx, position)``.

    ``sorted`` is stable, so cells with an identical key keep input order.
    """
    return sorted(ready, key=lambda cell: (-cell.priority, cell.row_idx, cell.position))


class _Tick:
    """Mutable view of target capacity during one ``plan`` call."""

    def __init__(self, targets: Sequence[Target]) -> None:
        self._free: dict[str, int] = {t.host_id: t.free_slots for t in targets}
        self._in_flight: dict[str, int] = {t.host_id: t.in_flight for t in targets}
        self._busy: dict[str, str | None] = {t.host_id: t.busy_model for t in targets}

    @property
    def free_slots(self) -> dict[str, int]:
        return self._free

    @property
    def in_flight(self) -> dict[str, int]:
        return self._in_flight

    def busy_model(self, host_id: str) -> str | None:
        return self._busy.get(host_id)

    def consume(self, target: Target, model: str) -> None:
        host_id = target.host_id
        self._free[host_id] -= 1
        self._in_flight[host_id] += 1
        # An ollama-style target (one machine) now runs one model: remember it
        # so rule 3 holds for the rest of this tick too.
        if _single_machine(target) and self._busy.get(host_id) is None:
            self._busy[host_id] = model


def _choose_target(
    cell: ReadyCell, targets: Sequence[Target], tick: _Tick
) -> tuple[Target | None, tuple[str, ...]]:
    """DESIGN §10 rules 2-5: the best eligible target for one cell.

    Returns the target and the machine ids a request to it may use (I4), or
    ``(None, ())`` when no target is eligible. ``avoid`` is applied per
    machine: a target whose every usable machine was avoided is skipped while
    any other eligible target exists, and only then used again.
    """
    avoid = set(cell.avoid)
    clean: list[tuple[Target, tuple[str, ...]]] = []
    avoided_only: list[tuple[Target, tuple[str, ...]]] = []
    for target in targets:
        if tick.free_slots[target.host_id] <= 0:
            continue  # rule 2: no free slot
        if not _shares_model(cell, target):
            continue  # rule 2: no model in common
        overlap = _overlap_machines(cell, target)
        if not overlap:
            continue  # rule 2: no machine in common
        context = target.context_length
        if context is not None and context < cell.est_tokens:
            continue  # rule 2: the cell does not fit the context
        busy = tick.busy_model(target.host_id)
        if _single_machine(target) and busy is not None and busy not in cell.models:
            continue  # rule 3: this ollama target is busy with another model
        usable = tuple(machine for machine in overlap if machine not in avoid)
        if usable:
            clean.append((target, usable))
        else:
            avoided_only.append((target, overlap))
    pool = clean if clean else avoided_only  # rule 5, with its "if any other"
    if not pool:
        return None, ()
    # Rule 4: most free slots, then least in flight, then lowest host id.
    best, allowed = min(
        pool,
        key=lambda pair: (
            -tick.free_slots[pair[0].host_id],
            tick.in_flight[pair[0].host_id],
            pair[0].host_id,
        ),
    )
    return best, allowed


def _single_machine(target: Target) -> bool:
    """True for the ollama case: a target with exactly one machine."""
    return len(target.machine_ids) == 1


def _shares_model(cell: ReadyCell, target: Target) -> bool:
    cell_models = set(cell.models)
    return any(model in cell_models for model in target.models)


def _overlap_machines(cell: ReadyCell, target: Target) -> tuple[str, ...]:
    """The cell's allowed machines that this target has, in cell order."""
    target_machines = set(target.machine_ids)
    return tuple(machine for machine in cell.machine_ids if machine in target_machines)


def _pick_model(cell: ReadyCell, target: Target, tick: _Tick) -> str:
    """The model tag to request from this target for this cell.

    A busy single-machine target keeps its one model (rule 3); otherwise the
    first of the cell's models, in cell order, that the target serves.
    """
    if _single_machine(target):
        busy = tick.busy_model(target.host_id)
        if busy is not None:
            return busy
    target_models = set(target.models)
    for model in cell.models:
        if model in target_models:
            return model
    raise AssertionError("unreachable: _choose_target checked the model overlap")
