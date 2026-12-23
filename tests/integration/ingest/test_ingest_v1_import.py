"""Importing a v1 folder (T16, DESIGN §12). Synthetic data only."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from odt.contracts import ColumnSpec, Condition
from odt.db import repo_columns, repo_datasets, repo_projects, repo_runs
from odt.domain.extra import image_of
from odt.ingest import ImportReport, IngestError, V1Project, import_v1

REVIEWS = "11111111-1111-4111-8111-111111111111"


def _by_name(report: ImportReport) -> dict[str, V1Project]:
    return {project.name: project for project in report.projects}


def _specs(conn: sqlite3.Connection, project_id: str) -> list[ColumnSpec]:
    specs = []
    for column in repo_columns.list_columns(conn, project_id):
        version = repo_columns.latest_version(conn, column.id)
        assert version is not None
        specs.append(version.spec)
    return specs


def _snapshot(folder: Path) -> dict[str, str]:
    return {
        str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_conditions_and_input_columns_become_the_right_column_specs(
    conn: sqlite3.Connection, v1_fixture: Path
) -> None:
    project = _by_name(import_v1(conn, v1_fixture))["toy reviews"]
    assert (project.status, project.rows) == ("imported", 3)
    assert project.project_id is not None
    sentiment, complaint, follow_up = _specs(conn, project.project_id)

    assert sentiment == ColumnSpec(
        name="sentiment",
        prompt="What is the mood of {review}?",
        context=("review", "stars"),
        extra={"NodeX": "120", "NodeY": "40"},
    )
    assert complaint == ColumnSpec(
        name="complaint",
        prompt="What is wrong?",
        context=None,
        condition=Condition("sentiment", "==", "negative", "none", send_context=True),
    )
    assert follow_up.context == ()
    assert follow_up.condition == Condition("stars", "!=", "5", "N/A", send_context=False)
    assert follow_up.extra == {"RetrievalConfig": '{"enabled": true, "top_k": 2}'}

    dataset = repo_datasets.current_dataset(conn, project.project_id)
    assert dataset is not None and dataset.filename == "reviews.csv"
    rows = [row for _idx, row in repo_datasets.get_rows(conn, dataset.id)]
    assert rows[0]["id"] == "001"
    assert rows[1]["review"] == "Stopped working after a day.\nVery disappointed."
    assert rows[2]["review"] == ""
    stored = repo_projects.get(conn, project.project_id)
    assert stored is not None and stored.context_columns is None


def test_moved_and_lost_paths_and_image_projects(
    conn: sqlite3.Connection, v1_fixture: Path
) -> None:
    report = import_v1(conn, v1_fixture)
    projects = _by_name(report)
    assert projects["moved project"].status == "imported", "found under the folder's media/"
    assert projects["moved project"].columns == ()
    assert projects["lost project"].status == "skipped"
    assert "data file not found" in projects["lost project"].reason
    pictures = projects["toy pictures"]
    assert pictures.project_id is not None
    stored = repo_projects.get(conn, pictures.project_id)
    assert stored is not None and stored.mode == "image"
    [picture] = _specs(conn, pictures.project_id)
    assert picture.extra == {
        "ImageParams": '{"width": 512}',
        "ImageNaming": "subject",  # v1 kept these two on the project
        "ImageFormat": "png",
    }
    assert picture.explain is False  # §22
    settings = image_of(picture)
    assert settings is not None
    assert (settings.width, settings.name_from, settings.format) == (512, "subject", "png")
    assert any("image" in warning for warning in pictures.warnings)
    assert len(repo_projects.list_projects(conn)) == 3
    assert "context" in report.notes[0] and "Results were not imported" in report.notes[1]
    assert not any(repo_runs.list_runs(conn, p.id) for p in repo_projects.list_projects(conn))


def test_importing_twice_creates_no_duplicates_even_after_a_rename(
    conn: sqlite3.Connection, v1_fixture: Path
) -> None:
    first = import_v1(conn, v1_fixture)
    project_id = _by_name(first)["toy reviews"].project_id
    assert project_id is not None
    repo_projects.update(conn, project_id, name="renamed here")
    second = import_v1(conn, v1_fixture)
    assert [p.status for p in second.projects] == ["existing", "existing", "skipped", "existing"]
    assert len(repo_projects.list_projects(conn)) == 3
    assert len(repo_datasets.list_datasets(conn, project_id)) == 1
    assert len(repo_columns.list_columns(conn, project_id, include_archived=True)) == 3


def test_the_v1_folder_is_only_read(
    conn: sqlite3.Connection, v1_fixture: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "AthensMT"
    shutil.copytree(v1_fixture, folder)
    before = _snapshot(folder)
    import_v1(conn, folder)
    assert _snapshot(folder) == before


def test_one_bad_project_does_not_stop_the_others(
    conn: sqlite3.Connection, v1_fixture: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "AthensMT"
    shutil.copytree(v1_fixture, folder)
    (folder / "media" / REVIEWS / "reviews.csv").write_text("a,a\n1,2\n")
    projects = _by_name(import_v1(conn, folder))
    assert projects["toy reviews"].status == "skipped"
    assert "more than once" in projects["toy reviews"].reason
    assert projects["moved project"].status == "imported"


def test_a_project_with_a_lost_config_is_left_for_later(
    conn: sqlite3.Connection, v1_fixture: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "AthensMT"
    shutil.copytree(v1_fixture, folder)
    config = folder / "media" / REVIEWS / "reviews_config.csv"
    kept = config.read_bytes()
    config.unlink()
    assert _by_name(import_v1(conn, folder))["toy reviews"].status == "skipped"
    config.write_bytes(kept)
    assert _by_name(import_v1(conn, folder))["toy reviews"].status == "imported"


def test_odd_configs_import_what_v1_could_run(conn: sqlite3.Connection, tmp_path: Path) -> None:
    (tmp_path / "projects.csv").write_text(
        "project_id,name,csv_path,config_path\n"
        "one,empty config,data.csv,empty.csv\n"
        "two,doubled,data.csv,doubled.csv\n"
    )
    (tmp_path / "data.csv").write_text("label\nx\n")
    (tmp_path / "empty.csv").write_text('""\n')
    (tmp_path / "doubled.csv").write_text(
        "OutputColumn,PromptTemplate\nlabel,first\n,no name\nnameless,\nlabel,second\n"
    )
    projects = _by_name(import_v1(conn, tmp_path))
    assert projects["empty config"].columns == ()
    doubled = projects["doubled"]
    assert doubled.project_id is not None
    assert [s.prompt for s in _specs(conn, doubled.project_id)] == ["second"]
    assert len(doubled.warnings) == 2  # defined twice; same name as a data column


def test_a_folder_that_is_not_v1(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="no projects.csv"):
        import_v1(conn, tmp_path)
    (tmp_path / "projects.csv").write_text("a,b\n1,2\n")
    with pytest.raises(IngestError, match="project_id"):
        import_v1(conn, tmp_path)
    (tmp_path / "projects.csv").write_text("\n")
    assert import_v1(conn, tmp_path).projects == ()
