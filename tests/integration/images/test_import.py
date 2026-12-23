"""Copying the image files of data into a project (DESIGN §22, PLANSPEC §5)."""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from images_helpers import (
    EYES,
    Servers,
    calls,
    counts,
    data_uri,
    finish,
    shown,
    stored_files,
)
from PIL import Image

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_projects
from odt.engine import create_run
from odt.ingest import IngestError, Table
from odt.ingest.image_inputs import (
    MAX_IMAGE_BYTES,
    discard,
    import_images,
    is_stored_name,
)

PROJECT = "a" * 32


def save(path: Path, format: str = "PNG", size: tuple[int, int] = (8, 8), red: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (red, 2, 3)).save(path, format)
    return path


def table(values: Sequence[str]) -> Table:
    return Table(
        ("note", "photo"), [{"note": f"row {i}", "photo": v} for i, v in enumerate(values)]
    )


@pytest.fixture
def plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder a plan and its data are in."""
    monkeypatch.delenv("ODT_PLAN_ROOTS", raising=False)
    folder = tmp_path / "plan"
    folder.mkdir()
    return folder


def test_files_are_copied_and_the_rows_name_the_copies(data_dir: Path, plan: Path) -> None:
    png = save(plan / "a.png")
    jpg = save(plan / "more" / "b.jpeg", "JPEG", red=2)
    data = table(["a.png", "more/b.jpeg", "", str(png), "a.png"])

    found = import_images(data_dir, PROJECT, data, ["photo"], base_dir=plan)

    first, second, empty, again, third = (row["photo"] for row in found.table.rows)
    assert first == again == third and first != second and empty == ""
    assert first.endswith(".png") and second.endswith(".jpg")
    assert all(is_stored_name(value, PROJECT, "inputs") for value in (first, second))
    assert (data_dir / first).read_bytes() == png.read_bytes()
    assert (data_dir / second).read_bytes() == jpg.read_bytes()
    assert set(found.created) == stored_files(data_dir) == {first, second}
    assert [row["note"] for row in found.table.rows] == [row["note"] for row in data.rows]
    assert data.rows[0]["photo"] == "a.png"  # the caller's table is not changed

    # The same data gives the same rows, so a plan applied again is the same data.
    second_time = import_images(data_dir, PROJECT, data, ["photo"], base_dir=plan)
    assert second_time.table.rows == found.table.rows and second_time.created == ()


def test_copies_of_data_that_was_not_stored_can_be_taken_away(data_dir: Path, plan: Path) -> None:
    save(plan / "a.png")
    found = import_images(data_dir, PROJECT, table(["a.png"]), ["photo"], base_dir=plan)

    discard(data_dir, found.created)

    assert stored_files(data_dir) == set()


def _outside(tmp_path: Path) -> str:
    return str(save(tmp_path / "outside" / "a.png"))


def _dotted(tmp_path: Path) -> str:
    save(tmp_path / "outside" / "a.png")
    return "../outside/a.png"


def _link(tmp_path: Path) -> str:
    (tmp_path / "plan" / "link.png").symlink_to(save(tmp_path / "outside" / "a.png"))
    return "link.png"


def _text(tmp_path: Path) -> str:
    (tmp_path / "plan" / "note.png").write_text("not a picture")
    return "note.png"


def _gif(tmp_path: Path) -> str:
    save(tmp_path / "plan" / "moving.png", "GIF")
    return "moving.png"


def _cut(tmp_path: Path) -> str:
    out = io.BytesIO()
    Image.effect_noise((64, 64), 60).save(out, "PNG")
    (tmp_path / "plan" / "cut.png").write_bytes(out.getvalue()[:200])
    return "cut.png"


def _heavy(tmp_path: Path) -> str:
    (tmp_path / "plan" / "heavy.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(MAX_IMAGE_BYTES))
    return "heavy.png"


def _wide(tmp_path: Path) -> str:
    Image.new("1", (8000, 6000)).save(tmp_path / "plan" / "wide.png")
    return "wide.png"


def _secret(tmp_path: Path) -> str:
    save(tmp_path / "plan" / "id_rsa.png")
    return "id_rsa.png"


@pytest.mark.parametrize(
    "make,reason",
    [
        (_outside, "outside the folders"),
        (_dotted, "outside the folders"),
        (_link, "outside the folders"),
        (lambda _: "gone.png", "does not exist"),
        (lambda _: "data.csv", "not a PNG or JPEG file"),
        (_text, "not a PNG or JPEG image"),
        (_gif, "not a PNG or JPEG image"),
        (_cut, "not a PNG or JPEG image"),
        (_heavy, "larger than 10 MB"),
        (_wide, "million pixels"),
        (_secret, "secret"),
    ],
)
def test_a_file_that_may_not_be_copied_stops_the_whole_import(
    data_dir: Path, plan: Path, tmp_path: Path, make: object, reason: str
) -> None:
    save(plan / "good.png")
    given = make(tmp_path)  # type: ignore[operator]

    with pytest.raises(IngestError, match=reason) as refused:
        import_images(data_dir, PROJECT, table(["good.png", given]), ["photo"], base_dir=plan)

    assert str(refused.value).startswith("row 2, column 'photo': ")
    assert stored_files(data_dir) == set()  # the good one before it is taken away


def test_a_file_in_the_data_directory_is_not_read(data_dir: Path, plan: Path) -> None:
    inside = save(data_dir / "files" / ("b" * 32) / "inputs" / "theirs.png")

    with pytest.raises(IngestError, match="data directory"):
        import_images(
            data_dir, PROJECT, table([str(inside)]), ["photo"], base_dir=plan, roots=[data_dir]
        )


def test_a_folder_named_in_odt_plan_roots_may_be_read(
    data_dir: Path, plan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = _outside(tmp_path)
    monkeypatch.setenv("ODT_PLAN_ROOTS", str(tmp_path / "outside"))

    found = import_images(data_dir, PROJECT, table([given]), ["photo"], base_dir=plan)

    assert len(found.created) == 1


def test_a_column_the_data_lacks_is_refused(data_dir: Path, plan: Path) -> None:
    with pytest.raises(IngestError, match="no column 'picture'"):
        import_images(data_dir, PROJECT, table([""]), ["picture"], base_dir=plan)


async def test_imported_images_are_sent_and_leave_with_their_project(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: Servers,
    client: TestClient,
    plan: Path,
) -> None:
    eyes = await servers.add_chat()
    save(plan / "a.png")
    project = repo_projects.create(conn, "photos")
    found = import_images(data_dir, project.id, table(["a.png"]), ["photo"], base_dir=plan)
    dataset = repo_datasets.create_dataset(
        conn, project.id, "photos.csv", list(found.table.columns), 1, found.table.sha256()
    )
    repo_datasets.insert_rows(conn, dataset.id, found.table.rows)
    spec = ColumnSpec(name="said", prompt="Describe it", extra={"images": ["photo"]})
    repo_columns.create_column(conn, project.id, spec.name, 0, spec)
    run = create_run(conn, project.id, models=[EYES])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}
    [body] = calls(eyes)
    file = found.table.rows[0]["photo"]
    assert shown(body) == [data_uri(data_dir, file)]

    assert client.delete(f"/api/projects/{project.id}").status_code in (200, 204)
    assert stored_files(data_dir) == set()
