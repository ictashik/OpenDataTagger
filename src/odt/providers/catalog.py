"""The models of a host (T47): what it has, what can be added, pulling and
deleting on an ``ollama`` host, downloading through an ``sd`` host, and what the
machine behind a host can hold and is doing.

Every function that talks to a host takes the stored address of one configured
host and contacts that address only: no proxy is taken from the environment and
a redirect is not followed. A model name that would send a host to another
registry is refused by :func:`ollama_name_problem`.

A download token is put in the body of one request to an image server. Nothing
here keeps it, logs it, or puts a reply that might repeat it into an error.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

import httpx

from odt.config import cloud_models_allowed, is_cloud_model
from odt.contracts import Outcome, ProviderError
from odt.providers._http import (
    CONNECT_TIMEOUT_S,
    PROBE_TIMEOUT_S,
    check_response,
    client_timeout,
    outcome_for_status,
    send,
    ssl_context,
    truncate,
)

ModelKind = Literal["chat", "embedding", "image", "lora"]
Fit = Literal["gpu", "slow", "no"]
DownloadKind = Literal["model", "lora"]
JobState = Literal["queued", "downloading", "complete", "error"]

#: How long a pull may be silent before it is given up. Ollama says nothing
#: while it verifies a large file.
PULL_STALL_S = 300.0

#: A pull is many layers, never this many.
_MAX_LAYERS = 1000
_MAX_LISTED = 1000
_LOG_LINES = 20

#: The registries a model name may point an Ollama server at. Any other address
#: in a name would have it fetch from a host nobody configured.
REGISTRIES = ("registry.ollama.ai", "hf.co", "huggingface.co")
NAME_LIMIT = 200
_PART = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_TOKEN = re.compile(r"\b(?:hf_|api_org_)[A-Za-z0-9]{8,}")


# --- what the screens show ----------------------------------------------------


@dataclass(frozen=True)
class HostModel:
    name: str
    """The tag or repository id a column or a pull names."""
    kind: ModelKind
    installed: bool
    label: str
    size_bytes: int | None = None
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    min_memory_mb: int | None = None
    fit: Fit | None = None
    gated: bool = False
    notes: str | None = None
    blocked: str | None = None
    """Why ODT sends this model nothing, if it does not."""


@dataclass(frozen=True)
class System:
    """What a machine can hold. None means nobody can say."""

    source: Literal["this computer", "image server"]
    backend: str | None = None
    device: str | None = None
    vram_total_mb: int | None = None
    vram_free_mb: int | None = None
    ram_mb: int | None = None
    disk_total_bytes: int | None = None
    disk_free_bytes: int | None = None
    torch: str | None = None
    diffusers: str | None = None
    warning: str | None = None


@dataclass(frozen=True)
class Download:
    """Where an image server's download stands."""

    state: JobState
    message: str
    bytes_done: int | None = None
    bytes_total: int | None = None
    percent: float | None = None
    bytes_per_second: float | None = None
    eta_seconds: int | None = None


@dataclass(frozen=True)
class Gpu:
    backend: str | None
    device: str | None
    utilization_percent: float | None
    vram_used_mb: int | None
    vram_total_mb: int | None
    temperature_c: float | None


@dataclass(frozen=True)
class Activity:
    """What an image server is doing and how loaded its machine is."""

    loaded_model: str | None
    state: str
    detail: str
    log: tuple[str, ...]
    cpu_percent: float | None
    ram_used_mb: int | None
    ram_total_mb: int | None
    gpu: Gpu | None


# --- names --------------------------------------------------------------------


def ollama_name_problem(name: str) -> str | None:
    """Why ``name`` cannot be pulled or deleted, or None when it can."""
    repository, colon, tag = name.rpartition(":")
    if not colon or "/" in tag:
        repository, tag = name, ""
    parts = repository.split("/")
    if (
        len(name) > NAME_LIMIT
        or len(parts) > 3
        or not all(re.fullmatch(_PART, part) for part in parts)
        or (colon and not re.fullmatch(_PART, name.rpartition(":")[2]))
    ):
        return "that is not a model name, such as llama3.2:3b"
    if len(parts) == 3 and parts[0].lower() not in REGISTRIES:
        return f"a name may point only at these registries: {', '.join(REGISTRIES)}"
    return None


