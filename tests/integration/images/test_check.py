"""Make-and-check (DESIGN §22), against a fake ``sd_server`` and a fake vision
model."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from images_helpers import (
    EYES,
    Servers,
    asked,
    calls,
    counts,
    data_uri,
    finish,
    images_of,
    judging,
    make_project,
    picture,
    shown,
    stored_files,
    views,
)

from odt.contracts import ColumnSpec
from odt.db import repo_attempts, repo_fleet, repo_projects, repo_runs, repo_votes
from odt.engine import (
    InvalidRequestError,
    create_run,
    preview_run,
    rerun_cell,
    run_summary,
)
from odt.ingest import images as image_files
from odt.testing.fake_sd import MODEL
from odt.testing.fake_server import FakeBackend, FakeServer

WHAT = "Is there a shape in it?"


def checked(
    max_attempts: int = 3, models: tuple[str, ...] = (EYES,), prompt: str = WHAT, **settings: object
) -> ColumnSpec:
    check = {"models": list(models), "prompt": prompt, "max_attempts": max_attempts}
    return picture(check=check, **settings)


async def test_rejected_twice_then_accepted_leaves_three_images_and_one_chosen(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    eyes.script = judging(False, False, True)
    run = create_run(conn, make_project(conn, [checked(seed=7)], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [view] = views(conn, run.run_id)
    first, second, third = images_of(conn, view.id)
    assert [image.verdict for image in (first, second, third)] == [
        "rejected",
        "rejected",
        "accepted",
    ]
    assert (first.verdict_reason, third.verdict_reason) == ("it looks wrong", "it looks right")
    assert view.value == third.file and view.flag is None
    assert stored_files(data_dir) == {first.file, second.file, third.file}
    # The column's seed makes the first picture only: again would be the same one.
    assert first.seed == 7 and len({first.seed, second.seed, third.seed}) == 3
    # I3: the cell says who made the picture, not who judged it.
    assert (view.machine, view.model) == (servers.machine().name, MODEL)
    [cell] = repo_votes.progress(conn, [view.id]).values()
    assert [(vote.role, vote.value) for vote in cell[0]] == [
        ("answer", first.file),
        ("verdict", "no"),
        ("answer", second.file),
        ("verdict", "no"),
        ("answer", third.file),
        ("verdict", "yes"),
    ]
    attempts = repo_attempts.list_for_cell(conn, view.id)
    assert [(attempt.outcome, attempt.model) for attempt in attempts] == [
        ("ok", MODEL),
        ("ok", EYES),
    ] * 3
    assert (asked(maker), len(calls(eyes))) == (3, 3)
    # Each check was shown the picture it judged, and no other.
    assert [shown(body) for body in calls(eyes)] == [
        [data_uri(data_dir, image.file)] for image in (first, second, third)
    ]


async def test_rejecting_all_of_them_leaves_the_last_flagged(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    eyes.script = judging(False)
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [view] = views(conn, run.run_id)
    held = images_of(conn, view.id)
    assert [image.verdict for image in held] == ["rejected"] * 3
    assert view.value == held[-1].file
    assert view.flag == "check failed: it looks wrong"
    assert run_summary(conn, run.run_id).needs_review == 1
    assert (asked(maker), len(calls(eyes))) == (3, 3)
    # Only the one the cell shows leaves: the others were turned down.
    found = repo_runs.get_run(conn, run.run_id)
    assert found is not None
    assert [named.file for named in image_files.name_images(conn, found)] == [held[-1].file]


async def test_the_check_call_is_what_design_fixes(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    column = checked(prompt="Does it show {note}?", format="jpg")
    run = create_run(conn, make_project(conn, [column], rows=1), models=[])

    await finish(data_dir, run.run_id)

    [view] = views(conn, run.run_id)
    assert view.value is not None and view.value.endswith(".jpg")
    [body] = calls(eyes)
    text = (
        "The image was made from: A picture of synthetic note 00000\n\n"
        "Check: Does it show synthetic note 00000?\n\n"
        "Does the image pass? Reply with ok true or false and a short reason."
    )
    assert body["model"] == EYES
    assert body["messages"] == [
        {
            "role": "system",
            "content": "You check one generated image. Reply only with JSON that matches the"
            " given schema.",
        },
        {
            "role": "user",
            "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": data_uri(data_dir, view.value)},
            ],
        },
    ]
    assert body["response_format"]["json_schema"]["schema"] == {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["ok", "reason"],
        "additionalProperties": False,
    }
    assert "check" not in maker.generations[0]


@pytest.mark.parametrize(
    "switch,said",
    [("invalid_nth", "unchecked: invalid"), ("fail_nth", "unchecked: HTTP 400")],
)
async def test_a_check_given_up_flags_the_picture_unchecked(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers, switch: str, said: str
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    setattr(eyes, switch, 1)  # every check is unreadable, or refused
    eyes.fail_status = 400
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [view] = views(conn, run.run_id)
    [image] = images_of(conn, view.id)
    assert view.value == image.file and image.verdict is None
    assert view.flag is not None and view.flag.startswith(said)
    assert asked(maker) == 1


async def test_i1_a_generation_that_never_succeeds_fails_the_cell_and_is_not_checked(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    maker.fail_next = 100
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"failed": 1}
    [view] = views(conn, run.run_id)
    assert view.value is None and images_of(conn, view.id) == []
    assert stored_files(data_dir) == set() and calls(eyes) == []


async def test_a_generation_that_fails_after_a_rejection_keeps_the_rejected_picture(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()

    def reject_and_break_the_maker(model: str, request: dict[str, object]) -> dict[str, object]:
        maker.fail_next = 100
        return {"ok": False, "reason": "it looks wrong"}

    eyes.script = reject_and_break_the_maker
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [view] = views(conn, run.run_id)
    [image] = images_of(conn, view.id)
    assert view.value == image.file and image.verdict == "rejected"
    assert view.flag is not None
    assert view.flag.startswith("check failed: it looks wrong; no new image: HTTP 500")
    assert asked(maker) == 4  # one picture, then the three tries of a second


async def test_each_picture_of_a_generation_is_checked_before_another_is_made(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    eyes.script = judging(False, True)
    run = create_run(conn, make_project(conn, [checked(num_images=3)], rows=1), models=[])

    await finish(data_dir, run.run_id)

    [view] = views(conn, run.run_id)
    first, second, third = images_of(conn, view.id)
    assert [image.verdict for image in (first, second, third)] == ["rejected", "accepted", None]
    assert view.value == second.file and view.flag is None
    assert (asked(maker), len(calls(eyes))) == (1, 2)
    # The one turned down stays in the gallery and out of the zip.
    found = repo_runs.get_run(conn, run.run_id)
    assert found is not None
    named = image_files.name_images(conn, found)
    assert [entry.file for entry in named] == [second.file, third.file]


async def test_i6_a_restart_checks_the_picture_that_was_made_and_makes_no_other(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])
    # No machine has the vision model yet: the engine makes the picture and waits.
    await finish(data_dir, run.run_id, return_when_waiting=True)
    waiting = repo_runs.get_run(conn, run.run_id)
    assert waiting is not None and waiting.status == "waiting"
    assert "--kind ollama|router" in (waiting.wait_reason or "")
    assert asked(maker) == 1 and counts(conn, run.run_id) == {"pending": 1}

    eyes = await servers.add_chat()
    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    assert (asked(maker), len(calls(eyes))) == (1, 1)


async def test_a_check_model_no_machine_has_keeps_the_run_waiting_and_names_it(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    words = FakeServer("ollama")
    words.model_tags = ["fake-model"]
    await servers.add_chat("words", words)
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id, return_when_waiting=True)

    waiting = repo_runs.get_run(conn, run.run_id)
    assert waiting is not None and waiting.status == "waiting"
    assert f"does not have {EYES}" in (waiting.wait_reason or "")
    assert calls(words) == []


async def test_a_rerun_starts_the_check_over(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    maker = await servers.add()
    eyes = await servers.add_chat()
    eyes.script = judging(False, False, False, True)
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])
    await finish(data_dir, run.run_id)
    [view] = views(conn, run.run_id)
    assert view.flag is not None

    rerun_cell(conn, view.id)
    await finish(data_dir, run.run_id)

    [view] = views(conn, run.run_id)
    held = images_of(conn, view.id)
    assert [image.current for image in held] == [False, False, False, True]
    assert view.value == held[-1].file and view.flag is None
    [cell] = repo_votes.progress(conn, [view.id]).values()
    assert [vote.role for vote in cell[0]] == ["answer", "verdict"]
    assert asked(maker) == 4


async def test_i4_an_untrusted_vision_machine_is_shown_nothing(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    eyes = await servers.add_chat(trusted=False)
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id, return_when_waiting=True)

    waiting = repo_runs.get_run(conn, run.run_id)
    assert waiting is not None and waiting.status == "waiting"
    assert "not trusted" in (waiting.wait_reason or "")
    assert calls(eyes) == []
    # Trusting it later lets the run go on: the list it froze did not shut it out.
    repo_fleet.set_trusted(conn, servers.machine("eyes").id, True)
    await finish(data_dir, run.run_id)
    assert counts(conn, run.run_id) == {"done": 1} and len(calls(eyes)) == 1


async def test_i4_the_projects_list_holds_for_check_calls(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    allowed = await servers.add_chat("allowed")
    other = await servers.add_chat("other")
    project = make_project(conn, [checked()], rows=4)
    repo_projects.update(
        conn,
        project,
        allowed_machines=(servers.machine().id, servers.machine("allowed").id),
    )
    run = create_run(conn, project, models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 4}
    assert (len(calls(allowed)), calls(other)) == (4, [])


async def test_i4_a_router_is_told_which_machines_may_see_the_picture(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    router = FakeServer("router")
    router.backends = [FakeBackend("out", model=EYES), FakeBackend("in", model=EYES)]
    router.honour_schema = True
    await servers.add_chat("router", router, mode="router")
    host = repo_fleet.get_host_by_name(conn, "router")
    assert host is not None
    for machine in repo_fleet.list_machines(conn, host.id):
        repo_fleet.set_trusted(conn, machine.id, machine.name == "in")
    run = create_run(conn, make_project(conn, [checked()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [request] = [r for r in router.requests if r.method == "POST"]
    assert request.headers["x-fleet-allow"] == "in"
    assert request.headers["x-fleet-models"] == EYES
    [view] = views(conn, run.run_id)
    assert view.value is not None
    # A router takes the picture as an object.
    assert shown(request.json_body()) == [{"url": data_uri(data_dir, view.value)}]


async def test_i4_a_cloud_model_checks_nothing(
    conn: sqlite3.Connection, servers: Servers, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ODT_ALLOW_CLOUD_MODELS", raising=False)
    await servers.add()
    project = make_project(conn, [checked(models=("seer:cloud",))], rows=1)

    with pytest.raises(InvalidRequestError, match="seer:cloud"):
        preview_run(conn, project, models=[])


async def test_a_preview_lists_who_could_check_and_a_narrowed_run_needs_one(
    conn: sqlite3.Connection, servers: Servers
) -> None:
    await servers.add()
    await servers.add_chat()
    project = make_project(conn, [checked()], rows=1)

    preview = preview_run(conn, project, models=[])

    assert [(need.role, need.models, len(need.machines)) for need in preview.needs] == [
        ("answer", (MODEL,), 1),
        ("verdict", (EYES,), 1),
    ]
    assert preview.wait_reason is None
    with pytest.raises(InvalidRequestError, match="none of the selected machines"):
        create_run(conn, project, models=[], machine_ids=[servers.machine().id])


async def test_the_check_runs_beside_a_column_of_words(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    words = FakeServer("ollama")
    words.model_tags = ["fake-model", EYES]
    words.honour_schema = True
    await servers.add_chat("words", words)
    said = replace(picture(name="caption"), extra={}, prompt="Name {note}")
    run = create_run(conn, make_project(conn, [said, checked()], rows=3), models=["fake-model"])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 6}
    assert sorted(body["model"] for body in calls(words)) == ["fake-model"] * 3 + [EYES] * 3
    assert {machine.name for machine in run_summary(conn, run.run_id).machines} == {
        "pictures",
        "words",
    }
