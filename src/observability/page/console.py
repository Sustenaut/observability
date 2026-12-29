"""The paths the console's server asks for its Health pages, as JSON.

Each request carries the token of the person looking, traded for this service alone, and that
token is all that says who they are: no X-Forwarded-* header is read here, since the proxy lets
these paths through unsigned (k8s/oauth2-proxy.yaml). They only read.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from observability import links
from observability.page.health import Health, Unanswered
from observability.page.slas import Slas

PREFIX = "/console/"
ROLE = "observability"
HEADERS = {"Cache-Control": "private, no-store"}


def refused(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"refused": reason}, status_code=status, headers=HEADERS)


def add(app: FastAPI, health: Health, slas: Slas, person: Callable[[str], Any]) -> None:
    """The console's paths on `app`. `person` reads an Authorization header: who it is of
    (integrations.team_realm), or raises with a `status` and a `reason`."""
    from integrations.team_realm import TokenRefused  # noqa: PLC0415 - with the page's dependencies

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if not request.scope["path"].startswith(PREFIX):
            return await call_next(request)
        try:
            who = await run_in_threadpool(person, request.headers.get("authorization", ""))
        except TokenRefused as no:
            return refused(no.status, no.reason)
        if ROLE not in who.access:
            return refused(403, "needs-observability")
        return await call_next(request)

    @app.exception_handler(Unanswered)
    def unanswered(_: Request, why: Unanswered) -> JSONResponse:
        return refused(503, str(why))

    @app.get("/console/health")
    def now() -> JSONResponse:
        return JSONResponse(health.now(), headers=HEADERS)

    @app.get("/console/health/services/{name:path}")
    def service(name: str) -> JSONResponse:
        found = health.service(name)
        return JSONResponse(found, headers=HEADERS) if found else refused(404, "no-such-service")

    @app.get("/console/health/slas")
    def promised() -> JSONResponse:
        return JSONResponse(slas.all(), headers=HEADERS)

    @app.get("/console/health/chart")
    def chart(rule: str, started: str, subject: str) -> JSONResponse:
        moment = links.parse_started(started)
        try:
            found = health.chart(rule, moment, subject) if moment else None
        except Unanswered:
            raise
        except Exception:  # noqa: BLE001 - whatever stopped it, it was BigQuery that was asked
            raise Unanswered(("bigquery",)) from None
        return JSONResponse(found, headers=HEADERS) if found else refused(404, "no-such-chart")
