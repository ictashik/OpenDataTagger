"""What routes ask FastAPI for."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from odt.api.state import ServerState


async def server_state(request: Request) -> ServerState:
    state: ServerState = request.app.state.odt
    return state


State = Annotated[ServerState, Depends(server_state)]


async def signed_in(request: Request) -> None:
    """Behind the guard: should the guard ever be bypassed, the route still refuses."""
    if getattr(request.state, "principal", None) is None:
        raise HTTPException(401, "sign in first", {"WWW-Authenticate": "Bearer"})
