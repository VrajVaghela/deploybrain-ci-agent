"""Read-only authenticated FastAPI router for Track D projections."""

import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from .projections import (
    events_after,
    incident_detail,
    list_incidents,
    telemetry_summary,
    to_json_dict,
    triage_queue,
)
from .store import Store

TOKEN_ENV = "DASHBOARD_API_TOKEN"

router = APIRouter(prefix="/api/v1", tags=["observability"])


def get_store() -> Store:
    """Provide the configured Store; override via FastAPI dependency_overrides in tests."""
    return Store.from_env()


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = os.environ.get(TOKEN_ENV, "")
    if not expected:
        raise HTTPException(status_code=503, detail="dashboard API token not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="invalid token")
    supplied = authorization.removeprefix("Bearer ")
    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="invalid token")


@router.get("/incidents", dependencies=[Depends(require_token)])
def get_incidents(
    store: Annotated[Store, Depends(get_store)],
    namespace: str | None = None,
    state: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict]:
    return [to_json_dict(row) for row in list_incidents(store, namespace=namespace, state=state, limit=limit)]


@router.get("/incidents/{incident_id}", dependencies=[Depends(require_token)])
def get_incident(
    incident_id: str,
    store: Annotated[Store, Depends(get_store)],
) -> dict:
    detail = incident_detail(store, incident_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return to_json_dict(detail)


@router.get("/incidents/{incident_id}/events", dependencies=[Depends(require_token)])
def get_incident_events(
    incident_id: str,
    store: Annotated[Store, Depends(get_store)],
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[dict]:
    if incident_detail(store, incident_id) is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return [to_json_dict(row) for row in events_after(store, incident_id, after=after, limit=limit)]


@router.get("/triage", dependencies=[Depends(require_token)])
def get_triage(
    store: Annotated[Store, Depends(get_store)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict]:
    return [to_json_dict(row) for row in triage_queue(store, limit=limit)]


@router.get("/telemetry", dependencies=[Depends(require_token)])
def get_telemetry(
    store: Annotated[Store, Depends(get_store)],
    namespace: str = "live",
) -> dict:
    return to_json_dict(telemetry_summary(store, namespace=namespace))
