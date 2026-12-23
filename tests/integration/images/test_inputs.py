"""Image inputs (DESIGN §22): the pictures a text column sends with its calls,
and what a row may never make the engine open."""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from images_helpers import (
    EYES,
    Servers,
    calls,
    counts,
    data_uri,
    finish,
    images_of,
    judging,
    picture,
    shown,
    views,
)
from PIL import Image

from odt.contracts import AnswerType, ColumnSpec, Condition
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects, repo_runs
from odt.db._common import new_id
from odt.engine import InvalidRequestError, create_run, preview_run, review_cell
from odt.ingest.reference import add_reference
from odt.testing.fake_server import FakeBackend, FakeServer


def describe(
    name: str = "description", images: Sequence[str] = ("picture",), **fields: Any
) -> ColumnSpec:
    """A text column that sends images."""
    extra = {"images": list(images)} | fields.pop("extra", {})
    return ColumnSpec(name=name, prompt="Describe {note}", explain=False, extra=extra, **fields)


def project_of(
    conn: sqlite3.Connection,
    specs: Sequence[ColumnSpec],
    data: Sequence[dict[str, str]] | None = None,
    *,
    name: str = "synthetic",
) -> str:
    """A project over ``data``; two rows of ``note`` by default."""
    rows = list(data or ({"note": "first"}, {"note": "second"}))
    project = repo_projects.create(conn, name)
    dataset = repo_datasets.create_dataset(
        conn, project.id, "synthetic.csv", list(rows[0]), len(rows), "0" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, rows)
    for position, spec in enumerate(specs):
        repo_columns.create_column(conn, project.id, spec.name, position, spec)
    return project.id


def made_file(data_dir: Path, project_id: str, folder: str = "inputs", red: int = 200) -> str:
    """A picture where ODT keeps one, under a name like ODT's: its stored name."""
    file = f"files/{project_id}/{folder}/{new_id()}.png"
    path = data_dir / file
    path.parent.mkdir(parents=True, exist_ok=True)
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (red, 10, 10)).save(out, "PNG")
    path.write_bytes(out.getvalue())
    return file


def put_rows(conn: sqlite3.Connection, project_id: str, values: Sequence[str]) -> None:
    """Newer data for the project: a ``note`` and a ``photo`` per row."""
    rows = [{"note": f"row {i}", "photo": value} for i, value in enumerate(values)]
    dataset = repo_datasets.create_dataset(
        conn, project_id, "photos.csv", ["note", "photo"], len(rows), "1" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, rows)


# --- the image of an earlier column -------------------------------------------


