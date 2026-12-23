"""The models of each host (DESIGN §26, T47): list them, pull and delete on an
``ollama`` host, download through an ``sd`` host, and what an image server is
doing.

A host is named by its id and contacted at its stored address, so only a
configured, enabled host is ever contacted. Downloads are remembered in this
process only: after a restart the list is empty, and nothing claims that a
download it lost has finished.

A download token arrives in the body of one request and goes into the body of
one request to an image server. It is in no job, reply, error or log line, and
a refused request is answered without repeating what was sent.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from odt.api import models
from odt.api.deps import State
from odt.api.state import ServerState
from odt.config import cloud_refusal, permitted_models
from odt.contracts import Outcome, ProviderError
from odt.db import repo_fleet
from odt.engine.health import discover, is_loopback_url, make_host_provider, probe_host
from odt.providers import catalog

log = logging.getLogger(__name__)

#: Finished downloads kept for the screen that started them.
_KEPT = 50
_GONE = "no such download; if ODT was restarted, start it again"


class _NoEcho(APIRoute):
    """A request that fails validation is answered without the values it sent:
    one of them may be a token."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def quiet(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError as error:
                told = [
                    {key: each[key] for key in ("type", "loc", "msg") if key in each}
                    for each in error.errors()
                ]
                raise RequestValidationError(told) from None

        return quiet


router = APIRouter(tags=["models"], route_class=_NoEcho)


# --- what goes over the wire ----------------------------------------------------


class HostModelOut(BaseModel):
    name: str
    label: str
    kind: catalog.ModelKind
    installed: bool
    size_bytes: int | None
    family: str | None
    parameter_size: str | None
    quantization: str | None
    min_memory_mb: int | None
    fit: catalog.Fit | None
    gated: bool
    notes: str | None
    blocked: str | None
    """Why ODT sends this model nothing, if it does not."""


class SystemOut(BaseModel):
    source: Literal["this computer", "image server"]
    backend: str | None
    device: str | None
    vram_total_mb: int | None
    vram_free_mb: int | None
    ram_mb: int | None
    disk_total_bytes: int | None
    disk_free_bytes: int | None
    torch: str | None
    diffusers: str | None
    warning: str | None


class PullJobOut(BaseModel):
    id: str
    name: str
    kind: catalog.DownloadKind
    state: catalog.JobState
    message: str
    percent: float | None
    bytes_done: int | None
    bytes_total: int | None
    bytes_per_second: float | None
    eta_seconds: int | None


class HostModelsOut(BaseModel):
    host_id: str
    kind: models.HostKind
    error: str | None
    """Why the host could not be asked; the lists are then empty."""
    can_pull: bool
    can_delete: bool
    models: list[HostModelOut]
    system: SystemOut | None
    """What the machine can hold. None when the host cannot say."""
    jobs: list[PullJobOut]


class PullIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=catalog.NAME_LIMIT)
    kind: catalog.DownloadKind = "model"
    token: SecretStr | None = Field(default=None, max_length=1000)
    """For a gated repository on an image server. Passed through, never kept."""


class GpuOut(BaseModel):
    backend: str | None
    device: str | None
    utilization_percent: float | None
    vram_used_mb: int | None
    vram_total_mb: int | None
    temperature_c: float | None


class ActivityOut(BaseModel):
    error: str | None
    loaded_model: str | None
    state: str | None
    """``idle``, ``loading_model``, ``loading_lora`` or ``generating``."""
    detail: str
    log: list[str]
    cpu_percent: float | None
    ram_used_mb: int | None
    ram_total_mb: int | None
    gpu: GpuOut | None


# --- downloads in progress --------------------------------------------------------


@dataclass
class _Job:
    id: str
    host_id: str
    name: str
    kind: catalog.DownloadKind
    state: catalog.JobState = "queued"
    message: str = "Queued."
    bytes_done: int | None = None
    bytes_total: int | None = None
    percent: float | None = None
    bytes_per_second: float | None = None
    eta_seconds: int | None = None
    expected_bytes: int | None = None
    """The size the curated list gives, until the server names more."""
    measured: tuple[float, int] | None = None
    """When and at how many bytes the speed was last measured."""

    @property
    def active(self) -> bool:
        return self.state in ("queued", "downloading")

    def out(self) -> PullJobOut:
        return PullJobOut.model_validate(asdict(self))


