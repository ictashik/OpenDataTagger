"""The ``odt bench`` command."""

from __future__ import annotations

from cli_helpers import Run

from odt.testing import FakeServer


def test_bench_prints_a_line_for_each_machine_and_json_to_send_back(
    odt: Run, url: str, fake: FakeServer
) -> None:
    assert odt("host", "add", "local", url, "--kind", "ollama").code == 0

    table = odt("bench", "--model", "fake-model", "--cells", 6)

    assert table.code == 0, table.err
    header, line = table.out.splitlines()[1:3]
    assert header.split()[:3] == ["MACHINE", "SLOTS", "OK"]
    assert line.split()[:5] == ["local/local", "1", "6/6", "0%", "0"]

    sent = odt("bench", "--model", "fake-model", "--cells", 6, "--json")

    report = sent.json()
    assert report["model"] == "fake-model" and report["odt"]
    assert report["machines"][0]["ok"] == 6
    assert url not in sent.out and "127.0.0.1" not in sent.out


def test_bench_fails_when_no_machine_can_be_measured(odt: Run, url: str, dead_url: str) -> None:
    assert odt("host", "add", "gone", dead_url, "--kind", "ollama").code == 1
    assert odt("host", "add", "local", url, "--kind", "ollama").code == 0

    found = odt("bench", "--model", "another-model", "--cells", 2)

    assert found.code == 1
    assert "not measured: gone: it has never answered" in found.out
    assert "not measured: local/local: does not have another-model" in found.out
    assert "no machine was measured" in found.err


def test_bench_needs_a_model_and_at_least_one_cell(odt: Run) -> None:
    for argv in (["bench"], ["bench", "--model", "m", "--cells", "0"]):
        try:
            odt(*argv)
        except SystemExit as error:
            assert error.code == 2
        else:
            raise AssertionError(f"{argv} was accepted")
