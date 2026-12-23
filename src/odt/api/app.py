"""The application (§11, §15).

``create_app`` only builds it: no file, database, token or background task
before the lifespan starts, so its OpenAPI document can be read anywhere
(``scripts/dump_openapi.py``, ``make api-types``).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import pkgutil
import sqlite3
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from types import ModuleType

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.gzip import GZipMiddleware

import odt.api
from odt.api import routes_auth, routes_cells, routes_hosts, routes_projects, routes_runs
from odt.api.deps import signed_in
from odt.api.guard import Guard
from odt.api.state import ServerState, Settings
from odt.api.web import fallback
from odt.engine import (
    Engine,
    EngineBusy,
    InvalidRequestError,
    NotAllowedError,
    NotFoundError,
    RunError,
    engine_is_running,
)

log = logging.getLogger(__name__)

#: How often a server without an engine looks whether it can start one.
ENGINE_RETRY_S = 5.0


async def _keep_an_engine(state: ServerState) -> None:
    """Run the engine for as long as the server lives. While another process
    (``odt engine``, ``odt run --wait``) holds the data directory, wait."""
    while not state.stopping.is_set():
        if not engine_is_running(state.settings.data_dir):
            try:
                engine = Engine(state.settings.data_dir, webhook_url=state.settings.webhook_url)
                await engine.run_forever(state.stopping)
            except EngineBusy:
                pass
            except Exception:
                log.exception("the engine stopped; starting it again")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(state.stopping.wait(), ENGINE_RETRY_S)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    state = ServerState(Settings.from_env())
    app.state.odt = state
    if state.new_token_file is not None:
        print(
            f"Admin token (shown once, kept in {state.new_token_file}):\n\n    {state.token}\n",
            file=sys.stderr,
            flush=True,
        )
    engine = None
    if getattr(app.state, "run_engine", True):
        engine = asyncio.create_task(_keep_an_engine(state))
    try:
        yield
    finally:
        state.stopping.set()
        if engine is not None:
            await engine


async def _busy(request: Request, error: Exception) -> JSONResponse:
    if "locked" not in str(error) and "busy" not in str(error):
        raise error
    return JSONResponse({"detail": "the database is busy; try again"}, status_code=503)


async def _bad_text(request: Request, error: Exception) -> JSONResponse:
    return JSONResponse({"detail": "the request holds text that is not valid"}, status_code=422)


async def _refused(request: Request, error: Exception) -> JSONResponse:
    status: dict[type[Exception], int] = {
        NotFoundError: 404,
        NotAllowedError: 409,
        InvalidRequestError: 422,
    }
    return JSONResponse({"detail": str(error)}, status_code=status.get(type(error), 400))


def _route_modules() -> list[ModuleType]:
    """Every ``odt.api.routes_*`` module: a new one needs no line here. The
    first five keep their order, which the generated web types follow."""
    first = [routes_auth, routes_projects, routes_runs, routes_cells, routes_hosts]
    known = {module.__name__ for module in first}
    names = sorted(
        f"odt.api.{info.name}"
        for info in pkgutil.iter_modules(odt.api.__path__)
        if info.name.startswith("routes_")
    )
    return first + [importlib.import_module(name) for name in names if name not in known]


def create_app() -> FastAPI:
    app = FastAPI(
        title="OpenDataTagger",
        version=version("odt"),
        # No documentation pages: they load scripts from a CDN.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    # The last added runs first: the guard stands in front of everything.
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(Guard)
    app.add_exception_handler(RunError, _refused)
    app.add_exception_handler(sqlite3.OperationalError, _busy)
    app.add_exception_handler(UnicodeEncodeError, _bad_text)

    api = APIRouter(prefix="/api")
    api.include_router(routes_auth.public)
    private = APIRouter(dependencies=[Depends(signed_in)])
    for module in _route_modules():
        private.include_router(module.router)
    api.include_router(private)
    app.include_router(api)
    app.router.default = fallback
    return app
