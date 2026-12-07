"""HTTP API of the compliance audits area, mounted at `/api/compliance`."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from refresh_engine import RefreshRequest

from .. import api
from ..auth import Principal, Role, require
from .auditor import Auditor
from .governance import RECORD_AUDIT
from .mcp_servers import EVERYTHING, FILESYSTEM, PLAYWRIGHT
from .models import ApprovalRequest, Audit, AuditRequest, FeedbackRequest
from .runtime import Runtime


def current_runtime(request: Request) -> Runtime:
    """Return the compliance runtime started by the application lifespan."""
    return request.app.state.runtime.compliance


def current_auditor(runtime: Annotated[Runtime, Depends(current_runtime)]) -> Auditor:
    """Return the auditor, or fail when no model is configured."""
    if runtime.auditor is None:
        raise HTTPException(503, "EXPLABS_API_KEY is not configured")
    return runtime.auditor


RuntimeDependency = Annotated[Runtime, Depends(current_runtime)]
AuditorDependency = Annotated[Auditor, Depends(current_auditor)]
Member = Annotated[Principal, Depends(require(Role.AUDITOR, Role.COMPLIANCE_OFFICER))]
AuditorRole = Annotated[Principal, Depends(require(Role.AUDITOR))]
Officer = Annotated[Principal, Depends(require(Role.COMPLIANCE_OFFICER))]

router = APIRouter(prefix="/api/compliance", tags=["compliance audits"])


async def health(runtime: Runtime) -> dict[str, Any]:
    """Return the state of the auditor, its tables, and its MCP servers."""
    counts = await asyncio.to_thread(runtime.backends.counts)
    return {
        "status": "ok" if runtime.agent is not None else "unconfigured",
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
    return {
        "grounding": "retrieved policy IDs only",
        "mcp_servers": {
            "browser": PLAYWRIGHT,
            "filesystem": FILESYSTEM,
            "reference": EVERYTHING,
        },
        **api.governance(runtime.policy, {RECORD_AUDIT: "audit_id"}),
    }


@router.post("/audits", response_model=Audit)
async def audit(
    request: AuditRequest, principal: AuditorRole, auditor: AuditorDependency
) -> Audit:
    return await auditor.audit(request, principal)


@router.get("/audits/{audit_id}", response_model=Audit)
async def stored_audit(
    audit_id: UUID, principal: Member, auditor: AuditorDependency
) -> Audit:
    return await auditor.get(audit_id, principal)


@router.post("/audits/{audit_id}/approval", response_model=Audit)
async def approval(
    audit_id: UUID,
    request: ApprovalRequest,
    reviewer: Officer,
    auditor: AuditorDependency,
) -> Audit:
    return await auditor.review(audit_id, request, reviewer)


@router.post("/audits/{audit_id}/record", response_model=Audit)
async def record(
    audit_id: UUID, principal: Officer, auditor: AuditorDependency
) -> Audit:
    return await auditor.record_reconciled(audit_id, principal)


@router.post("/audits/{audit_id}/feedback")
async def feedback(
    audit_id: UUID,
    request: FeedbackRequest,
    principal: Member,
    auditor: AuditorDependency,
) -> dict[str, str]:
    return await auditor.submit_feedback(audit_id, request, principal)


@router.post("/policies/refresh")
async def refresh(_: Officer, runtime: RuntimeDependency) -> dict[str, Any]:
    return api.refresh_summary(await runtime.refresh.refresh(RefreshRequest()))