class Jobs:
    """The downloads this server started. In memory only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[tuple[str, str], _Job] = {}

    def add(self, job: _Job) -> PullJobOut:
        with self._lock:
            self._add(job)
            return job.out()

    def add_unless_running(self, job: _Job) -> tuple[PullJobOut, bool]:
        """``(job, True)``, or the same download already going and False."""
        with self._lock:
            if running := self._running(job.host_id, job.name, job.kind):
                return running.out(), False
            self._add(job)
            return job.out(), True

    def running(self, host_id: str, name: str, kind: str) -> PullJobOut | None:
        with self._lock:
            job = self._running(host_id, name, kind)
            return job.out() if job else None

    def _add(self, job: _Job) -> None:
        self._jobs.pop((job.host_id, job.id), None)
        finished = [key for key, each in self._jobs.items() if not each.active]
        for key in finished[: max(0, len(finished) - _KEPT + 1)]:
            del self._jobs[key]
        self._jobs[job.host_id, job.id] = job

    def _running(self, host_id: str, name: str, kind: str) -> _Job | None:
        wanted = (host_id, name, kind)
        return next(
            (
                job
                for job in self._jobs.values()
                if job.active and (job.host_id, job.name, job.kind) == wanted
            ),
            None,
        )

    def get(self, host_id: str, job_id: str) -> PullJobOut | None:
        with self._lock:
            job = self._jobs.get((host_id, job_id))
            return job.out() if job else None

    def of_host(self, host_id: str) -> list[PullJobOut]:
        """Newest first."""
        with self._lock:
            return [job.out() for job in reversed(self._jobs.values()) if job.host_id == host_id]

    def finish(self, job: _Job, state: catalog.JobState, message: str) -> None:
        with self._lock:
            job.state, job.message = state, message
            job.bytes_per_second = job.eta_seconds = None
            if state == "complete":
                job.percent = 100.0
                job.bytes_done = job.bytes_total

    def pulled(self, job: _Job, said: str, done: int | None, total: int | None) -> None:
        """One line of an Ollama pull. Its total grows as it names more files."""
        now = time.monotonic()
        with self._lock:
            job.state, job.message = "downloading", said or "Pulling…"
            if done is None or total is None:
                return
            total = max(total, job.expected_bytes or 0)
            job.bytes_done, job.bytes_total = done, total
            job.percent = min(99.0, 100 * done / total) if total else None
            if job.measured is None:
                job.measured = (now, done)
            elif now - job.measured[0] >= 0.5:
                latest = max(0, done - job.measured[1]) / (now - job.measured[0])
                smooth = job.bytes_per_second
                job.bytes_per_second = latest if smooth is None else 0.3 * latest + 0.7 * smooth
                job.measured = (now, done)
            speed = job.bytes_per_second
            job.eta_seconds = int((total - done) / speed) if speed and total > done else None

    def reported(self, host_id: str, job_id: str, found: catalog.Download) -> PullJobOut | None:
        """What an image server says about one of its downloads."""
        with self._lock:
            job = self._jobs.get((host_id, job_id))
            if job is None:
                return None
            for key, value in asdict(found).items():
                setattr(job, key, value)
            if job.state == "complete":
                job.percent = 100.0
            return job.out()


_first_use = threading.Lock()


def _jobs(request: Request) -> Jobs:
    with _first_use:
        found: Jobs | None = getattr(request.app.state, "model_jobs", None)
        if found is None:
            found = request.app.state.model_jobs = Jobs()
    return found


class _Stopping(Exception):
    pass


def _record(state: ServerState, host_id: str) -> None:
    """Probe the host, so that its machine's models are current at once."""
    try:
        with state.db() as conn:
            asyncio.run(probe_host(conn, host_id))
    except Exception as error:  # the engine probes again in seconds
        log.warning("could not probe a host after changing its models: %s", type(error).__name__)


