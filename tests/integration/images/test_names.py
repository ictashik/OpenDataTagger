"""Where an image is written and what it is called when it leaves (DESIGN §22).
The values of a row name files in an export and a zip, and only there."""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest
from images_helpers import (
    STORED,
    Servers,
    finish,
    images_of,
    make_project,
    picture,
    stored_files,
    views,
)

from odt.contracts import ColumnSpec, Condition
from odt.db import repo_runs
from odt.engine import create_run, rerun_cell, review_cell
from odt.ingest import IngestError, export_run
from odt.ingest import images as image_files

HOSTILE = [
    "../x",
    "/etc/passwd",
    "..",
    "a\\..\\b",
    "",
    "same",
    "SAME",
    "n" * 300,
    "  spaced out  ",
    "=1+1",
    "row7",
]


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("../x", "x"),
        ("/etc/passwd", "etc_passwd"),
        ("..", "row3"),
        ("", "row3"),
        ("a b.png", "a_b_png"),
        ("né", "n"),
        ("Ab-9_c", "Ab-9_c"),
        ("n" * 300, "n" * 80),
    ],
)
def test_a_name_holds_only_letters_digits_and_two_marks(value: str, name: str) -> None:
    assert image_files.safe_name(value, "row3") == name


def _csv(data: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def _zip(conn: sqlite3.Connection, data_dir: Path, **which: object) -> zipfile.ZipFile:
    out = io.BytesIO()
    image_files.write_zip(conn, data_dir, out, **which)  # type: ignore[arg-type]
    return zipfile.ZipFile(out)


async def test_a_row_value_cannot_put_a_file_outside_the_folder(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers, tmp_path: Path
) -> None:
    await servers.add(slots=4)
    project = make_project(conn, [picture(name_from="tag")], tags=HOSTILE)
    run = create_run(conn, project, models=[])
    await finish(data_dir, run.run_id)

    # On disk ODT names every file: nothing of a row is in a path.
    assert len(stored_files(data_dir)) == len(HOSTILE)
    assert all(STORED.fullmatch(file) for file in stored_files(data_dir))
    assert {p.name for p in tmp_path.iterdir()} == {"data"}

    names = [row["picture"] for row in _csv(export_run(conn, run.run_id).data)]
    assert names == [
        "images/x.png",
        "images/etc_passwd.png",
        "images/row2.png",
        "images/a_b.png",
        "images/row4.png",
        "images/same.png",
        "images/SAME_row6.png",  # case alone does not tell two files apart everywhere
        f"images/{'n' * 80}.png",
        "images/spaced_out.png",
        "images/1_1.png",
        "images/row7.png",
    ]
    archive = _zip(conn, data_dir, run_id=run.run_id)
    assert sorted(archive.namelist()) == sorted([*names, "synthetic-run1.csv"])
    assert _csv(archive.read("synthetic-run1.csv")) == _csv(export_run(conn, run.run_id).data)
    archive.extractall(tmp_path / "out")
    extracted = {
        p.relative_to(tmp_path / "out").as_posix() for p in (tmp_path / "out").rglob("*.png")
    }
    assert extracted == set(names)


async def test_names_that_meet_are_told_apart(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add(slots=4)
    columns = [
        picture("first", name_from="tag", num_images=2),
        picture("second", "Another of {note}", name_from="tag"),
    ]
    project = make_project(conn, columns, tags=["cat", "cat", "cat_2"])
    run = create_run(conn, project, models=[])
    await finish(data_dir, run.run_id)

    names = [image.name for image in image_files.name_images(conn, _run(conn, run.run_id))]
    assert len({name.casefold() for name in names}) == len(names) == 9
    assert names[:3] == ["images/cat.png", "images/cat_2.png", "images/cat_row0.png"]


def _run(conn: sqlite3.Connection, run_id: str) -> repo_runs.Run:
    found = repo_runs.get_run(conn, run_id)
    assert found is not None
    return found


async def test_an_output_column_can_name_the_images(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    # A text column whose cells are all skipped: each holds its default.
    never = Condition(field="tag", op="==", value="no", default="a red/kite")
    label = ColumnSpec(name="label", prompt="Name it.", condition=never)
    project = make_project(conn, [label, picture(name_from="label")], tags=["k"])
    run = create_run(conn, project, models=["fake-model"])
    await finish(data_dir, run.run_id)

    [row] = _csv(export_run(conn, run.run_id).data)

    assert (row["label"], row["picture"]) == ("a red/kite", "images/a_red_kite.png")


async def test_an_export_names_the_picture_the_cell_holds(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    condition = Condition(field="tag", op="==", value="no", default="")
    column = picture(name_from="tag", num_images=2, fields={"condition": None})
    skipped = picture("other", "B {note}", fields={"condition": condition})
    project = make_project(conn, [column, skipped], tags=["a", "b", "c"])
    run = create_run(conn, project, models=[])
    await finish(data_dir, run.run_id)
    cells = {v.row_idx: v for v in views(conn, run.run_id) if v.value != "N/A"}
    chosen = images_of(conn, cells[0].id)[1]
    review_cell(conn, cells[0].id, "edit", chosen.file)
    review_cell(conn, cells[1].id, "reject")

    rows = _csv(export_run(conn, run.run_id).data)

    assert [row["picture"] for row in rows] == ["images/a.png", "", "images/c.png"]
    assert [row["other"] for row in rows] == ["N/A", "N/A", "N/A"]
    assert "picture_exp" not in rows[0]
    archive = _zip(conn, data_dir, run_id=run.run_id)
    # The chosen picture has the row's name; the others follow it. A rejected
    # cell shows none, so none of its pictures leaves.
    assert sorted(n for n in archive.namelist() if n.startswith("images/")) == [
        "images/a.png",
        "images/a_2.png",
        "images/c.png",
        "images/c_2.png",
    ]
    assert archive.read("images/a.png") == (data_dir / chosen.file).read_bytes()


async def test_a_rerun_picture_stays_behind_unless_chosen(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    run = create_run(conn, make_project(conn, [picture()], rows=1), models=[])
    await finish(data_dir, run.run_id)
    [view] = views(conn, run.run_id)
    rerun_cell(conn, view.id)
    await finish(data_dir, run.run_id)
    old, new = images_of(conn, view.id)

    assert _zip(conn, data_dir, run_id=run.run_id).read("images/row0.png") == (
        data_dir / new.file
    ).read_bytes()
    review_cell(conn, view.id, "edit", old.file)
    archive = _zip(conn, data_dir, run_id=run.run_id)
    assert archive.read("images/row0.png") == (data_dir / old.file).read_bytes()
    assert archive.read("images/row0_2.png") == (data_dir / new.file).read_bytes()


async def test_a_zip_of_several_runs_or_of_chosen_cells(
    conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    await servers.add()
    one = make_project(conn, [picture()], rows=2, name="one")
    two = make_project(conn, [picture()], rows=1, name="one")  # the same name
    first = create_run(conn, one, models=[])
    second = create_run(conn, two, models=[])
    await finish(data_dir, first.run_id)
    await finish(data_dir, second.run_id)

    assert sorted(_zip(conn, data_dir).namelist()) == [
        "one-run1-2/images/row0.png",
        "one-run1-2/one-run1.csv",
        "one-run1/images/row0.png",
        "one-run1/images/row1.png",
        "one-run1/one-run1.csv",
    ]
    assert len(_zip(conn, data_dir, project_id=two).namelist()) == 2
    second_row = views(conn, first.run_id)[1]
    assert sorted(_zip(conn, data_dir, cell_ids=[second_row.id]).namelist()) == [
        "images/row1.png",
        "one-run1.csv",
    ]
    with pytest.raises(IngestError, match="no images"):
        _zip(conn, data_dir, cell_ids=[10**9])


@pytest.mark.parametrize(
    "file",
    [
        "../secret.png",
        "files/p/images/../../../secret.png",
        "files/../images/a.png",
        "/etc/hosts",
        "odt.sqlite3",
        "files/p/images/a.sqlite3",
        "files/p/images/missing.png",
    ],
)
def test_only_a_file_of_an_images_folder_is_served(tmp_path: Path, file: str) -> None:
    (tmp_path / "data" / "files" / "p" / "images").mkdir(parents=True)
    (tmp_path / "secret.png").write_bytes(b"secret")
    (tmp_path / "data" / "odt.sqlite3").write_bytes(b"secret")
    (tmp_path / "data" / "files" / "p" / "images" / "a.sqlite3").write_bytes(b"secret")
    assert image_files.path_of(tmp_path / "data", file) is None


def test_a_link_out_of_the_folder_is_not_followed(tmp_path: Path) -> None:
    folder = tmp_path / "data" / "files" / "p" / "images"
    folder.mkdir(parents=True)
    (tmp_path / "secret.png").write_bytes(b"secret")
    os.symlink(tmp_path / "secret.png", folder / "a.png")
    assert image_files.path_of(tmp_path / "data", "files/p/images/a.png") is None
    image_files.remove(tmp_path / "data", ["files/p/images/a.png"])
    assert (tmp_path / "secret.png").exists()
