"""Import the projects of a v1 (``AthensMT``) folder (DESIGN §12).

The folder is only read. ``projects.csv`` names each project's data file and
config file; the config's rows become output columns. Results are not imported.
A project's id is derived from its v1 id, so importing again adds nothing.

One project that cannot be read is reported and skipped; the others go on.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from odt.contracts import ColumnSpec, Condition
from odt.db import repo_columns, repo_datasets, repo_projects
from odt.db.connection import write
from odt.domain.extra import ExtraError, image_of, is_image, without_token
from odt.ingest.csvio import decode_text, parse_delimited
from odt.ingest.errors import IngestError
from odt.ingest.tables import MAX_BYTES, read_table, store_table

#: Namespace of the derived project ids. Changing it would import twice.
_NAMESPACE = uuid.UUID("8d3f4c1e-5b6a-4f0e-9c2d-7a1b0e4d9f35")

#: v1's marker for "no context columns" (``NO_CONTEXT_COLUMNS``).
_NO_CONTEXT = "__NONE__"

#: A config file of its own, uploaded: its size, and how many columns it may make.
CONFIG_MAX_BYTES = 1024 * 1024
CONFIG_MAX_COLUMNS = 100

#: Config fields kept in ``ColumnSpec.extra`` for M4.
_EXTRA_FIELDS = ("ImageParams", "RetrievalConfig", "NodeX", "NodeY")

NOTES = (
    "v1 kept the choice of context columns only in the browser session: imported projects"
    " use all columns. Change it on the project or per column.",
    "Results were not imported, because v1 did not record what produced them. The"
    " _tagged.csv files stay where they are.",
)


@dataclass(frozen=True)
class V1Project:
    """What happened to one row of ``projects.csv``.

    ``status`` is ``imported``, ``existing`` (imported before) or ``skipped``
    (``reason`` says why; nothing of it was written).
    """

    v1_id: str
    name: str
    status: str
    project_id: str | None = None
    reason: str = ""
    rows: int = 0
    columns: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportReport:
    projects: tuple[V1Project, ...]
    notes: tuple[str, ...] = NOTES


def project_id_for(v1_id: str) -> str:
    """The v2 id of the v1 project ``v1_id``."""
    return uuid.uuid5(_NAMESPACE, v1_id).hex


def _read_records(path: Path, max_bytes: int) -> tuple[tuple[str, ...], list[dict[str, str]]]:
    try:
        with path.open("rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError as error:
        raise IngestError(f"cannot read {path}: {error.strerror or error}") from error
    if len(data) > max_bytes:
        raise IngestError(f"{path.name} is larger than the size limit")
    text = decode_text(data)
    if not text.strip().strip('"'):  # pandas writes this for an empty table
        return (), []
    return parse_delimited(text)


def _locate(folder: Path, stored: str) -> Path | None:
    """The file a stored path means: as written (v1 ran from its own folder or
    the one above), else the same place under ``media/`` in the folder given,
    which covers a v1 folder that has been moved."""
    path = Path(stored)
    candidates = [path] if path.is_absolute() else [folder / path, folder.parent / path]
    parts = PurePosixPath(stored.replace("\\", "/")).parts
    if "media" in parts:
        tail = parts[len(parts) - parts[::-1].index("media") :]
        if tail and ".." not in tail:
            candidates.append(folder.joinpath("media", *tail))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _column_spec(record: dict[str, str]) -> ColumnSpec:
    """One config row as v1 read it (``load_config_file``)."""

    def field(name: str) -> str:
        return record.get(name, "").strip()

    condition = None
    if field("ConditionField"):
        condition = Condition(
            field=field("ConditionField"),
            op=field("ConditionOp") or "==",
            value=field("ConditionValue"),
            default=field("DefaultValue") or "N/A",
            # pandas may have written the flag back as a float
            send_context=field("SendContext") in ("1", "1.0"),
        )
    chosen = field("InputColumns")
    context: tuple[str, ...] | None = None
    if chosen == _NO_CONTEXT:
        context = ()
    elif chosen:
        context = tuple(part.strip() for part in chosen.split(",") if part.strip()) or None
    return ColumnSpec(
        name=field("OutputColumn"),
        prompt=field("PromptTemplate"),
        context=context,
        condition=condition,
        extra={
            # v1 kept a model hub token among the image settings; it stays behind (§22).
            name: without_token(field(name)) if name == "ImageParams" else field(name)
            for name in _EXTRA_FIELDS
            if field(name)
        },
    )


def _image_column(spec: ColumnSpec, record: dict[str, str]) -> ColumnSpec:
    """An image column as §22 has it. v1 kept the naming column and the format
    on the project; here they belong to the column."""
    kept = {
        key: record.get(name, "").strip()
        for key, name in (("ImageNaming", "image_naming_column"), ("ImageFormat", "image_format"))
    }
    extra = spec.extra | {key: value for key, value in kept.items() if value}
    return replace(spec, explain=False, extra=extra)


def _image_warning(spec: ColumnSpec) -> str | None:
    """What has to be done before an image column that came over can run."""
    try:
        image = image_of(spec)
    except ExtraError as error:
        return f"output column {spec.name!r}: {error}"
    if image is None or image.model:
        return None
    return (
        f"output column {spec.name!r} names no image model (v1 used the image server's"
        " default): choose one before running it"
    )


def _specs(records: list[dict[str, str]], warnings: list[str]) -> list[ColumnSpec]:
    specs: dict[str, ColumnSpec] = {}
    for record in records:
        spec = _column_spec(record)
        if not spec.name or not spec.prompt:
            continue
        if spec.name in specs:
            warnings.append(f"output column {spec.name!r} is defined twice; the last one is kept")
        specs[spec.name] = spec
    return list(specs.values())


def _read_config(path: Path, max_bytes: int, warnings: list[str]) -> list[ColumnSpec]:
    columns, records = _read_records(path, max_bytes)
    if "OutputColumn" not in columns or "PromptTemplate" not in columns:
        if columns:
            warnings.append("the config file has no output columns that v1 could read")
        return []
    return _specs(records, warnings)


def parse_config(
    data: bytes, *, filename: str = "config.csv", max_bytes: int = CONFIG_MAX_BYTES
) -> tuple[list[ColumnSpec], list[str]]:
    """The output columns of an uploaded v1 config file (CSV, or XLSX as v1 also
    took), and what to warn about. Unlike :func:`read_config`, a file with no
    column in it is an error: the person asked for columns."""
    table = read_table(data, filename=filename, max_bytes=max_bytes)
    warnings: list[str] = []
    specs: list[ColumnSpec] = []
    if "OutputColumn" in table.columns and "PromptTemplate" in table.columns:
        specs = _specs(table.rows, warnings)
    if not specs:
        raise IngestError(
            "the config file has no output columns; it needs the headers"
            " OutputColumn and PromptTemplate"
        )
    if len(specs) > CONFIG_MAX_COLUMNS:
        raise IngestError(f"the config file has more than {CONFIG_MAX_COLUMNS} output columns")
    specs = [_image_column(spec, {}) if is_image(spec) else spec for spec in specs]
    warnings += [found for spec in specs if (found := _image_warning(spec)) is not None]
    return specs, warnings


def read_config(
    path: str | os.PathLike[str], *, max_bytes: int = MAX_BYTES
) -> tuple[list[ColumnSpec], list[str]]:
    """The output columns of a v1 config CSV, and what to warn about."""
    warnings: list[str] = []
    return _read_config(Path(path), max_bytes, warnings), warnings


def _import_one(
    conn: sqlite3.Connection, folder: Path, record: dict[str, str], max_bytes: int
) -> V1Project:
    v1_id = record.get("project_id", "").strip()
    name = record.get("name", "").strip() or v1_id
    if not v1_id:
        return V1Project(v1_id, name, "skipped", reason="the row has no project_id")
    project_id = project_id_for(v1_id)
    existing = V1Project(v1_id, name, "existing", project_id, "imported before")
    if repo_projects.get(conn, project_id) is not None:
        return existing

    stored = record.get("csv_path", "").strip()
    data_path = _locate(folder, stored) if stored else None
    if data_path is None:
        reason = f"data file not found: {stored}" if stored else "it has no data file"
        return V1Project(v1_id, name, "skipped", reason=reason)
    table = read_table(data_path, max_bytes=max_bytes)

    warnings: list[str] = []
    specs: list[ColumnSpec] = []
    config = record.get("config_path", "").strip()
    if config:
        config_path = _locate(folder, config)
        if config_path is None:
            return V1Project(v1_id, name, "skipped", reason=f"config file not found: {config}")
        specs = _read_config(config_path, max_bytes, warnings)

    mode = "image" if record.get("mode", "").strip() == "image" else "text"
    specs = [_image_column(spec, record) if is_image(spec) else spec for spec in specs]
    warnings += [found for spec in specs if (found := _image_warning(spec)) is not None]
    for spec in specs:
        if spec.name in table.columns:
            warnings.append(
                f"output column {spec.name!r} has the name of a data column;"
                f" exports write it as {spec.name + '_2'!r}"
            )

    with write(conn):
        if repo_projects.get(conn, project_id) is not None:
            return existing
        repo_projects.create(conn, name, mode, project_id=project_id)
        dataset: repo_datasets.Dataset = store_table(conn, project_id, table, data_path.name)
        for position, spec in enumerate(specs):
            repo_columns.create_column(conn, project_id, spec.name, position, spec)
    return V1Project(
        v1_id,
        name,
        "imported",
        project_id,
        rows=dataset.row_count,
        columns=tuple(spec.name for spec in specs),
        warnings=tuple(warnings),
    )


def import_v1(
    conn: sqlite3.Connection,
    folder: str | os.PathLike[str],
    *,
    max_bytes: int = MAX_BYTES,
) -> ImportReport:
    """Import every project listed in ``folder/projects.csv``."""
    root = Path(folder).resolve()
    registry = root / "projects.csv"
    if not registry.is_file():
        raise IngestError(f"no projects.csv in {root}: give the path of the AthensMT folder")
    columns, records = _read_records(registry, max_bytes)
    if columns and not {"project_id", "name", "csv_path"} <= set(columns):
        raise IngestError("projects.csv lacks the columns project_id, name and csv_path")
    results: list[V1Project] = []
    for record in records:
        try:
            results.append(_import_one(conn, root, record, max_bytes))
        except (IngestError, OSError, sqlite3.IntegrityError) as error:
            v1_id = record.get("project_id", "").strip()
            name = record.get("name", "").strip() or v1_id
            results.append(V1Project(v1_id, name, "skipped", reason=str(error)))
    return ImportReport(tuple(results))