def _pull(state: ServerState, jobs: Jobs, job: _Job, base_url: str) -> None:
    """The thread of one Ollama pull: the server pulls while we listen."""

    def report(said: str, done: int | None, total: int | None) -> None:
        if state.stopping.is_set():
            raise _Stopping
        jobs.pulled(job, said, done, total)

    try:
        asyncio.run(catalog.ollama_pull(base_url, job.name, report))
    except _Stopping:
        jobs.finish(job, "error", "ODT stopped before the pull finished.")
    except ProviderError as error:
        jobs.finish(job, "error", str(error))
    except Exception as error:
        log.warning("a pull failed: %s", type(error).__name__)
        jobs.finish(job, "error", f"The pull failed: {type(error).__name__}.")
    else:
        _record(state, job.host_id)
        jobs.finish(job, "complete", "Pulled.")


# --- the routes -------------------------------------------------------------------


def _host(state: ServerState, host_id: str) -> repo_fleet.Host:
    with state.db(readonly=True) as conn:
        host = repo_fleet.get_host(conn, host_id)
    if host is None:
        raise HTTPException(404, "no such host")
    return host


_DISABLED = "This host is disabled, so it is not contacted. Enable it on the Fleet screen."


def _usable_host(state: ServerState, host_id: str) -> repo_fleet.Host:
    host = _host(state, host_id)
    if not host.enabled:
        raise HTTPException(409, _DISABLED)
    return host


def _router_models(host: repo_fleet.Host) -> list[catalog.HostModel]:
    """A router's models are what its machines run, managed where they are."""
    machines, error = asyncio.run(discover(make_host_provider(host)))
    if error is not None:
        raise ProviderError(Outcome.UNREACHABLE, error)
    held: dict[str, list[str]] = {}
    for machine in machines:
        for tag in machine.models:
            held.setdefault(tag, []).append(machine.name)
    return [
        catalog.HostModel(
            name=tag,
            kind="chat",
            installed=True,
            label=tag,
            notes=f"On {', '.join(names)}.",
            blocked=catalog.blocked_reason(tag),
        )
        for tag, names in sorted(held.items())
    ]


@router.get("/hosts/{host_id}/models")
def host_models(host_id: str, state: State, request: Request) -> HostModelsOut:
    """What the host has and what can be added, asked now."""
    host = _host(state, host_id)
    listed: list[catalog.HostModel] = []
    system: catalog.System | None = None
    error: str | None = None if host.enabled else _DISABLED
    if host.enabled:
        if host.kind == "ollama" and is_loopback_url(host.base_url):
            system = catalog.this_computer()
        try:
            if host.kind == "ollama":
                installed = asyncio.run(catalog.ollama_installed(host.base_url))
                listed = catalog.with_suggestions(installed, system)
            elif host.kind == "sd":
                system, listed = asyncio.run(catalog.sd_library(host.base_url))
            else:
                listed = _router_models(host)
        except ProviderError as failure:
            error = str(failure)
    return HostModelsOut(
        host_id=host.id,
        kind=cast(models.HostKind, host.kind),
        error=error,
        can_pull=host.enabled and host.kind in ("ollama", "sd"),
        can_delete=host.enabled and host.kind == "ollama",
        models=[HostModelOut.model_validate(asdict(model)) for model in listed],
        system=SystemOut.model_validate(asdict(system)) if system else None,
        jobs=_jobs(request).of_host(host.id),
    )


def _check_disk(host: repo_fleet.Host, name: str) -> None:
    """v1's guard, where the free space is known: the server on this computer
    and a model whose size the curated list gives."""
    size = catalog.size_of(name)
    if not size or not is_loopback_url(host.base_url):
        return
    free = catalog.this_computer().disk_free_bytes
    if free is not None and free < size * 1.05:
        raise HTTPException(
            409,
            f"Not enough free disk space: {name} needs about {size / 1e9:.1f} GB"
            f" and {free / 1e9:.1f} GB is free.",
        )


