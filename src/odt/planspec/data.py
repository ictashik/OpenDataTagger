"""The data of a plan (PLANSPEC §2): five sources, then ``keep``, ``split``,
``window`` and ``limit``; and the path rules of §5.

A file is read only when its real path (links followed) is inside an allowed
folder and outside ODT's data directory, which holds the admin token.
"""

from __future__ import annotations

import fnmatch
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from odt.ingest import MAX_BYTES, IngestError, Table, read_table
from odt.ingest.csvio import decode_text
from odt.ingest.tables import table_from_objects
from odt.planspec.problems import PathRefused, fail, pointer

#: ``folder.max_file_bytes`` when the plan does not say: the schema's maximum.
MAX_FILE_BYTES = 1_000_000
MAX_ROWS = 1_000_000

_FILE_SUFFIXES = (".csv", ".tsv", ".jsonl", ".xlsx")
#: Never read, by any source.
_SECRET_NAMES = (".env*", "*.pem", "*.key", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*")
#: ``folder`` also skips every ``id_*`` (§5).
_FOLDER_SECRET_NAMES = (*_SECRET_NAMES, "id_*")


@dataclass(frozen=True)
class SkippedFile:
    path: str
    reason: str


@dataclass(frozen=True)
class LoadedData:
    table: Table
    skipped: tuple[SkippedFile, ...]
    label: str  # the dataset's filename: a label, never a path


def data_dir() -> Path:
    """``$ODT_DATA_DIR`` or ``~/.odt`` (DESIGN §15)."""
    return Path(os.environ.get("ODT_DATA_DIR") or Path.home() / ".odt").expanduser().resolve()


def plan_roots(base_dir: str | os.PathLike[str]) -> tuple[Path, ...]:
    """The folders a plan based at ``base_dir`` may read: it, and those listed
    in ``ODT_PLAN_ROOTS``."""
    listed = os.environ.get("ODT_PLAN_ROOTS", "").split(os.pathsep)
    return (Path(base_dir), *(Path(item).expanduser() for item in listed if item))


def _is_within(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or inside it, by identity rather than by
    spelling: a case-insensitive disk must not open a way round."""
    try:
        return any(os.path.samefile(part, folder) for part in (path, *path.parents))
    except OSError:
        return path == folder or path.is_relative_to(folder)


def _is_secret(name: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in patterns)


class _Files:
    """Path resolution for one plan."""

    def __init__(self, base_dir: Path, roots: Sequence[Path]) -> None:
        self.base = base_dir.resolve()
        self.roots = tuple(root.resolve() for root in roots)
        self.private = data_dir()

    def refusal(self, real: Path) -> str:
        """Why the resolved path ``real`` may not be read, or ""."""
        if not any(real == root or real.is_relative_to(root) for root in self.roots):
            return "it leads outside the folders a plan may read"
        if self.private.exists() and _is_within(real, self.private):
            return "it is inside ODT's data directory"
        return ""

    def resolve(self, given: str, at: str) -> Path:
        try:
            path = Path(given).expanduser()
            real = (path if path.is_absolute() else self.base / path).resolve()
            exists = real.exists()
        except (OSError, ValueError, RuntimeError) as error:
            raise PathRefused(at, given, "is not a usable path", "give a file path") from error
        refused = self.refusal(real)
        if refused:
            raise PathRefused(
                at,
                given,
                f"may not be read: {refused}",
                "keep the data beside the plan, or list its folder in ODT_PLAN_ROOTS",
            )
        if not exists:
            raise PathRefused(
                at, given, "does not exist", "check the path; it is relative to the plan"
            )
        return real

    def file(self, given: str, at: str) -> Path:
        real = self.resolve(given, at)
        if _is_secret(real.name, _SECRET_NAMES) or _is_secret(Path(given).name, _SECRET_NAMES):
            raise PathRefused(at, given, "looks like a secret and is not read", "name a data file")
        if not real.is_file():
            raise PathRefused(at, given, "is not a file", "give the path of a file")
        return real


def checked_file(
    given: str, base_dir: str | os.PathLike[str], roots: Sequence[Path], *, at: str = ""
) -> Path:
    """The real path of a file that may be read under ``roots``, by the rules of
    the data sources; raises ``PlanError``."""
    return _Files(Path(base_dir), roots).file(given, at)


def path_refusal(real: Path, roots: Sequence[Path]) -> str:
    """Why the resolved path ``real`` may not be read or written under
    ``roots``, or "". It need not exist."""
    return _Files(Path(), roots).refusal(real)


def _is_binary(data: bytes) -> bool:
    if b"\x00" in data:
        return True
    controls = sum(1 for byte in data[:65536] if byte < 32 and byte not in (9, 10, 12, 13, 27))
    return controls > len(data[:65536]) // 10


def _file_source(files: _Files, given: str) -> LoadedData:
    at = pointer("data", "file")
    if Path(given).suffix.lower() not in _FILE_SUFFIXES:
        raise fail(at, f"{given!r} is not a data file", f"use one of {', '.join(_FILE_SUFFIXES)}")
    path = files.file(given, at)
    try:
        table = read_table(path, filename=Path(given).name)
    except IngestError as error:
        raise fail(at, str(error), "fix the file, or convert it to UTF-8 CSV") from error
    return LoadedData(table, (), Path(given).name)


def _lines_source(files: _Files, given: str) -> LoadedData:
    at = pointer("data", "lines", "path")
    path = files.file(given, at)
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except OSError as error:
        raise fail(at, f"{given!r} cannot be read", "check the file's permissions") from error
    if len(data) > MAX_BYTES:
        raise fail(at, f"{given!r} is larger than 50 MB", "cut the file into parts")
    if _is_binary(data):
        raise fail(at, f"{given!r} is not a text file", "name a text file")
    rows = [
        {"line_no": str(number), "line": line.rstrip("\r")}
        for number, line in enumerate(decode_text(data).split("\n"), start=1)
        if line.strip()
    ]
    return LoadedData(Table(("line_no", "line"), rows), (), path.name)


def _folder_source(files: _Files, spec: Mapping[str, Any]) -> LoadedData:
    at = pointer("data", "folder", "path")
    root = files.resolve(spec["path"], at)
    if not root.is_dir():
        raise fail(at, f"{spec['path']!r} is not a folder", "give the path of a folder")
    pattern = spec.get("glob", "**/*")
    bad_glob = pointer("data", "folder", "glob")
    if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
        raise fail(bad_glob, "the pattern leaves the folder", 'use one such as "**/*.py"')
    try:
        # a set: a pattern with two "**" can name a file twice
        found = sorted(set(root.glob(pattern)), key=lambda item: item.as_posix())
    except (ValueError, NotImplementedError, OSError) as error:
        raise fail(bad_glob, f"not a usable pattern: {error}", 'use one such as "**/*.py"') from error

    limit = int(spec.get("max_file_bytes", MAX_FILE_BYTES))
    rows: list[dict[str, str]] = []
    skipped: list[SkippedFile] = []
    hidden: set[str] = set()
    total = 0
    for path in found:
        try:
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            parts = relative.parts
            dot = next((i for i, part in enumerate(parts) if part.startswith(".")), None)
            if dot is not None:
                # one line for a hidden folder, not one for each file in it
                name = "/".join(parts[: dot + 1]) + ("/" if dot + 1 < len(parts) else "")
                if name not in hidden:
                    hidden.add(name)
                    skipped.append(SkippedFile(name, "hidden"))
                continue
            shown = relative.as_posix()
            shown.encode("utf-8")
            real = path.resolve()
            refused = files.refusal(real)
            if refused:
                skipped.append(SkippedFile(shown, refused))
                continue
            if _is_secret(path.name, _FOLDER_SECRET_NAMES) or _is_secret(
                real.name, _FOLDER_SECRET_NAMES
            ):
                skipped.append(SkippedFile(shown, "looks like a secret"))
                continue
            with real.open("rb") as handle:
                data = handle.read(limit + 1)
        except UnicodeEncodeError:
            skipped.append(SkippedFile(repr(path.name), "its name is not text"))
            continue
        except OSError:
            skipped.append(SkippedFile(path.name, "cannot be read"))
            continue
        if len(data) > limit:
            skipped.append(SkippedFile(shown, f"larger than {limit} bytes"))
        elif _is_binary(data):
            skipped.append(SkippedFile(shown, "not a text file"))
        else:
            total += len(data)
            if total > MAX_BYTES:
                raise fail(
                    at, "the folder holds more than 50 MB of text", "narrow glob or max_file_bytes"
                )
            rows.append({"path": shown, "name": path.name, "text": decode_text(data)})
    return LoadedData(Table(("path", "name", "text"), rows), tuple(skipped), root.name)


def _require(table: Table, name: str, at: str) -> None:
    if name not in table.columns:
        raise fail(at, f"there is no column {name!r}", f"use one of {', '.join(table.columns)}")


def _keep(table: Table, names: Sequence[str]) -> Table:
    for index, name in enumerate(names):
        _require(table, name, pointer("data", "keep", index))
    kept = tuple(column for column in table.columns if column in set(names))
    if not kept:
        raise fail(pointer("data", "keep"), "no column is kept", "list the columns to keep")
    return Table(kept, [{name: row[name] for name in kept} for row in table.rows])


def _pieces(text: str, size: int, overlap: int) -> list[str]:
    """``text`` in pieces of at most ``size`` characters, cut at the last line
    or word break in the second half of a piece when there is one."""
    pieces = []
    start = 0
    while len(text) - start > size:
        end = start + size
        for mark in ("\n\n", "\n", " "):
            found = text.rfind(mark, start + size // 2, end)
            if found >= 0:
                end = found + len(mark)
                break
        pieces.append(text[start:end])
        start = max(end - overlap, start + 1)
    pieces.append(text[start:])
    return pieces


def _split(table: Table, spec: Mapping[str, Any]) -> Table:
    column, size = spec["column"], int(spec["max_chars"])
    overlap = int(spec.get("overlap", 0))
    _require(table, column, pointer("data", "split", "column"))
    if overlap >= size // 2:
        raise fail(
            pointer("data", "split", "overlap"),
            "the overlap is half the piece or more",
            "use an overlap smaller than half of max_chars",
        )
    added = ("source_row", "part", "parts")
    taken = [name for name in added if name in table.columns]
    if taken:
        raise fail(
            pointer("data", "split"),
            f"split adds columns the data already has: {', '.join(taken)}",
            "drop them with keep",
        )
    rows: list[dict[str, str]] = []
    for number, row in enumerate(table.rows, start=1):
        pieces = _pieces(row[column], size, overlap)
        for part, piece in enumerate(pieces, start=1):
            rows.append(
                row
                | {
                    column: piece,
                    "source_row": str(number),
                    "part": str(part),
                    "parts": str(len(pieces)),
                }
            )
        if len(rows) > MAX_ROWS:
            raise fail(pointer("data", "split"), "too many rows", "raise max_chars or use less data")
    return Table((*table.columns, *added), rows)


def _as_number(text: str) -> float | None:
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _window(table: Table, spec: Mapping[str, Any]) -> Table:
    column, name = spec["column"], spec["as"]
    group_by, order_by = spec.get("group_by"), spec.get("order_by")
    before, after = int(spec.get("before", 0)), int(spec.get("after", 0))
    for key, wanted in (("column", column), ("group_by", group_by), ("order_by", order_by)):
        if wanted is not None:
            _require(table, wanted, pointer("data", "window", key))
    if not name or name in table.columns:
        raise fail(
            pointer("data", "window", "as"), f"{name!r} is not a new column name", "pick another"
        )
    groups: dict[str, list[int]] = {}
    for index, row in enumerate(table.rows):
        groups.setdefault(row[group_by] if group_by is not None else "", []).append(index)
    if order_by is not None:
        numbers = [_as_number(row[order_by]) for row in table.rows]
        numeric = all(number is not None for number in numbers)

        def rank(index: int) -> tuple[float, str]:
            if numeric:
                return (numbers[index] or 0.0, "")
            return (0.0, table.rows[index][order_by])

        for members in groups.values():
            members.sort(key=rank)

    values = [""] * len(table.rows)
    for members in groups.values():
        lines = [" ".join(table.rows[index][column].splitlines()) for index in members]
        for place, index in enumerate(members):
            earlier = range(max(0, place - before), place)
            later = range(place + 1, min(len(members), place + 1 + after))
            values[index] = "\n".join(
                [f"[{other - place}] {lines[other]}" for other in earlier]
                + [f"[+{other - place}] {lines[other]}" for other in later]
            )
    rows = [row | {name: value} for row, value in zip(table.rows, values, strict=True)]
    return Table((*table.columns, name), rows)


def load_data(
    plan: Mapping[str, Any],
    base_dir: str | os.PathLike[str],
    *,
    roots: Sequence[Path] | None = None,
) -> LoadedData:
    """The rows of a schema-valid plan.

    Relative paths start at ``base_dir``. ``roots`` are the folders that may be
    read: by default :func:`plan_roots`; the MCP server passes its own. Raises
    ``PlanError``.
    """
    data = plan["data"]
    files = _Files(Path(base_dir), plan_roots(base_dir) if roots is None else roots)
    if "records" in data:
        try:
            loaded = LoadedData(table_from_objects(data["records"]), (), "records")
        except IngestError as error:
            raise fail(pointer("data", "records"), str(error), "name every value") from error
    elif "file" in data:
        loaded = _file_source(files, data["file"])
    elif "folder" in data:
        loaded = _folder_source(files, data["folder"])
    elif "lines" in data:
        loaded = _lines_source(files, data["lines"]["path"])
    else:
        rows = [{"n": str(number)} for number in range(1, int(data["count"]) + 1)]
        loaded = LoadedData(Table(("n",), rows), (), "count")

    table = loaded.table
    if "keep" in data:
        table = _keep(table, data["keep"])
    if "split" in data:
        table = _split(table, data["split"])
    if "window" in data:
        table = _window(table, data["window"])
    if "limit" in data:
        table = Table(table.columns, table.rows[: int(data["limit"])])
    if not table.rows:
        extra = f" ({len(loaded.skipped)} files were skipped)" if loaded.skipped else ""
        raise fail(pointer("data"), f"there are no rows{extra}", "point the plan at some data")
    return LoadedData(table, loaded.skipped, loaded.label)
