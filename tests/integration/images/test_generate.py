"""Image columns through the engine (DESIGN §22), against a fake ``sd_server``."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from images_helpers import (
    STORED,
    Servers,
    asked,
    counts,
    finish,
    images_of,
    make_project,
    picture,
    seeds_by_prompt,
    stored_files,
    views,
)
from PIL import Image

from odt.db import repo_attempts, repo_fleet, repo_projects
from odt.engine import (
    Engine,
    InvalidRequestError,
    create_run,
    preview_run,
    rerun_cell,
    retry_failed,
    review_cell,
    stop_run,
)
from odt.ingest import images as image_files
from odt.ingest import import_v1
from odt.testing.fake_sd import LORA, MODEL, FakeSdServer
from odt.testing.fake_sd import picture as made_up


async def test_20_rows_finish_with_their_files_and_who_made_them(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add(slots=2)
    project = make_project(conn, [picture()], rows=20)
    run = create_run(conn, project, models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 20}
    machine = servers.machine()
    files = set()
    for view in views(conn, run.run_id):
        assert view.value is not None and STORED.fullmatch(view.value)
        with Image.open(data_dir / view.value) as made:
            assert (made.format, made.size) == ("PNG", (64, 64))
        [image] = images_of(conn, view.id)
        assert image.file == view.value and image.current
        assert (image.machine_id, image.served_model) == (machine.id, MODEL)
        assert image.elapsed_ms >= 0 and image.params["prompt"].endswith(f"{view.row_idx:05d}")
        # I3: the cell says who made it, and a picture costs no tokens.
        assert (view.machine, view.model) == (machine.name, MODEL)
        [attempt] = repo_attempts.list_for_cell(conn, view.id)
        assert (attempt.outcome, attempt.prompt_tokens, attempt.completion_tokens) == ("ok", 0, 0)
        files.add(view.value)
    assert stored_files(data_dir) == files
    assert sorted(body["prompt"] for body in server.generations) == [
        f"A picture of synthetic note {i:05d}" for i in range(20)
    ]


async def test_the_request_is_the_columns_settings(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    column = picture(
        negative_prompt="blurry",
        width=128,
        height=64,
        steps=7,
        guidance=3.5,
        seed=42,
        num_images=2,
        loras=[{"id": LORA, "scale": 0.5}],
        scheduler="euler",
        format="jpg",
    )
    run = create_run(conn, make_project(conn, [column], rows=1), models=[])

    await finish(data_dir, run.run_id)

    [body] = server.generations
    assert body == {
        "model_id": MODEL,
        "prompt": "A picture of synthetic note 00000",
        "negative_prompt": "blurry",
        "width": 128,
        "height": 64,
        "steps": 7,
        "guidance_scale": 3.5,
        "seed": 42,
        "num_images": 2,
        "loras": [{"id": LORA, "scale": 0.5}],
        "scheduler": "euler",
    }
    [view] = views(conn, run.run_id)
    first, second = images_of(conn, view.id)
    assert view.value == first.file and first.file != second.file
    assert first.seed == second.seed == 42 and first.params == body
    for image in (first, second):
        assert image.file.endswith(".jpg")
        with Image.open(data_dir / image.file) as made:
            assert (made.format, made.size) == ("JPEG", (128, 64))


@pytest.mark.parametrize(
    ("switch", "value", "outcome"),
    [
        ("fail_nth", 1, "server_error"),
        ("invalid_nth", 1, "invalid"),  # a reply with no image
        ("bad_image", True, "invalid"),  # something that is not a picture
    ],
)
async def test_a_failure_stores_no_value_and_no_file(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: Servers,
    switch: str,
    value: object,
    outcome: str,
) -> None:
    server = await servers.add()
    setattr(server, switch, value)
    run = create_run(conn, make_project(conn, [picture()], rows=1), models=[], max_tries=1)

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"failed": 1}
    [view] = views(conn, run.run_id)
    assert view.value is None and view.error  # I1
    assert images_of(conn, view.id) == []
    assert stored_files(data_dir) == set()
    assert [a.outcome for a in repo_attempts.list_for_cell(conn, view.id)] == [outcome]


async def test_a_request_the_server_refuses_is_not_sent_again(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    server.fail_nth, server.fail_status = 1, 422
    run = create_run(conn, make_project(conn, [picture()], rows=1), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"failed": 1} and asked(server) == 1
    [view] = views(conn, run.run_id)
    assert [a.outcome for a in repo_attempts.list_for_cell(conn, view.id)] == ["bad_request"]


def test_half_a_batch_is_not_kept(tmp_path: Path) -> None:
    whole = made_up("a", 1, 0, 64, 64)
    with pytest.raises(OSError):
        image_files.store(tmp_path, "project", [whole, whole[:40]], "png")
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_a_transparent_picture_is_stored_as_jpg_on_white(tmp_path: Path) -> None:
    out = io.BytesIO()
    Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(out, "PNG")
    [(_, file)] = image_files.store(tmp_path, "project", [out.getvalue()], "jpg")
    with Image.open(tmp_path / file) as stored:
        assert stored.getpixel((4, 4)) == (255, 255, 255)


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"images": []}),
        json.dumps({"images": ["***"]}),
        json.dumps({"images": [base64.b64encode(b"GIF89a").decode()]}),
    ],
)
def test_a_reply_without_a_picture_is_refused(reply: str) -> None:
    with pytest.raises(ValueError):
        image_files.read_reply(reply)


async def test_a_retry_after_a_failure_asks_with_a_new_seed(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    server.fail_next = 1
    run = create_run(conn, make_project(conn, [picture(seed=7)], rows=2), models=[])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 2}
    asked_with = sorted(seeds_by_prompt(server).values(), key=len)
    assert asked_with[0] == [7]
    assert asked_with[1][0] == 7 and asked_with[1][1] != 7
    stored = {images_of(conn, v.id)[0].seed for v in views(conn, run.run_id)}
    assert stored == {7, asked_with[1][1]}  # what made each picture, not what was asked first


async def test_rerun_with_the_same_seed_or_a_new_one(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    run = create_run(conn, make_project(conn, [picture(seed=7)], rows=1), models=[])
    await finish(data_dir, run.run_id)
    [view] = views(conn, run.run_id)

    rerun_cell(conn, view.id)  # a new seed, though the column fixes one
    await finish(data_dir, run.run_id)
    second = server.generations[-1]["seed"]
    assert second != 7

    rerun_cell(conn, view.id, same_seed=True)
    await finish(data_dir, run.run_id)
    assert server.generations[-1]["seed"] == second

    held = images_of(conn, view.id)
    assert [(image.seed, image.current) for image in held] == [
        (7, False),
        (second, False),
        (second, True),
    ]
    assert stored_files(data_dir) == {image.file for image in held}  # history is kept
    [view] = views(conn, run.run_id)
    assert view.value == held[-1].file


async def test_the_same_seed_is_that_of_the_chosen_picture(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    run = create_run(conn, make_project(conn, [picture(seed=7)], rows=1), models=[])
    await finish(data_dir, run.run_id)
    [view] = views(conn, run.run_id)
    rerun_cell(conn, view.id)
    await finish(data_dir, run.run_id)
    older = images_of(conn, view.id)[0]

    review_cell(conn, view.id, "edit", older.file)
    rerun_cell(conn, view.id, same_seed=True)
    await finish(data_dir, run.run_id)

    assert server.generations[-1]["seed"] == older.seed == 7


async def test_retrying_failed_cells_asks_with_new_seeds(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    server.fail_next = 1
    project = make_project(conn, [picture(seed=7)], rows=1)
    run = create_run(conn, project, models=[], max_tries=1)
    await finish(data_dir, run.run_id)
    assert counts(conn, run.run_id) == {"failed": 1}

    retry_failed(conn, run.run_id)
    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [first, second] = [body["seed"] for body in server.generations]
    assert first == 7 and second != 7


async def test_a_new_run_can_use_an_earlier_runs_seeds(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add()
    project = make_project(conn, [picture("left"), picture("right", "Another of {note}")], rows=3)
    first = create_run(conn, project, models=[])
    await finish(data_dir, first.run_id)
    before = seeds_by_prompt(server)
    server.generations.clear()

    second = create_run(conn, project, models=[], seeds_from=first.run_id)
    await finish(data_dir, second.run_id)

    assert seeds_by_prompt(server) == before and len(before) == 6
    assert len({seed for [seed] in before.values()}) == 6  # by row and column, not one for all

    other = make_project(conn, [picture()], rows=1, name="other")
    with pytest.raises(InvalidRequestError, match="seeds_from"):
        create_run(conn, other, models=[], seeds_from=first.run_id)
    with pytest.raises(InvalidRequestError, match="seeds_from"):
        create_run(conn, project, models=[], seeds_from="no-such-run")


async def test_stop_cancels_only_what_is_in_flight(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    busy = await servers.add("busy")
    idle = FakeSdServer()
    idle.model_ids = ["fake/other"]  # nothing of this run can go there
    await servers.add("idle", idle)
    busy.generate_delay_s = 30.0
    run = create_run(conn, make_project(conn, [picture()], rows=3), models=[])
    engine = Engine(data_dir, tick_s=0.02, probe_interval_s=0.3)
    stop = asyncio.Event()
    working = asyncio.create_task(engine.run_forever(stop))
    try:
        async with asyncio.timeout(20):
            while busy.generating != 1:
                await asyncio.sleep(0.01)
            stop_run(conn, run.run_id)
            while busy.generating or not busy.cancels:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.2)  # several ticks with nothing left to cancel
    finally:
        stop.set()
        await asyncio.wait_for(working, 10)

    assert (busy.cancels, idle.cancels) == (1, 0)
    assert counts(conn, run.run_id) == {"cancelled": 3}
    assert all(v.value is None and not images_of(conn, v.id) for v in views(conn, run.run_id))
    assert stored_files(data_dir) == set()


async def test_an_untrusted_image_server_gets_no_row(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = await servers.add(trusted=False)
    run = create_run(conn, make_project(conn, [picture()], rows=2), models=[])

    await finish(data_dir, run.run_id, return_when_waiting=True)

    assert run.status == "waiting"
    assert counts(conn, run.run_id) == {"pending": 2}
    assert [r.method for r in server.requests if r.method != "GET"] == []  # I4


@pytest.mark.parametrize("narrowed_by", ["the project", "the run"])
async def test_only_an_allowed_image_server_gets_rows(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers, narrowed_by: str
) -> None:
    allowed = await servers.add("allowed")
    other = await servers.add("other")
    project = make_project(conn, [picture()], rows=4)
    chosen = [servers.machine("allowed").id]
    if narrowed_by == "the project":
        repo_projects.update(conn, project, allowed_machines=chosen)
        run = create_run(conn, project, models=[])
    else:
        run = create_run(conn, project, models=[], machine_ids=chosen)

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 4}
    assert (asked(allowed), asked(other)) == (4, 0)


async def test_quality_settings_and_a_broken_check_are_refused_not_ignored(
    conn: sqlite3.Connection, servers: Servers
) -> None:
    await servers.add()
    checked = picture(check={"model": "fake-model"})
    reviewed = replace(picture(), extra=picture().extra | {"quality": {"verify": {"by": ["m"]}}})
    for name, column, reason in (
        ("checked", checked, "image.check.model: not a key"),
        ("reviewed", reviewed, "no quality settings"),
    ):
        project = make_project(conn, [column], rows=1, name=name)
        with pytest.raises(InvalidRequestError, match=reason):
            preview_run(conn, project, models=["fake-model"])


V1_PARAMS = {
    "model": MODEL,
    "width": "64",
    "height": "64",
    "steps": "1",
    "guidance": "",
    "seed": "",
    "num_images": "1",
    "lora": LORA,
    "lora_scale": "0.7",
    "hf_token": "synthetic-not-a-token",
}


async def test_an_image_column_brought_over_from_v1_runs(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers, tmp_path: Path
) -> None:
    server = await servers.add()
    old = tmp_path / "AthensMT"
    old.mkdir()
    (old / "projects.csv").write_text(
        "project_id,name,csv_path,config_path,mode,image_naming_column,image_format\n"
        "old-pictures,old pictures,data.csv,config.csv,image,subject,jpg\n"
    )
    (old / "data.csv").write_text("subject\na red kite\na blue boat\n")
    quoted = json.dumps(V1_PARAMS).replace('"', '""')
    (old / "config.csv").write_text(
        f'OutputColumn,PromptTemplate,ImageParams\npicture,A drawing of {{subject}},"{quoted}"\n'
    )
    [imported] = import_v1(conn, old).projects
    assert imported.status == "imported" and imported.warnings == ()
    [stored] = conn.execute("SELECT spec FROM column_versions").fetchall()
    assert "synthetic-not-a-token" not in stored[0] and "hf_token" not in stored[0]  # §22

    run = create_run(conn, imported.project_id, models=[])
    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 2}
    assert {view.value.rsplit(".", 1)[1] for view in views(conn, run.run_id)} == {"jpg"}
    for body in server.generations:
        assert body["loras"] == [{"id": LORA, "scale": 0.7}]
        assert "hf_token" not in body and "synthetic-not-a-token" not in json.dumps(body)
    assert repo_fleet.list_hosts(conn)  # nothing of v1's connection settings was added