@router.post("/hosts/{host_id}/models/pull", status_code=202)
def pull_model(host_id: str, body: PullIn, state: State, request: Request) -> PullJobOut:
    """Start a download. Asked again while it runs, the same job is returned."""
    host = _usable_host(state, host_id)
    jobs = _jobs(request)
    name = body.name.strip()
    token = body.token.get_secret_value().strip() if body.token else ""
    if host.kind == "router":
        raise HTTPException(409, "a router's models are managed where its machines are")
    if host.kind == "ollama":
        if token:
            raise HTTPException(422, "only an image server takes a token")
        if body.kind != "model":
            raise HTTPException(422, "an Ollama server has no LoRAs")
        if problem := catalog.ollama_name_problem(name):
            raise HTTPException(422, problem)
        if not permitted_models((name,)):
            raise HTTPException(422, cloud_refusal(name))
    elif problem := catalog.repository_problem(name):
        raise HTTPException(422, problem)

    if running := jobs.running(host.id, name, body.kind):
        return running
    if host.kind == "sd":
        try:
            job_id = asyncio.run(catalog.sd_download(host.base_url, name, body.kind, token or None))
        except ProviderError as error:
            raise HTTPException(502, str(error)) from None
        return jobs.add(_Job(id=job_id, host_id=host.id, name=name, kind=body.kind))

    _check_disk(host, name)
    job = _Job(
        id=uuid.uuid4().hex,
        host_id=host.id,
        name=name,
        kind="model",
        expected_bytes=catalog.size_of(name),
    )
    told, new = jobs.add_unless_running(job)
    if new:
        threading.Thread(
            target=_pull, args=(state, jobs, job, host.base_url), name="odt-pull", daemon=True
        ).start()
    return told


@router.get("/hosts/{host_id}/models/pull/{job}")
def pull_status(host_id: str, job: str, state: State, request: Request) -> PullJobOut:
    host = _host(state, host_id)
    jobs = _jobs(request)
    known = jobs.get(host.id, job)
    if known is None:
        raise HTTPException(404, _GONE)
    if host.kind != "sd" or not host.enabled or known.state not in ("queued", "downloading"):
        return known
    try:
        found = asyncio.run(catalog.sd_download_status(host.base_url, job))
    except ProviderError as error:
        # Not knowing is not failing: the download may well go on.
        return known.model_copy(update={"message": f"Could not ask the image server: {error}"})
    return jobs.reported(host.id, job, found) or known


@router.delete("/hosts/{host_id}/models", status_code=204, response_class=Response)
def delete_model(
    host_id: str,
    name: Annotated[str, Query(min_length=1, max_length=catalog.NAME_LIMIT)],
    state: State,
) -> None:
    host = _usable_host(state, host_id)
    if host.kind != "ollama":
        raise HTTPException(409, "ODT can delete models on an Ollama server only")
    try:
        found = asyncio.run(catalog.ollama_delete(host.base_url, name))
    except ProviderError as error:
        raise HTTPException(502, str(error)) from None
    if not found:
        raise HTTPException(404, f"that server has no model called {name!r}")
    _record(state, host.id)


@router.get("/hosts/{host_id}/activity")
def host_activity(host_id: str, state: State) -> ActivityOut:
    """What an image server is doing now, and the load of its machine."""
    host = _host(state, host_id)
    if host.kind != "sd":
        raise HTTPException(409, "only an image server reports its activity")
    error = _DISABLED
    if host.enabled:
        try:
            found = asyncio.run(catalog.sd_activity(host.base_url))
        except ProviderError as failure:
            error = str(failure)
        else:
            return ActivityOut.model_validate({"error": None, **asdict(found)})
    return ActivityOut(
        error=error,
        loaded_model=None,
        state=None,
        detail="",
        log=[],
        cpu_percent=None,
        ram_used_mb=None,
        ram_total_mb=None,
        gpu=None,
    )
