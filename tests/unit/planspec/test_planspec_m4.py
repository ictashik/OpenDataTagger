"""The M4 keys of PlanSpec (DESIGN §25): references and retrieval, image columns,
image inputs and ``data.images``. Synthetic data only."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from planspec_helpers import Runs, add_machine, column, plan

from odt.db import repo_datasets, repo_fleet, repo_projects, repo_reference, repo_runs
from odt.domain import schedule
from odt.planspec import PlanError, Problem, apply, compile, machines, preview, validate

CHAT = "qwen3:8b"
VISION = "see:7b"
EMBED = "embed:small"
PICTURES = "fake/pictures"


def picture_column(name: str = "card", **image: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": "text",
        "prompt": "A drawing of {note}",
        "image": {"model": PICTURES, **image},
    }


def looking(name: str = "code", **changes: Any) -> dict[str, Any]:
    return column(name=name, retrieval={}, explain=False) | changes


def referring(*files: str, **changes: Any) -> dict[str, Any]:
    """A plan with one column that looks things up in ``files``."""
    base: dict[str, Any] = {
        "references": {"embedding_model": EMBED, "files": list(files or ("./rules.md",))},
        "columns": [looking()],
    }
    return plan(**(base | changes))


def save_picture(path: Path, red: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (red, 20, 30)).save(path, "PNG")


@pytest.fixture
def base(tmp_path: Path) -> Path:
    """The folder of a plan: rules, codes, two pictures and their list."""
    folder = tmp_path / "work"
    folder.mkdir()
    (folder / "rules.md").write_text("Arms break. Legs break too.\n", encoding="utf-8")
    (folder / "codes.csv").write_text("code,term\nS52,arm\nS82,leg\n", encoding="utf-8")
    save_picture(folder / "photos" / "a.png", 1)
    save_picture(folder / "photos" / "b.png", 2)
    (folder / "photos.csv").write_text(
        "note,photo\nfirst,photos/a.png\nsecond,photos/b.png\n", encoding="utf-8"
    )
    return folder


@pytest.fixture
def studio(conn: sqlite3.Connection) -> dict[str, str]:
    """This computer: a model server and an image server. Elsewhere: another of
    each."""
    models = (CHAT, VISION, EMBED)
    return {
        "local": add_machine(conn, "local", "http://127.0.0.1:11434", models=models),
        "easel": add_machine(
            conn, "easel", "http://localhost:7860", kind="sd", models=(PICTURES,)
        ),
        "other": add_machine(conn, "other", "http://gpu.invalid:11434", models=models),
        "farm": add_machine(
            conn, "farm", "http://farm.invalid:7860", kind="sd", models=(PICTURES,)
        ),
    }


def _problems(value: Any, base: Path) -> dict[str, Problem]:
    found = validate(value, base)
    assert all(p.message and p.fix for p in found)
    return {p.pointer: p for p in found}


def _refused(value: Any, conn: sqlite3.Connection, base: Path) -> dict[str, Problem]:
    """What both ``preview`` with a database and ``apply`` say is wrong."""
    shown = preview(value, base, conn)
    with pytest.raises(PlanError) as caught:
        apply(value, conn, base, create_run=Runs())
    assert {p.pointer for p in shown.problems} == {p.pointer for p in caught.value.problems}
    return {p.pointer: p for p in caught.value.problems}


def _files(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


# --- what compiles ------------------------------------------------------------


def test_the_new_keys_compile_to_the_settings_of_the_design() -> None:
    compiled = compile(
        plan(
            columns=[
                picture_column(width=64.0, steps=2, check={"models": [VISION], "prompt": "ok?"}),
                column(name="said", images=["card"]),
                looking("code", retrieval={"top_k": 4.0}),
            ]
        )
    )
    card, said, code = compiled.columns
    assert card.explain is False and str(card.type) == "text"
    assert card.extra == {
        "image": {
            "model": PICTURES,
            "width": 64,
            "steps": 2,
            "check": {"models": [VISION], "prompt": "ok?"},
        }
    }
    assert type(card.extra["image"]["width"]) is int
    assert said.extra == {"images": ["card"]} and said.explain is True
    assert code.extra == {"retrieval": {"top_k": 4}} and type(code.extra["retrieval"]["top_k"]) is int


def test_a_column_that_takes_its_options_from_references_lists_none() -> None:
    [spec] = compile(
        plan(columns=[column(type="category", retrieval={"options_from": "code"})])
    ).columns
    assert spec.options == () and spec.prompt == "Say."


def test_a_plan_of_image_columns_needs_no_run_models() -> None:
    value = plan(columns=[picture_column()], run={"sample": 2})
    run = compile(value).run
    assert run is not None and (run.models, run.sample) == ((), 2)


# --- what is refused ----------------------------------------------------------


def _image(**changes: Any) -> dict[str, Any]:
    return plan(columns=[picture_column() | changes])


CASES: list[tuple[str, dict[str, Any], str]] = [
    ("no image model", _image(image={}), "/columns/0/image"),
    ("an image of type bool", _image(type="bool"), "/columns/0/type"),
    ("an explained image", _image(explain=True), "/columns/0/explain"),
    ("max_words on an image", _image(max_words=3), "/columns/0/max_words"),
    ("think on an image", _image(think="low"), "/columns/0/think"),
    ("quality on an image", _image(quality={"verify": {"by": ["m"]}}), "/columns/0/quality"),
    ("a lookup by an image", _image(retrieval={}), "/columns/0/retrieval"),
    ("an image that sends one", _image(images=["note"]), "/columns/0/images"),
    ("too wide", _image(image={"model": PICTURES, "width": 9000}), "/columns/0/image/width"),
    ("not a format", _image(image={"model": PICTURES, "format": "gif"}), "/columns/0/image/format"),
    ("a token", _image(image={"model": PICTURES, "hf_token": "x"}), "/columns/0/image/hf_token"),
    (
        "a check without a question",
        _image(image={"model": PICTURES, "check": {"models": [VISION]}}),
        "/columns/0/image/check",
    ),
    (
        "a blank check model",
        _image(image={"model": PICTURES, "check": {"models": [" "], "prompt": "ok?"}}),
        "/columns/0/image/check/models",
    ),
    (
        "naming by nothing",
        _image(image={"model": PICTURES, "name_from": "title"}),
        "/columns/0/image/name_from",
    ),
    (
        "naming by itself",
        _image(image={"model": PICTURES, "name_from": "card"}),
        "/columns/0/image/name_from",
    ),
    (
        "a mixed plan without models",
        plan(columns=[picture_column(), column()], run={}),
        "/run",
    ),
    ("sending no image column", plan(columns=[column(images=["note"])]), "/columns/0/images/0"),
    (
        "sending a later image column",
        plan(columns=[column(images=["card"]), picture_column()]),
        "/columns/0/images/0",
    ),
    ("an empty images", plan(columns=[column(images=[])]), "/columns/0/images"),
    ("retrieval of no rows", plan(columns=[looking(retrieval={"top_k": 0})]), "/columns/0/retrieval/top_k"),
    (
        "options_from on text",
        plan(columns=[looking(retrieval={"options_from": "code"})]),
        "/columns/0/retrieval/options_from",
    ),
    (
        "options and options_from",
        plan(columns=[column(type="category", options=["a", "b"], retrieval={"options_from": "c"})]),
        "/columns/0/options",
    ),
    (
        "unsure with options_from",
        plan(columns=[column(type="category", unsure=True, retrieval={"options_from": "c"})]),
        "/columns/0/unsure",
    ),
    (
        "a category with neither",
        plan(columns=[column(type="category", retrieval={"top_k": 2})]),
        "/columns/0",
    ),
    (
        "references without files",
        plan(references={"embedding_model": EMBED, "files": []}),
        "/references/files",
    ),
    ("references nobody reads", plan(references={"embedding_model": EMBED, "files": ["./rules.md"]}), "/references"),
    ("a schedule", plan(run={"models": ["m"], "schedule": {}}), "/run/schedule"),
    (
        "a schedule without an offset",
        plan(run={"models": ["m"], "schedule": {"start_after": "2026-12-24T22:00:00"}}),
        "/run/schedule/start_after",
    ),
    (
        "a schedule that is not a time",
        plan(run={"models": ["m"], "schedule": {"start_after": "tomorrow"}}),
        "/run/schedule/start_after",
    ),
    (
        "a schedule with another key",
        plan(
            run={
                "models": ["m"],
                "schedule": {"start_after": "2026-12-24T22:00:00+00:00", "hours": []},
            }
        ),
        "/run/schedule/hours",
    ),
]


@pytest.mark.parametrize(("value", "where"), [case[1:] for case in CASES], ids=[c[0] for c in CASES])
def test_rejected(value: dict[str, Any], where: str, base: Path) -> None:
    assert where in _problems(value, base)


@pytest.mark.parametrize(
    ("files", "where", "reason"),
    [
        (["./gone.md"], "/references/files/0", "does not exist"),
        (["./photos/a.png"], "/references/files/0", "not a reference file"),
        (["../outside.md"], "/references/files/0", "outside the folders"),
        (["./rules.md", "./link.md"], "/references/files/1", "outside the folders"),
        (["./server.key.md", "./empty.txt"], "/references/files/1", "no text"),
        (["./rules.md", "./more/rules.md"], "/references/files/1", "two files are called"),
        ([".env.txt"], "/references/files/0", "secret"),
    ],
)
def test_a_reference_file_follows_the_path_rules(
    files: list[str], where: str, reason: str, base: Path, tmp_path: Path
) -> None:
    (tmp_path / "outside.md").write_text("Not for plans.\n", encoding="utf-8")
    (base / "link.md").symlink_to(tmp_path / "outside.md")
    (base / "server.key.md").write_text("Words.\n", encoding="utf-8")
    (base / "empty.txt").write_text("", encoding="utf-8")
    (base / ".env.txt").write_text("A=1\n", encoding="utf-8")
    (base / "more").mkdir()
    (base / "more" / "rules.md").write_text("Other rules.\n", encoding="utf-8")

    found = _problems(referring(*files), base)

    assert reason in found[where].message


def test_a_folder_listed_in_odt_plan_roots_may_hold_the_references(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "book.md").write_text("A book.\n", encoding="utf-8")
    value = referring("../shared/book.md")
    assert "/references/files/0" in _problems(value, base)
    monkeypatch.setenv("ODT_PLAN_ROOTS", str(tmp_path / "shared"))
    assert _problems(value, base) == {}


@pytest.mark.parametrize(
    ("given", "reason"),
    [
        ("../outside.png", "outside the folders"),
        ("gone-private-name.png", "does not exist"),
        ("notes-private-name.txt", "not a PNG or JPEG"),
        ("broken-private-name.png", "not a PNG or JPEG"),
    ],
)
def test_a_data_image_outside_the_rules_is_refused_without_quoting_it(
    given: str, reason: str, base: Path, tmp_path: Path
) -> None:
    save_picture(tmp_path / "outside.png")
    (base / "broken-private-name.png").write_text("words", encoding="utf-8")
    value = plan(
        data={"records": [{"photo": "photos/a.png"}, {"photo": given}], "images": ["photo"]}
    )

    found = _problems(value, base)["/data/images"]

    assert found.message.startswith("row 2, column 'photo': ") and reason in found.message
    assert "private-name" not in found.message + found.fix
    assert "outside.png" not in found.message


def test_a_very_long_path_in_the_data_is_not_quoted_either(base: Path) -> None:
    long = "/nowhere/" + "secret-word-" * 40 + ".png"
    value = plan(data={"records": [{"photo": long}], "images": ["photo"]})
    found = _problems(value, base)["/data/images"]
    assert "secret-word" not in found.message + found.fix


def test_data_images_names_columns_of_the_data(base: Path) -> None:
    value = plan(data={"file": "photos.csv", "images": ["photo", "picture"]})
    assert "/data/images/1" in _problems(value, base)
    kept_out = plan(data={"file": "photos.csv", "keep": ["note"], "images": ["photo"]})
    assert "/data/images/0" in _problems(kept_out, base)


def test_a_relative_image_path_can_be_refused(base: Path) -> None:
    value = plan(data={"records": [{"photo": "photos/a.png"}], "images": ["photo"]})
    assert validate(value, base) == []
    [found] = validate(value, base, relative_images=False)
    assert found.pointer == "/data/images" and "relative" in found.message
    absolute = plan(data={"records": [{"photo": str(base / "photos/a.png")}], "images": ["photo"]})
    assert validate(absolute, base, relative_images=False) == []


def test_i4_this_computer_refuses_cloud_models_that_see_rows(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ODT_ALLOW_CLOUD_MODELS", "1")
    check = {"models": ["see:cloud"], "prompt": "ok?"}
    value = referring(
        references={"embedding_model": "embed-cloud", "files": ["./rules.md"]},
        columns=[looking(), picture_column(check=check)],
        run={"models": [CHAT], "machines": "this_computer"},
    )
    found = _problems(value, base)
    assert set(found) == {"/references/embedding_model", "/columns/1/image/check/models/0"}
    value["run"].pop("machines")
    assert _problems(value, base) == {}  # a person allowed them, and nothing says here


def test_an_answer_key_sent_as_a_picture_is_refused(base: Path) -> None:
    value = plan(
        data={"file": "photos.csv", "images": ["photo"]},
        context=["note"],
        columns=[
            column(
                type="category",
                options=["x", "y"],
                images=["photo"],
                quality={"gold": {"source": "agent", "column": "photo"}},
            )
        ],
    )
    assert "is shown" in _problems(value, base)["/columns/0/quality/gold/column"].message


# --- preview ------------------------------------------------------------------


def test_the_preview_shows_what_an_image_column_sends(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    check = {"models": [VISION], "prompt": "Is it a {note}?", "max_attempts": 2}
    value = plan(
        columns=[
            picture_column(num_images=3, check=check),
            column(name="said", images=["card"], context=[]),
        ],
        run={"models": [VISION]},
    )

    shown = preview(value, base, conn)

    assert shown.problems == ()
    card, said = shown.columns
    assert card.messages == ({"role": "user", "content": "A drawing of first"},)
    assert card.schema == {} and "Is it a first?" in card.note and "at most 2" in card.note
    assert "image of 'card'" in said.note
    assert shown.calls == 3 * (2 * (1 + 3) + 1)  # 2 generations, 3 checks each, then the text
    needed = {(n.column, n.role): [c.name for c in n.machines if c.eligible] for n in shown.needs}
    assert needed == {
        ("card", "answer"): ["easel/easel", "farm/farm"],
        ("card", "verdict"): ["local/local", "other/other"],
        ("said", "answer"): ["local/local", "other/other"],
    }


def test_the_preview_shows_a_lookup_and_who_makes_the_vectors(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    value = referring(
        "./rules.md",
        "./codes.csv",
        columns=[
            column(type="category", retrieval={"options_from": "code", "top_k": 2}),
        ],
        run={"models": [CHAT], "machines": "this_computer"},
    )

    shown = preview(value, base, conn)

    assert shown.problems == ()
    [spec] = shown.columns
    assert spec.messages is not None and "Reference data:" in spec.messages[-1]["content"]
    assert spec.schema["properties"]["answer"]["enum"] == ["<code of a passage found>"]
    [vectors] = [n for n in shown.needs if n.role == "embedding"]
    assert vectors.models == (EMBED,)
    assert [c.name for c in vectors.machines if c.eligible] == ["local/local"]
    assert list(repo_projects.list_projects(conn)) == []  # a preview writes nothing


def test_the_preview_does_not_show_a_data_image_path(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    value = plan(
        data={"file": "photos.csv", "images": ["photo"]},
        columns=[column(images=["photo"])],
        run={"models": [VISION]},
    )
    [shown] = preview(value, base, conn).columns
    assert shown.messages is not None
    assert "photos/a.png" not in shown.messages[-1]["content"]
    assert "<a copy of the image file>" in shown.messages[-1]["content"]


# --- machines -----------------------------------------------------------------


def _allowed(conn: sqlite3.Connection, project_id: str) -> set[str]:
    project = repo_projects.get(conn, project_id)
    assert project is not None and project.allowed_machines is not None
    return set(project.allowed_machines)


def test_i4_this_computer_is_the_model_and_image_servers_on_loopback(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    value = plan(columns=[picture_column()], run={"machines": "this_computer"})
    applied = apply(value, conn, base, create_run=Runs())
    assert _allowed(conn, applied.project_id) == {studio["local"], studio["easel"]}
    used = [choice.name for choice in applied.machines if choice.eligible]
    assert used == ["easel/easel"]


@pytest.mark.parametrize(
    ("columns", "server"),
    [
        ([picture_column()], "an image server"),
        ([looking()], "an ollama machine to make vectors"),
    ],
)
def test_i4_a_plan_nothing_here_could_finish_is_refused(
    columns: list[dict[str, Any]], server: str, conn: sqlite3.Connection, base: Path
) -> None:
    """Only a router and an image server elsewhere could do the rest: never
    used for a plan that says this computer."""
    if server.startswith("an image"):
        add_machine(conn, "local", "http://127.0.0.1:11434", models=(CHAT,))
    else:
        add_machine(conn, "easel", "http://127.0.0.1:7860", kind="sd", models=(PICTURES,))
    add_machine(conn, "farm", "http://farm.invalid:7860", kind="sd", models=(PICTURES,))
    add_machine(conn, "via", "http://127.0.0.1:9000", kind="router", models=(CHAT, EMBED))
    value = referring(columns=columns) if "vectors" in server else plan(columns=columns)
    value["run"]["machines"] = "this_computer"

    found = _refused(value, conn, base)

    assert server in found["/run/machines"].message
    assert list(repo_projects.list_projects(conn)) == []


def test_a_named_list_without_an_image_server_is_refused(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    value = plan(columns=[picture_column()], run={"machines": ["local/local"]})
    found = _refused(value, conn, base)["/run/machines"]
    assert "none of the machines named is an image server" in found.message


def test_i4_a_project_without_an_image_server_is_not_widened_for_one(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    text = plan(run={"models": [CHAT], "machines": ["local/local"]})
    applied = apply(text, conn, base, create_run=Runs())
    images = plan(columns=[picture_column()], run={"machines": "this_computer"})

    found = _refused(images, conn, base)

    assert "only a person can widen" in found["/run/machines"].fix
    assert _allowed(conn, applied.project_id) == {studio["local"]}


# --- references ---------------------------------------------------------------


def _attached(conn: sqlite3.Connection, project_id: str) -> dict[str, str]:
    return {f.filename: f.status for f in repo_reference.list_files(conn, project_id)}


def test_submitting_attaches_the_files_once(
    conn: sqlite3.Connection,
    studio: dict[str, str],
    base: Path,
    private_data_dir: Path,
    runs: Runs,
) -> None:
    value = referring("./rules.md", "./codes.csv")
    first = apply(value, conn, base, create_run=runs)
    assert [(r.filename, r.added, r.status) for r in first.references] == [
        ("rules.md", True, "pending"),
        ("codes.csv", True, "pending"),
    ]
    assert first.references[1].passages == 2
    kept = _files(private_data_dir)

    again = apply(value, conn, base, create_run=runs)

    assert (again.run_id, again.existing) == (first.run_id, True)
    assert [r.added for r in again.references] == [False, False]
    assert _files(private_data_dir) == kept and len(kept) == 2
    assert again.warnings == ()


def test_another_file_means_another_run_and_nothing_is_removed(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, runs: Runs
) -> None:
    first = apply(referring("./rules.md"), conn, base, create_run=runs)

    wider = apply(referring("./rules.md", "./codes.csv"), conn, base, create_run=runs)

    assert wider.run_id != first.run_id and not wider.existing
    narrower = apply(referring("./codes.csv"), conn, base, create_run=runs)
    assert narrower.existing and narrower.run_id == wider.run_id
    assert set(_attached(conn, first.project_id)) == {"rules.md", "codes.csv"}
    assert any("'rules.md'" in warning for warning in narrower.warnings)


def test_a_changed_file_is_refused_not_replaced(
    conn: sqlite3.Connection,
    studio: dict[str, str],
    base: Path,
    private_data_dir: Path,
    runs: Runs,
) -> None:
    apply(referring(), conn, base, create_run=runs)
    kept = _files(private_data_dir)
    (base / "rules.md").write_text("Arms never break.\n", encoding="utf-8")

    found = _refused(referring(), conn, base)

    assert "other content" in found["/references/files/0"].message
    assert "odt ref remove" in found["/references/files/0"].fix
    assert _files(private_data_dir) == kept


def test_a_project_has_one_embedding_model(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, runs: Runs
) -> None:
    apply(referring(), conn, base, create_run=runs)
    other = referring(references={"embedding_model": "other-embed", "files": ["./codes.csv"]})
    assert "/references/embedding_model" in _refused(other, conn, base)


def test_a_project_keeps_its_references_for_later_plans(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, runs: Runs
) -> None:
    alone = plan(columns=[looking()])
    assert "/columns/0/retrieval" in _refused(alone, conn, base)
    first = apply(referring(), conn, base, create_run=runs)

    later = apply(alone, conn, base, create_run=runs)

    assert (later.run_id, later.existing) == (first.run_id, True)
    assert later.references == ()


def test_options_from_needs_a_reference_csv_with_that_column(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path
) -> None:
    wanted = column(type="category", retrieval={"options_from": "kode"})
    found = _refused(referring("./codes.csv", columns=[wanted]), conn, base)
    assert "'kode'" in found["/columns/0/retrieval/options_from"].message


def test_a_plan_that_is_not_applied_leaves_no_file(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, private_data_dir: Path
) -> None:
    def failing(*_args: Any, **_kwargs: Any) -> str:
        raise RuntimeError("no run today")

    value = referring(
        data={"file": "photos.csv", "images": ["photo"]},
        columns=[looking(images=["photo"])],
    )

    with pytest.raises(RuntimeError):
        apply(value, conn, base, create_run=failing)

    assert _files(private_data_dir) == []
    assert list(repo_projects.list_projects(conn)) == []


def test_i4_reference_files_are_attached_to_a_project_already_narrowed(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, runs: Runs
) -> None:
    value = referring(run={"models": [CHAT], "machines": "this_computer"})
    applied = apply(value, conn, base, create_run=runs)
    # the engine indexes on the project's machines, so they must hold before it can
    assert _allowed(conn, applied.project_id) == {studio["local"], studio["easel"]}


# --- data images --------------------------------------------------------------


def test_data_images_are_copied_and_the_same_data_is_the_same_dataset(
    conn: sqlite3.Connection,
    studio: dict[str, str],
    base: Path,
    private_data_dir: Path,
    runs: Runs,
) -> None:
    value = plan(
        data={"file": "photos.csv", "images": ["photo"]},
        columns=[column(images=["photo"])],
        run={"models": [VISION]},
    )

    first = apply(value, conn, base, create_run=runs)

    assert first.image_files == 2
    dataset = repo_datasets.current_dataset(conn, first.project_id)
    assert dataset is not None
    stored = [data["photo"] for _, data in repo_datasets.get_rows(conn, dataset.id)]
    assert all(s.startswith(f"files/{first.project_id}/inputs/") for s in stored)
    assert _files(private_data_dir) == sorted(stored)
    assert (private_data_dir / stored[0]).read_bytes() == (base / "photos/a.png").read_bytes()

    again = apply(value, conn, base, create_run=runs)
    assert (again.dataset_id, again.run_id) == (first.dataset_id, first.run_id)
    assert len(repo_runs.list_runs(conn, first.project_id)) == 1

    save_picture(base / "photos" / "a.png", 99)  # the same path, another picture
    changed = apply(value, conn, base, create_run=runs)
    assert changed.dataset_id != first.dataset_id and changed.run_id != first.run_id


# --- schedule ------------------------------------------------------------------------


def test_run_schedule_compiles_to_the_start_time() -> None:
    start = "2030-01-01T00:00:00+00:00"
    value = plan(run={"models": [CHAT], "schedule": {"start_after": start}})
    assert compile(value).run is not None and compile(value).run.start_after == start
    assert compile(plan(run={"models": [CHAT]})).run.start_after is None


def test_a_scheduled_plan_is_another_run_from_an_unscheduled_one(
    conn: sqlite3.Connection, studio: dict[str, str], base: Path, runs: Runs
) -> None:
    start = "2030-01-01T00:00:00+00:00"
    scheduled = plan(run={"models": [CHAT], "schedule": {"start_after": start}})

    first = apply(scheduled, conn, base, create_run=runs)
    assert first.run_id is not None and not first.existing
    assert runs.calls[-1]["start_after"] == start
    stored = repo_runs.get_run(conn, first.run_id)
    assert stored is not None and stored.start_after is not None
    assert datetime.fromisoformat(stored.start_after) == datetime.fromisoformat(start)

    assert apply(scheduled, conn, base, create_run=runs).existing

    # the same instant, written in another offset, is the same run
    same = plan(run={"models": [CHAT], "schedule": {"start_after": "2030-01-01T01:00:00+01:00"}})
    assert apply(same, conn, base, create_run=runs).existing

    # another time is another run, and so is no time at all
    later = plan(run={"models": [CHAT], "schedule": {"start_after": "2030-01-02T00:00:00+00:00"}})
    third = apply(later, conn, base, create_run=runs)
    assert third.run_id != first.run_id and not third.existing
    assert not apply(plan(run={"models": [CHAT]}), conn, base, create_run=runs).existing


def test_the_preview_judges_a_machines_hours_at_the_start_time(
    conn: sqlite3.Connection, base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The machine works 22:00-07:00. The preview of a run starting at 23:00
    counts it; one starting at noon, or with no schedule, does not."""
    noon = datetime(2026, 1, 5, 12, 0).astimezone()
    monkeypatch.setattr(machines, "local_now", lambda: noon)
    machine = add_machine(conn, "local", "http://127.0.0.1:11434", models=(CHAT,))
    repo_fleet.set_hours(
        conn, machine, schedule.encode_hours([schedule.parse_window("22:00-07:00")])
    )

    shown = preview(plan(run={"models": [CHAT]}), base, conn)
    assert shown.problems == ()
    assert [choice.eligible for choice in shown.machines] == [False]
    assert "outside its hours until" in shown.machines[0].reason

    tonight = datetime(2026, 1, 5, 23, 0).astimezone()
    planned = plan(run={"models": [CHAT], "schedule": {"start_after": tonight.isoformat()}})
    shown = preview(planned, base, conn)
    assert shown.problems == ()
    assert [choice.eligible for choice in shown.machines] == [True]

    # a start time that has passed is judged as now
    passed = plan(run={"models": [CHAT], "schedule": {"start_after": noon.isoformat()}})
    shown = preview(passed, base, conn)
    assert shown.problems == ()
    assert [choice.eligible for choice in shown.machines] == [False]
