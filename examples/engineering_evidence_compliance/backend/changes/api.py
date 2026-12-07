"""HTTP API of the change investigations area, mounted at `/api/changes`."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from refresh_engine import RefreshRequest

from .. import api
from ..auth import Principal, Role, require
from .governance import RELEASE_DECISION
from .investigator import Investigator
from .models import (
    ApprovalRequest,
    FeedbackRequest,
    Investigation,
    InvestigationRequest,
)
from .runtime import Runtime


def current_runtime(request: Request) -> Runtime:
    """Return the change runtime started by the application lifespan."""
    return request.app.state.runtime.changes


def current_investigator(
    runtime: Annotated[Runtime, Depends(current_runtime)],
) -> Investigator:
    """Return the investigator, or fail when no model is configured."""
    if runtime.investigator is None:
        raise HTTPException(503, "EXPLABS_API_KEY is not configured")
    return runtime.investigator


RuntimeDependency = Annotated[Runtime, Depends(current_runtime)]
InvestigatorDependency = Annotated[Investigator, Depends(current_investigator)]
Member = Annotated[Principal, Depends(require(Role.INVESTIGATOR, Role.RELEASE_MANAGER))]
InvestigatorRole = Annotated[Principal, Depends(require(Role.INVESTIGATOR))]
Manager = Annotated[Principal, Depends(require(Role.RELEASE_MANAGER))]

router = APIRouter(prefix="/api/changes", tags=["change investigations"])


async def health(runtime: Runtime) -> dict[str, Any]:
    """Return the state of the investigator, its tables, and its MCP servers."""
    counts = await asyncio.to_thread(runtime.backends.counts)
    return {
        "status": "ok",
        "model_configured": runtime.agent is not None,
        "database": dict(counts),
        "mcp_servers": list(runtime.mcp.servers),
        "observability": runtime.telemetry.status(),
        "policy_version": runtime.policy.version,
    }


@router.get("/health")
async def area_health(runtime: RuntimeDependency) -> dict[str, Any]:
    return await health(runtime)


@router.get("/capabilities")
async def capabilities(_: Member, runtime: RuntimeDependency) -> dict[str, Any]:
    return await api.capabilities(runtime.mcp)


@router.get("/governance")
async def governance(_: Member, runtime: RuntimeDependency) -> dict[str, Any]:
    return api.governance(runtime.policy, {RELEASE_DECISION: "investigation_id"})


@router.post("/investigate", response_model=Investigation)
async def investigate(
    request: InvestigationRequest,
    principal: InvestigatorRole,
    investigator: InvestigatorDependency,
) -> Investigation:
    return await investigator.investigate(request.question, principal)


@router.get("/investigations/{investigation_id}", response_model=Investigation)
async def investigation(
    investigation_id: UUID, principal: Member, investigator: InvestigatorDependency
) -> Investigation:
    return await investigator.get(investigation_id, principal)


@router.post(
    "/investigations/{investigation_id}/approval", response_model=Investigation
)
async def approval(
    investigation_id: UUID,
    request: ApprovalRequest,
    reviewer: Manager,
    investigator: InvestigatorDependency,
) -> Investigation:
    return await investigator.review(investigation_id, request, reviewer)


@router.post(
    "/investigations/{investigation_id}/publication", response_model=Investigation
)
async def publication(
    investigation_id: UUID, principal: Manager, investigator: InvestigatorDependency
) -> Investigation:
    return await investigator.publish_reconciled(investigation_id, principal)


@router.post("/investigations/{investigation_id}/feedback")
async def feedback(
    investigation_id: UUID,
    request: FeedbackRequest,
    principal: Member,
    investigator: InvestigatorDependency,
) -> dict[str, str]:
    return await investigator.submit_feedback(investigation_id, request, principal)


@router.post("/refresh")
async def refresh(_: Manager, runtime: RuntimeDependency) -> dict[str, Any]:
    return api.refresh_summary(await runtime.refresh.refresh(RefreshRequest()))
