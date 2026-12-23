"""Signing in, and signing a second device in (§11, §15)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response

from odt.api.auth import SESSION_COOKIE, SESSION_TTL_S, same_secret
from odt.api.deps import State
from odt.api.models import LoginIn, LoginOut, PairOut

#: Open to anyone: it is how one gets in.
public = APIRouter(tags=["auth"])
router = APIRouter(tags=["auth"])


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


@public.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, state: State) -> LoginOut:
    client = request.client.host if request.client else ""
    if state.limiter.blocked(client):
        raise HTTPException(429, "too many refused sign-ins; wait a minute", {"Retry-After": "60"})
    if body.token is not None:
        accepted = same_secret(body.token.strip(), state.token)
    else:
        accepted = state.pairing.redeem(body.code or "")
    if not accepted:
        state.limiter.failed(client)
        raise HTTPException(401, "that token or code was not accepted")
    value, expires = state.sessions.issue()
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=SESSION_TTL_S,
        path="/",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return LoginOut(expires_at=_iso(expires))


@router.post("/auth/pair")
def pair(state: State) -> PairOut:
    """A single-use code, good for five minutes, to sign a phone in."""
    code, expires = state.pairing.create()
    return PairOut(code=code, expires_at=_iso(expires))
