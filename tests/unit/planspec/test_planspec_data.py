"""The five sources, the transforms and the path rules (PLANSPEC §2, §5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from planspec_helpers import plan

from odt.planspec import LoadedData, PlanError, load_data, validate


def _load(base: Path, data: dict[str, Any], **kwargs: Any) -> LoadedData:
    return load_data(plan(data=data), base, **kwargs)


def _refused(base: Path, data: dict[str, Any], words: str, **kwargs: Any) -> str:
    with pytest.raises(PlanError) as caught:
        _load(base, data, **kwargs)
    problem = caught.value.problems[0]
    assert words in problem.message
    return problem.pointer


def test_records_become_strings(tmp_path: Path) -> None:
    table = _load(tmp_path, {"records": [{"a": 1, "b": None}, {"b": True, "a": 2.5}]}).table
    assert table.columns == ("a", "b")
    assert table.rows == [{"a": "1", "b": ""}, {"a": "2.5", "b": "true"}]


def test_count_and_lines(tmp_path: Path) -> None:
    assert _load(tmp_path, {"count": 3}).table.rows[2] == {"n": "3"}
    (tmp_path / "x.log").write_bytes(b"one\r\n\r\n  \ntwo\n")
    table = _load(tmp_path, {"lines": {"path": "x.log"}}).table
    assert table.rows == [{"line_no": "1", "line": "one"}, {"line_no": "4", "line": "two"}]


def test_keep_split_window_and_limit_apply_in_that_order(tmp_path: Path) -> None:
    long = " ".join(f"word{n:03d}" for n in range(60))  # 479 characters
    data = {
        "records": [{"doc": long, "drop": "x"}, {"doc": "short", "drop": "y"}],
        "keep": ["doc"],
        "split": {"column": "doc", "max_chars": 200},
        "window": {"column": "part", "group_by": "source_row", "before": 1, "after": 1, "as": "w"},
        "limit": 3,
    }
    table = _load(tmp_path, data).table
    assert table.columns == ("doc", "source_row", "part", "parts", "w")
    assert len(table.rows) == 3
    assert "".join(row["doc"] for row in table.rows) == long
    assert all(len(row["doc"]) <= 200 and row["doc"].endswith(" ") for row in table.rows[:2])
    assert [row["parts"] for row in table.rows] == ["3", "3", "3"]
    assert table.rows[1]["w"] == "[-1] 1\n[+1] 3"


def test_split_overlap_repeats_the_end_of_a_piece(tmp_path: Path) -> None:
    split = {"column": "doc", "max_chars": 200, "overlap": 50}
    table = _load(tmp_path, {"records": [{"doc": "x" * 500}], "split": split}).table
    assert [len(row["doc"]) for row in table.rows] == [200, 200, 200]
    split["overlap"] = 150
    _refused(tmp_path, {"records": [{"doc": "x"}], "split": split}, "overlap")


def test_a_folder_gives_text_files_and_lists_the_rest(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    (root / "sub").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("x")
    (root / ".git" / "HEAD").write_text("x")
    (root / ".env").write_text("A=1")
    (root / "server.pem").write_text("x")
    (root / "id_rsa").write_text("x")
    (root / "picture.png").write_bytes(b"\x89PNG\x00\x01")
    (root / "big.txt").write_text("x" * 101)
    (root / "sub" / "b.txt").write_text("second")
    (root / "a.txt").write_text("first")
    loaded = _load(tmp_path, {"folder": {"path": "docs", "max_file_bytes": 100}})
    assert loaded.table.rows == [
        {"path": "a.txt", "name": "a.txt", "text": "first"},
        {"path": "sub/b.txt", "name": "b.txt", "text": "second"},
    ]
    assert {s.path: s.reason for s in loaded.skipped} == {
        ".env": "hidden",
        ".git/": "hidden",
        "big.txt": "larger than 100 bytes",
        "id_rsa": "looks like a secret",
        "picture.png": "not a text file",
        "server.pem": "looks like a secret",
    }
    only = _load(tmp_path, {"folder": {"path": "docs", "glob": "sub/*.txt"}})
    assert [row["path"] for row in only.table.rows] == ["sub/b.txt"]


def test_a_path_or_a_link_leaving_the_folder_is_refused(tmp_path: Path) -> None:
    base = tmp_path / "work"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.csv").write_text("a\nprivate\n")
    (base / "link.csv").symlink_to(outside / "secret.csv")
    (base / "linked").symlink_to(outside, target_is_directory=True)
    (base / "own").mkdir()
    (base / "own" / "in.txt").write_text("fine")
    (base / "own" / "out.txt").symlink_to(outside / "secret.csv")

    for data in (
        {"file": "../outside/secret.csv"},
        {"file": str(outside / "secret.csv")},
        {"file": "link.csv"},
        {"file": "linked/secret.csv"},
        {"lines": {"path": "link.csv"}},
        {"folder": {"path": "linked"}},
        {"folder": {"path": ".."}},
    ):
        _refused(base, data, "outside the folders")
    _refused(base, {"folder": {"path": "own", "glob": "../*"}}, "leaves the folder")
    loaded = _load(base, {"folder": {"path": "own"}})
    assert [row["path"] for row in loaded.table.rows] == ["in.txt"]
    assert loaded.skipped[0].path == "out.txt"
    assert "outside" in loaded.skipped[0].reason


def test_more_folders_can_be_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base, shared = tmp_path / "work", tmp_path / "shared"
    base.mkdir()
    shared.mkdir()
    (shared / "d.csv").write_text("a\n1\n")
    data = {"file": str(shared / "d.csv")}
    monkeypatch.setenv("ODT_PLAN_ROOTS", str(shared))
    assert _load(base, data).table.rows == [{"a": "1"}]
    # a caller may replace the folders altogether
    _refused(base, data, "outside", roots=[base])


def test_the_data_directory_and_secrets_are_never_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private = tmp_path / "home" / "odt-data"
    private.mkdir(parents=True)
    monkeypatch.setenv("ODT_DATA_DIR", str(private))
    (private / "token").write_text("synthetic")
    (tmp_path / "home" / "beside.txt").write_text("fine")
    _refused(tmp_path, {"lines": {"path": "home/odt-data/token"}}, "data directory")
    _refused(tmp_path, {"folder": {"path": "home/odt-data"}}, "data directory")
    reached = _load(tmp_path, {"folder": {"path": "home"}})
    assert [row["name"] for row in reached.table.rows] == ["beside.txt"]
    assert "data directory" in reached.skipped[0].reason

    (tmp_path / ".env").write_text("A=1")
    (tmp_path / "data.csv").symlink_to(tmp_path / ".env")
    for data in ({"lines": {"path": ".env"}}, {"file": "data.csv"}):
        _refused(tmp_path, data, "secret")


@pytest.mark.parametrize(
    ("data", "words", "where"),
    [
        ({"file": "missing.csv"}, "does not exist", "/data/file"),
        ({"file": "notes.txt"}, "not a data file", "/data/file"),
        ({"file": "twice.csv"}, "more than once", "/data/file"),
        ({"folder": {"path": "twice.csv"}}, "not a folder", "/data/folder/path"),
        ({"lines": {"path": "blank.log"}}, "no rows", "/data"),
        ({"folder": {"path": "empty"}}, "no rows", "/data"),
        ({"lines": {"path": "bin.log"}}, "not a text file", "/data/lines/path"),
    ],
)
def test_data_that_cannot_be_used(
    tmp_path: Path, data: dict[str, Any], words: str, where: str
) -> None:
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "twice.csv").write_text("a,a\n1,2\n")
    (tmp_path / "blank.log").write_text("\n \n")
    (tmp_path / "bin.log").write_bytes(b"a\x00b")
    (tmp_path / "empty").mkdir()
    assert _refused(tmp_path, data, words) == where
    assert [p.pointer for p in validate(plan(data=data), tmp_path)] == [where]