def repository_problem(name: str) -> str | None:
    """Why ``name`` is not a repository an image server can download."""
    parts = name.split("/")
    if (
        len(name) > NAME_LIMIT
        or len(parts) > 2
        or ".." in name
        or not all(re.fullmatch(_PART, part) for part in parts)
    ):
        return "that is not a repository id, such as organisation/model"
    return None


def canonical(tag: str) -> str:
    """A tag as Ollama lists it: ``name`` is ``name:latest``."""
    return tag if ":" in tag.rsplit("/", 1)[-1] else f"{tag}:latest"


def blocked_reason(name: str, *, remote: bool = False) -> str | None:
    if is_cloud_model(name):
        if cloud_models_allowed():
            return None
        return "Runs in Ollama's cloud: ODT sends it nothing."
    if remote:
        return "Served from elsewhere: ODT sends it nothing."
    return None


def redact(text: str) -> str:
    """``text`` without anything shaped like a model hub token."""
    return _TOKEN.sub("[token]", text)


# --- this computer ------------------------------------------------------------


def ollama_models_dir() -> Path:
    """Where Ollama on this computer keeps models, by the variable it reads."""
    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def this_computer() -> System:
    """The memory and the free disk space of the computer ODT runs on. It is
    only the Ollama server's when the server is on this computer too."""
    ram = _ram_mb()
    disk = _disk(ollama_models_dir())
    found = System(
        source="this computer",
        backend="cpu",
        ram_mb=ram,
        disk_total_bytes=disk[0] if disk else None,
        disk_free_bytes=disk[1] if disk else None,
    )
    if sys.platform == "darwin" and platform.machine() == "arm64":
        # Unified memory: what the computer has, its GPU has.
        return replace(found, backend="mps", device="Apple Silicon", vram_total_mb=ram)
    gpu = _nvidia()
    if gpu is None:
        return found
    name, total, free = gpu
    return replace(found, backend="cuda", device=name, vram_total_mb=total, vram_free_mb=free)


def _ram_mb() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1024 * 1024)
    except (AttributeError, ValueError, OSError):
        return None


def _disk(folder: Path) -> tuple[int, int] | None:
    """``(total, free)`` bytes of the disk that holds, or would hold, ``folder``."""
    for place in (folder, *folder.parents):
        try:
            usage = shutil.disk_usage(place)
        except FileNotFoundError:
            continue
        except OSError:
            return None
        return usage.total, usage.free
    return None


