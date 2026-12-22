"""The application (§11, §15).

``create_app`` only builds it: no file, database, token or background task
before the lifespan starts, so its OpenAPI document can be read anywhere
(``scripts/dump_openapi.py``, ``make api-types``).
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.gzip import GZipMiddleware

from odt.api import routes_auth, routes_cells, routes_hosts, routes_projects, routes_runs
from odt.api.deps import signed_in
from odt.api.guard import Guard
from odt.api.state import ServerState, Settings
from odt.api.web import fallback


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
    try:
        yield
    finally:
        state.stopping.set()


async def _busy(request: Request, error: Exception) -> JSONResponse:
    if "locked" not in str(error) and "busy" not in str(error):
        raise error
    return JSONResponse({"detail": "the database is busy; try again"}, status_code=503)


async def _bad_text(request: Request, error: Exception) -> JSONResponse:
    return JSONResponse({"detail": "the request holds text that is not valid"}, status_code=422)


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
    app.add_exception_handler(sqlite3.OperationalError, _busy)
    app.add_exception_handler(UnicodeEncodeError, _bad_text)

    api = APIRouter(prefix="/api")
    api.include_router(routes_auth.public)
    private = APIRouter(dependencies=[Depends(signed_in)])
    for module in (routes_auth, routes_projects, routes_runs, routes_cells, routes_hosts):
        private.include_router(module.router)
    api.include_router(private)
    app.include_router(api)
    app.router.default = fallback
    return app
