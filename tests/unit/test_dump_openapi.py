"""scripts/dump_openapi.py: the source of the web app's API types (T21)."""

import importlib.util
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dump_openapi.py"

APP = """
import os
from pathlib import Path
from fastapi import FastAPI

def create_app() -> FastAPI:
    Path(os.environ["ODT_DATA_DIR"], "touched").write_text("x")
    app = FastAPI()

    @app.get("/api/status")
    def status() -> dict[str, int]:
        return {}

    return app
"""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dump_openapi", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script() -> ModuleType:
    return load_script()


@pytest.fixture
def make_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """A throwaway package standing in for odt.api."""
    monkeypatch.syspath_prepend(str(tmp_path))
    created: list[str] = []

    def make(name: str, **modules: str) -> str:
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
        for module, source in modules.items():
            (tmp_path / name / f"{module}.py").write_text(source)
        created.append(name)
        return name

    yield make
    for loaded in [m for m in sys.modules if m.split(".")[0] in created]:
        del sys.modules[loaded]


def test_no_document_before_the_api_has_modules(script, make_package):
    assert script.load_document(make_package("api_empty")) is None


def test_document_comes_from_create_app(script, make_package, monkeypatch, tmp_path):
    monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path))
    document = script.load_document(make_package("api_ready", app=APP))
    assert list(document["paths"]) == ["/api/status"]


@pytest.mark.parametrize(
    ("name", "modules"),
    [("api_no_app", {"routes_runs": ""}), ("api_no_factory", {"app": "app = None"})],
)
def test_api_without_the_factory_is_an_error(script, make_package, name, modules):
    with pytest.raises(script.ContractError):
        script.load_document(make_package(name, **modules))


def test_main_writes_the_file_and_leaves_the_data_directory_alone(
    script, make_package, monkeypatch, tmp_path
):
    real_data = tmp_path / "data"
    real_data.mkdir()
    monkeypatch.setenv("ODT_DATA_DIR", str(real_data))
    load = script.load_document
    package = make_package("api_main", app=APP)
    monkeypatch.setattr(script, "load_document", lambda: load(package))

    output = tmp_path / "openapi.json"
    assert script.main([str(output)]) == 0

    assert "/api/status" in json.loads(output.read_text())["paths"]
    assert list(real_data.iterdir()) == []
    assert os.environ["ODT_DATA_DIR"] == str(real_data)


def test_main_writes_an_empty_document_while_there_are_no_routes(script, monkeypatch, tmp_path):
    monkeypatch.setattr(script, "load_document", lambda: None)
    output = tmp_path / "openapi.json"
    assert script.main([str(output)]) == 0
    assert json.loads(output.read_text())["paths"] == {}