async def test_each_row_sends_the_picture_made_for_it(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    eyes = await servers.add_chat()
    # The picture is not part of the column's context: it still waits for it.
    words = describe(context=("note",))
    run = create_run(conn, project_of(conn, [picture(), words]), models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 4}
    files = {
        view.row_idx: str(view.value)
        for view in views(conn, run.run_id)
        if str(view.value).startswith("files/")
    }
    sent = {body["messages"][-1]["content"][0]["text"]: shown(body) for body in calls(eyes)}
    assert sent == {
        "Record:\n  note: first\n\nTask: Describe first": [data_uri(data_dir, files[0])],
        "Record:\n  note: second\n\nTask: Describe second": [data_uri(data_dir, files[1])],
    }


async def test_the_chosen_picture_is_the_one_sent(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    project = project_of(conn, [picture(num_images=2), describe()], [{"note": "only"}])
    run = create_run(conn, project, models=[EYES])
    # Nothing can describe yet: the run makes its pictures and waits.
    await finish(data_dir, run.run_id, return_when_waiting=True)
    cell = next(view for view in views(conn, run.run_id) if view.status == "done")
    _first, second = images_of(conn, cell.id)
    review_cell(conn, cell.id, "edit", second.file)

    eyes = await servers.add_chat()
    await finish(data_dir, run.run_id)

    [body] = calls(eyes)
    assert shown(body) == [data_uri(data_dir, second.file)]


async def test_i1_a_row_without_its_picture_is_not_asked_about(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    eyes = await servers.add_chat()
    some = picture(fields={"condition": Condition(field="note", op="==", value="first")})
    run = create_run(conn, project_of(conn, [some, describe()]), models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 2, "skipped": 1, "failed": 1}
    [failed] = [view for view in views(conn, run.run_id) if view.status == "failed"]
    assert failed.value is None and failed.row_idx == 1
    assert failed.error == "column 'picture' has no image for this row"
    assert len(calls(eyes)) == 1  # nothing was asked about the row without one


async def test_i1_every_row_may_lack_a_picture_without_pausing_the_run(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    eyes = await servers.add_chat()
    project = project_of(conn, [describe(images=("photo",))])
    put_rows(conn, project, [""] * 40)
    run = create_run(conn, project, models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"failed": 40}
    found = repo_runs.get_run(conn, run.run_id)
    assert found is not None and found.status == "finished_with_errors"
    assert calls(eyes) == []


async def test_every_call_of_a_quality_column_carries_the_picture(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    eyes = await servers.add_chat()
    eyes.script = judging(True)
    eyes.context_length = 32768  # room for a verdict that thinks: 8000 tokens (§20)

    def answer_or_verdict(model: str, request: dict[str, Any]) -> dict[str, Any]:
        verdict = "Proposed answer:" in str(request["messages"][-1]["content"])
        return {"ok": True, "reason": "fine"} if verdict else {"answer": "a shape"}

    eyes.script = answer_or_verdict
    column = describe(images=("photo",), extra={"quality": {"verify": {"by": [EYES]}}})
    project = project_of(conn, [column])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    run = create_run(conn, project, models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    assert [shown(body) for body in calls(eyes)] == [[data_uri(data_dir, file)]] * 2


async def test_several_named_columns_send_their_pictures_in_that_order(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    eyes = await servers.add_chat()
    project = project_of(conn, [picture(), describe(images=("picture", "photo"))])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    run = create_run(conn, project, models=[EYES])

    await finish(data_dir, run.run_id)

    made = next(v.value for v in views(conn, run.run_id) if "/images/" in str(v.value))
    [body] = calls(eyes)
    assert shown(body) == [data_uri(data_dir, str(made)), data_uri(data_dir, file)]


async def test_without_images_the_request_is_a_plain_one(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    eyes = await servers.add_chat()
    plain = replace(describe(), extra={"images": []})
    run = create_run(conn, project_of(conn, [plain]), models=[EYES])

    await finish(data_dir, run.run_id)

    assert [isinstance(body["messages"][-1]["content"], str) for body in calls(eyes)] == [True] * 2


async def test_a_column_that_looks_things_up_sends_its_picture_too(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    """The lookup builds the call anew (§23): the picture has to be on that one."""
    both = FakeServer("ollama")
    both.model_tags = [EYES, "embed-model"]
    both.honour_schema = True
    await servers.add_chat("eyes", both, trusted=True)
    spec = describe(images=("photo",), extra={"retrieval": {"top_k": 1}})
    project = project_of(conn, [spec], [{"note": "replaced", "photo": ""}])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    add_reference(conn, data_dir, project, "codes.csv", b"term,code\narm,S52\n", "embed-model")
    run = create_run(conn, project, models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [body] = calls(both)
    assert "Reference data:" in body["messages"][-1]["content"][0]["text"]
    assert shown(body) == [data_uri(data_dir, file)]


async def test_i4_pictures_go_only_to_allowed_machines(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    router = FakeServer("router")
    router.backends = [FakeBackend("out", model=EYES), FakeBackend("in", model=EYES)]
    router.honour_schema = True
    await servers.add_chat("router", router, mode="router")
    other = await servers.add_chat("other", trusted=False)
    host = repo_fleet.get_host_by_name(conn, "router")
    assert host is not None
    for machine in repo_fleet.list_machines(conn, host.id):
        repo_fleet.set_trusted(conn, machine.id, machine.name == "in")
    project = project_of(conn, [describe(images=("photo",))])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    run = create_run(conn, project, models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [request] = [r for r in router.requests if r.method == "POST"]
    assert request.headers["x-fleet-allow"] == "in"
    assert shown(request.json_body()) == [{"url": data_uri(data_dir, file)}]
    assert calls(other) == []


# --- what a row may not make the engine open ----------------------------------

_opened: list[str] | None = None


def _note_opens(event: str, args: tuple[Any, ...]) -> None:
    if _opened is not None and event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        _opened.append(os.fsdecode(args[0]))


@pytest.fixture(scope="module")
def _hooked() -> None:
    sys.addaudithook(_note_opens)  # it cannot be taken away: it only listens when asked


@pytest.fixture
def opened(_hooked: None) -> Iterator[list[str]]:
    """Every file this process opens while the test runs."""
    global _opened
    _opened = found = []
    try:
        yield found
    finally:
        _opened = None


async def test_a_path_found_in_row_data_is_never_opened(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: Servers,
    tmp_path: Path,
    opened: list[str],
) -> None:
    eyes = await servers.add_chat()
    project = project_of(conn, [describe(images=("photo",))])
    secret = tmp_path / "secret.png"
    Image.new("RGB", (8, 8)).save(secret)
    theirs = project_of(conn, [], name="theirs")
    elsewhere = made_file(data_dir, theirs)  # a real import, of another project
    generated = made_file(data_dir, project, "images")  # this one's, in the other folder
    mine = data_dir / "files" / project / "inputs"
    mine.mkdir(parents=True, exist_ok=True)
    link = f"files/{project}/inputs/{new_id()}.png"
    (data_dir / link).symlink_to(secret)  # even a name of the right shape
    values = [
        str(secret),
        os.path.relpath(secret, data_dir),
        f"files/{project}/inputs/../../../secret.png",
        f"./{elsewhere}",
        elsewhere,
        generated,
        link,
        f" {made_file(data_dir, project)}",
        f"{made_file(data_dir, project)}\n",
        secret.as_uri(),
        "http://example.invalid/picture.png",
        "data:image/png;base64,AAAA",
        "~/secret.png",
        "",
    ]
    put_rows(conn, project, values)
    run = create_run(conn, project, models=[EYES])
    opened.clear()

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"failed": len(values)}
    assert calls(eyes) == []
    named = {secret.resolve(), (data_dir / elsewhere).resolve(), (data_dir / generated).resolve()}
    assert opened, "the hook saw nothing: it would not have seen a picture either"
    assert not named & {Path(path).resolve() for path in opened}
    assert all("secret" not in (view.error or "") for view in views(conn, run.run_id))


async def test_the_hook_sees_a_picture_being_sent(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers, opened: list[str]
) -> None:
    """The control of the test above: a stored name is opened, and seen."""
    await servers.add_chat()
    project = project_of(conn, [describe(images=("photo",))])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    run = create_run(conn, project, models=[EYES])
    opened.clear()

    await finish(data_dir, run.run_id)

    assert (data_dir / file).resolve() in {Path(path).resolve() for path in opened}


async def test_a_picture_that_is_gone_fails_the_cell(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    eyes = await servers.add_chat()
    project = project_of(conn, [describe(images=("photo",))])
    file = made_file(data_dir, project)
    put_rows(conn, project, [file])
    run = create_run(conn, project, models=[EYES])
    (data_dir / file).unlink()

    await finish(data_dir, run.run_id)

    [view] = views(conn, run.run_id)
    assert view.status == "failed" and view.value is None
    assert view.error == "the image of column 'photo' cannot be read"
    assert calls(eyes) == []


# --- what is refused ----------------------------------------------------------


@pytest.mark.parametrize(
    "columns,reason",
    [
        ([describe(images=("nothing",))], "images names 'nothing'"),
        ([describe(), picture()], "images names 'picture'"),
        ([describe("first", images=()), describe(images=("first",))], "images names 'first'"),
        (
            [picture(), replace(picture("other"), extra=picture().extra | {"images": ["picture"]})],
            "an image column sends no images",
        ),
        ([replace(describe(), extra={"images": "picture"})], "a list of column names"),
    ],
)
async def test_a_run_is_refused_for_images_it_could_not_send(
    conn: sqlite3.Connection, columns: list[ColumnSpec], reason: str
) -> None:
    project = project_of(conn, columns)

    with pytest.raises(InvalidRequestError, match=reason):
        preview_run(conn, project, models=[EYES])


def test_a_column_route_refuses_what_could_never_run(
    client: TestClient, conn: sqlite3.Connection
) -> None:
    project = project_of(conn, [picture()])

    def add(body: dict[str, Any]) -> tuple[int, str]:
        given = {"name": "c", "prompt": "p", "type": AnswerType.TEXT, "explain": False} | body
        reply = client.post(f"/api/projects/{project}/columns", json=given)
        return reply.status_code, str(reply.json().get("detail", ""))

    checked = {"model": "m", "check": {"models": [], "prompt": "p"}}
    assert add({"extra": {"image": checked}}) == (
        422,
        "image.check.models: must be a list of model tags, at least one",
    )
    assert add({"extra": {"images": "picture"}})[0] == 422
    assert add({"extra": {"images": ["nothing"]}})[0] == 422
    assert add({"extra": {"images": ["c"]}})[0] == 422
    assert add({"extra": {"images": ["picture"], "image": {"model": "m"}}})[0] == 422
    status, _ = add({"extra": {"images": ["picture"]}})
    assert status == 201
    [column] = [c for c in repo_columns.list_columns(conn, project) if c.name == "c"]
    changed = client.patch(f"/api/columns/{column.id}", json={"extra": {"images": ["gone"]}})
    assert changed.status_code == 422
    checked["check"] = {"models": ["see"], "prompt": "p"}
    assert add({"name": "d", "extra": {"image": checked}})[0] == 201
