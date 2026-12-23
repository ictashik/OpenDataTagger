"""``odt run --column`` (issue #91). Loopback only, synthetic data."""

from __future__ import annotations

from pathlib import Path

from cli_helpers import Result, Run

CONFIG = (
    "OutputColumn,PromptTemplate,InputColumns\n"
    "mood,Say the mood of the note,note\n"
    "topic,Say the topic of the note,note\n"
    "advice,Advise on the {mood},mood\n"
)


def _ok(result: Result) -> Result:
    assert result.code == 0, result.err or result.out
    return result


def _project(odt: Run, url: str, data: Path, tmp_path: Path) -> None:
    config = tmp_path / "columns.csv"
    config.write_text(CONFIG, encoding="utf-8")
    _ok(odt("host", "add", "local", url, "--kind", "ollama"))
    _ok(odt("project", "create", "notes", "--data", data, "--config", config))


def test_run_takes_the_columns_named_and_those_they_need(
    odt: Run, url: str, files: tuple[Path, Path], tmp_path: Path
) -> None:
    _project(odt, url, files[0], tmp_path)

    one = _ok(odt("run", "notes", "--model", "fake-model", "--column", "topic"))
    assert "3 rows x 1 column = 3 cells" in one.out
    assert "Added" not in one.out

    two = _ok(odt("run", "notes", "--model", "fake-model", "--column", "advice"))
    assert "3 rows x 2 columns = 6 cells" in two.out
    assert "Added mood: needed by advice." in two.out
    assert two.out.index("Added mood") < two.out.index("Created run 2")

    every = _ok(odt("run", "notes", "--model", "fake-model"))
    assert "3 rows x 3 columns = 9 cells" in every.out

    totals = {s["number"]: s["counts"]["total"] for s in _ok(odt("status", "--json")).json()}
    assert totals == {1: 3, 2: 6, 3: 9}


def test_run_refuses_a_column_the_project_does_not_have(
    odt: Run, url: str, files: tuple[Path, Path], tmp_path: Path
) -> None:
    _project(odt, url, files[0], tmp_path)
    refused = odt("run", "notes", "--model", "fake-model", "--column", "nothing")
    assert refused.code == 1
    assert "has no column 'nothing'; its columns are: mood, topic, advice" in refused.err
    assert _ok(odt("status", "--json")).json() == []