@cache
def _nvidia() -> tuple[str, int, int] | None:
    """``(name, total MB, free MB)`` of the first NVIDIA GPU, asked once."""
    program = shutil.which("nvidia-smi")
    if program is None:
        return None
    query = ["--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]
    try:
        done = subprocess.run([program, *query], capture_output=True, text=True, timeout=4)
        name, total, free = done.stdout.strip().splitlines()[0].rsplit(",", 2)
        return name.strip(), int(total), int(free)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def fit_of(min_memory_mb: int | None, system: System | None) -> Fit | None:
    """Whether a model that needs ``min_memory_mb`` fits (v1's rule): on the
    GPU, else in the machine's own memory, slowly, with room for the rest."""
    if not min_memory_mb or system is None or not system.ram_mb:
        return None
    if system.vram_total_mb and system.vram_total_mb >= min_memory_mb:
        return "gpu"
    return "slow" if system.ram_mb >= min_memory_mb * 1.15 else "no"


# --- an Ollama server ---------------------------------------------------------


@cache
def curated() -> tuple[Mapping[str, Any], ...]:
    """The Ollama models worth suggesting (v1's list)."""
    text = (Path(__file__).parent / "llm_catalog.json").read_text(encoding="utf-8")
    return tuple(json.loads(text))


def _client(
    timeout_s: float, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=client_timeout(timeout_s, CONNECT_TIMEOUT_S),
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        verify=ssl_context(),
    )


async def _get(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    return check_response(await send(client, "GET", url))


async def ollama_installed(
    base_url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[HostModel]:
    """What the server has pulled, by name."""
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        listed = await _get(client, f"{base_url.rstrip('/')}/api/tags")
    found: dict[str, HostModel] = {}
    for entry in _objects(listed.get("models")):
        name = _text(entry.get("name"))
        if not name:
            continue
        details = entry.get("details")
        details = details if isinstance(details, dict) else {}
        family = _text(details.get("family"))
        embeds = "embed" in name.lower() or any(
            word in (family or "").lower() for word in ("bert", "embed")
        )
        remote = bool(entry.get("remote_host") or entry.get("remote_model"))
        found[name] = HostModel(
            name=name,
            kind="embedding" if embeds else "chat",
            installed=True,
            label=name,
            size_bytes=_whole(entry.get("size")),
            family=family,
            parameter_size=_text(details.get("parameter_size")),
            quantization=_text(details.get("quantization_level")),
            blocked=blocked_reason(name, remote=remote),
        )
    return [found[name] for name in sorted(found)]


def with_suggestions(installed: Iterable[HostModel], system: System | None) -> list[HostModel]:
    """``installed``, described by the curated list, then the rest of that list."""
    have = {canonical(model.name): model for model in installed}
    listed: list[HostModel] = []
    offered: list[HostModel] = []
    for entry in curated():
        name = str(entry["id"])
        kind: ModelKind = "embedding" if entry["kind"] == "embedding" else "chat"
        need = _whole(entry.get("min_vram_mb"))
        found = have.pop(canonical(name), None)
        if found is not None:
            listed.append(
                replace(
                    found,
                    kind=kind,
                    label=str(entry["label"]),
                    notes=_text(entry.get("notes")),
                    min_memory_mb=need,
                )
            )
        else:
            offered.append(
                HostModel(
                    name=name,
                    kind=kind,
                    installed=False,
                    label=str(entry["label"]),
                    size_bytes=_whole(entry.get("size_bytes")),
                    family=_text(entry.get("family")),
                    parameter_size=_text(entry.get("parameter_size")),
                    min_memory_mb=need,
                    fit=fit_of(need, system),
                    notes=_text(entry.get("notes")),
                    blocked=blocked_reason(name),
                )
            )
    return sorted([*listed, *have.values()], key=lambda model: model.name) + offered


def size_of(name: str) -> int | None:
    """The download size the curated list gives for ``name``."""
    wanted = canonical(name)
    return next(
        (_whole(e.get("size_bytes")) for e in curated() if canonical(str(e["id"])) == wanted),
        None,
    )


async def ollama_delete(
    base_url: str, name: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> bool:
    """Delete a model. False when the server has none of that name."""
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        response = await send(
            client, "DELETE", f"{base_url.rstrip('/')}/api/delete", json_body={"model": name}
        )
    if response.status_code == 404:
        return False
    if response.status_code // 100 != 2:  # a success has no body
        raise ProviderError(
            outcome_for_status(response.status_code, response.text),
            truncate(f"HTTP {response.status_code}: {response.text}"),
        )
    return True


async def ollama_pull(
    base_url: str,
    name: str,
    report: Callable[[str, int | None, int | None], None],
    *,
    stall_s: float = PULL_STALL_S,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Pull a model, telling ``report`` what the server says: its words, the
    bytes so far and the bytes of the files it has named. Returns only once the
    server says ``success``; anything else raises ProviderError. ``report`` may
    raise to give the pull up."""
    layers: dict[str, tuple[int, int]] = {}
    body = {"model": name, "stream": True}
    try:
        async with _client(stall_s, transport) as client:
            url = f"{base_url.rstrip('/')}/api/pull"
            async with client.stream("POST", url, json=body) as response:
                if response.status_code // 100 != 2:
                    said = (await response.aread()).decode("utf-8", errors="replace")
                    raise ProviderError(
                        outcome_for_status(response.status_code, said),
                        truncate(f"HTTP {response.status_code}: {said}"),
                    )
                async for line in response.aiter_lines():
                    event = _object(line)
                    if event is None:
                        continue
                    if event.get("error"):
                        raise ProviderError(Outcome.SERVER_ERROR, truncate(str(event["error"])))
                    said = _text(event.get("status")) or ""
                    digest, total = event.get("digest"), _whole(event.get("total"))
                    if isinstance(digest, str) and total and len(layers) < _MAX_LAYERS:
                        layers[digest] = (min(_whole(event.get("completed")) or 0, total), total)
                    if said == "success":
                        return
                    report(
                        said,
                        sum(done for done, _ in layers.values()) if layers else None,
                        sum(total for _, total in layers.values()) if layers else None,
                    )
    except httpx.TimeoutException as error:
        raise ProviderError(Outcome.TIMEOUT, "the server stopped answering") from error
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, ExceptionGroup) as error:
        raise ProviderError(
            Outcome.UNREACHABLE, truncate(f"unreachable: {str(error) or type(error).__name__}")
        ) from error
    raise ProviderError(Outcome.SERVER_ERROR, "the server ended the pull before it was complete")


# --- an image server ----------------------------------------------------------


async def sd_library(
    base_url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[System, list[HostModel]]:
    """The server's capability report, and its models and LoRAs, downloaded or
    offered."""
    base = base_url.rstrip("/")
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        models = await _get(client, f"{base}/models")
        loras = await _get(client, f"{base}/loras")
    report = models.get("capability")
    report = report if isinstance(report, dict) else {}
    system = System(
        source="image server",
        backend=_text(report.get("backend")),
        device=_text(report.get("device_name")),
        vram_total_mb=_whole(report.get("vram_total_mb")) or None,
        vram_free_mb=_whole(report.get("vram_free_mb")) or None,
        ram_mb=_whole(report.get("ram_mb")) or None,
        torch=_text(report.get("torch")),
        diffusers=_text(report.get("diffusers")),
        warning=_text(report.get("warning")),
    )
    found: dict[tuple[str, str], HostModel] = {}
    for entry in _objects(loras.get("loras")):
        if name := _text(entry.get("id")):
            found["lora", name] = _sd_model(entry, name, "lora", system)
    # A downloaded LoRA is also a repository in the server's cache of models.
    added = {name for (kind, name), m in found.items() if kind == "lora" and m.installed}
    for entry in _objects(models.get("models")):
        name = _text(entry.get("id"))
        if name and name not in added:
            found["image", name] = _sd_model(entry, name, "image", system)
    return system, sorted(found.values(), key=lambda m: (m.kind, not m.installed, m.name))


def _sd_model(entry: Mapping[str, Any], name: str, kind: ModelKind, system: System) -> HostModel:
    need = _whole(entry.get("min_vram_mb")) or None
    fit: Fit | None = None
    if entry.get("runnable") is False:
        fit = "no"
    elif need and system.backend:
        fit = "slow" if system.backend == "cpu" else "gpu"
    return HostModel(
        name=name,
        kind=kind,
        installed=entry.get("downloaded") is True,
        label=_text(entry.get("label")) or name,
        size_bytes=_whole(entry.get("size_bytes")),
        min_memory_mb=need,
        fit=fit,
        gated=entry.get("gated") is True,
        notes=_text(entry.get("notes")),
    )


async def sd_download(
    base_url: str,
    name: str,
    kind: DownloadKind,
    token: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Ask the server to download a repository; returns its job id.

    The token goes into this one request. An error carries the status alone,
    since a server may repeat what it was sent.
    """
    body = {"model_id": name, "kind": kind}
    if token:
        body["hf_token"] = token
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        try:
            response = await send(
                client, "POST", f"{base_url.rstrip('/')}/download", json_body=body
            )
        except ProviderError as error:
            said = str(error).replace(token, "[token]") if token else str(error)
            raise ProviderError(Outcome.UNREACHABLE, redact(said)) from None
    if response.status_code // 100 != 2:
        raise ProviderError(
            outcome_for_status(response.status_code, ""),
            f"the image server refused the download: HTTP {response.status_code}",
        )
    try:
        job = response.json().get("job_id")
    except (ValueError, AttributeError, RecursionError):
        job = None
    if not isinstance(job, str) or not _JOB_ID.fullmatch(job) or (token and token in job):
        raise ProviderError(Outcome.SERVER_ERROR, "the image server gave no job id")
    return job


def is_job_id(value: str) -> bool:
    return _JOB_ID.fullmatch(value) is not None


async def sd_download_status(
    base_url: str, job: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> Download:
    query = urlencode({"job_id": job})
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        found = await _get(client, f"{base_url.rstrip('/')}/download/status?{query}")
    state = found.get("state")
    message = redact(_text(found.get("message"), limit=2000) or "")[:500]
    states: tuple[JobState, ...] = ("queued", "downloading", "complete", "error")
    known = next((each for each in states if each == state), None)
    if known is None:
        message = "The image server does not know this download; it may have restarted."
    return Download(
        state=known or "error",
        message=message,
        bytes_done=_whole(found.get("bytes_done")) or None,
        bytes_total=_whole(found.get("bytes_total")) or None,
        percent=_number(found.get("progress")),
        bytes_per_second=_number(found.get("speed_bps")),
        eta_seconds=_whole(found.get("eta_seconds")),
    )


async def sd_activity(
    base_url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> Activity:
    """``/health``, ``/status`` and ``/metrics``, read together."""
    base = base_url.rstrip("/")
    async with _client(PROBE_TIMEOUT_S, transport) as client:
        health = await _get(client, f"{base}/health")
        status = await _get(client, f"{base}/status")
        metrics = await _get(client, f"{base}/metrics")
    lines = [
        redact(line)
        for entry in _objects(status.get("logs"))[-_LOG_LINES:]
        if (line := _text(entry.get("line")))
    ]
    gpu = metrics.get("gpu")
    return Activity(
        loaded_model=_text(health.get("loaded_model")),
        state=_text(status.get("state")) or "unknown",
        detail=redact(_text(status.get("detail")) or ""),
        log=tuple(lines),
        cpu_percent=_number(metrics.get("cpu_percent")),
        ram_used_mb=_whole(metrics.get("ram_used_mb")),
        ram_total_mb=_whole(metrics.get("ram_total_mb")),
        gpu=Gpu(
            backend=_text(gpu.get("backend")),
            device=_text(gpu.get("device_name")),
            utilization_percent=_number(gpu.get("utilization_percent")),
            vram_used_mb=_whole(gpu.get("vram_used_mb")),
            vram_total_mb=_whole(gpu.get("vram_total_mb")),
            temperature_c=_number(gpu.get("temperature_c")),
        )
        if isinstance(gpu, dict)
        else None,
    )


# --- reading what a server sent -----------------------------------------------


def _objects(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [entry for entry in value[:_MAX_LISTED] if isinstance(entry, dict)]


def _object(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _text(value: Any, *, limit: int = 500) -> str | None:
    """A non-empty string, cut, and safe to send on: no unpaired surrogates."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:limit].encode("utf-8", "replace").decode("utf-8")


def _whole(value: Any) -> int | None:
    """A count: a whole number, not negative, that a browser can hold."""
    if type(value) not in (int, float) or not 0 <= value < 2**53:
        return None
    return int(value)


def _number(value: Any) -> float | None:
    if type(value) not in (int, float) or not -(2**53) < value < 2**53:
        return None
    return float(value)
