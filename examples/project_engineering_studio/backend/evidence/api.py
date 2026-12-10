"""Evidence area HTTP routes, mounted under `/api/evidence`.

Admission, run views, live events, cancellation, and reviewer decisions; runs
execute in the shared worker.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from agentbarrier.errors import (
    ApprovalAuthorizationError,
    ApprovalExpired,
    InvalidActionState,
)
from agentbarrier.runtime import RuntimePolicy
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from psycopg import AsyncConnection

from ..auth import current_principal, principal_scope
from ..config import EvidenceSettings
from ..observability import EvidenceMetrics
from ..streaming import event_stream_response
from .agent import loop_policy
from .browser_proxy import is_public_address
from .jobs import enqueue_or_reuse
from .mcp import mcp_servers
from .models import DecisionRequest, RunRequest, RunView
from .policy import PUBLISH_TOOL
from .runtime import ApiResources
from .streaming import RunEventBroker

PREFIX = "/api/evidence"
_LOGGER = logging.getLogger(__name__)


@dataclass
class EvidenceArea:
    """The opened Evidence area of one API process."""

    settings: EvidenceSettings
    resources: ApiResources
    broker: RunEventBroker
    policy: RuntimePolicy
    metrics: EvidenceMetrics


async def ready(area: EvidenceArea) -> None:
    """Raise unless the Evidence store answers."""
    await area.resources.store.ping()


def ensure_safe_target(url: str) -> None:
    """Reject credentials, non-HTTP schemes, and non-public destinations."""
    parsed = urlparse(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("target must be an unauthenticated HTTP(S) URL")
    if parsed.hostname == "target-site":
        if parsed.scheme != "http" or parsed.port not in {None, 80}:
            raise ValueError("target-site is approved only on HTTP port 80")
        return
    if parsed.port not in {None, 80 if parsed.scheme == "http" else 443}:
        # The browser proxy only connects to the default HTTP(S) ports.
        raise ValueError("targets must use the default HTTP(S) port")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, None)}
    except socket.gaierror as exc:
        raise ValueError("target host cannot be resolved") from exc
    if not addresses or any(not is_public_address(address) for address in addresses):
        raise ValueError("non-public targets are not allowed")


def create_router(area: Callable[[], EvidenceArea]) -> APIRouter:
    router = APIRouter(prefix=PREFIX, tags=["evidence"])

    def platform() -> ApiResources:
        return area().resources

    def broker() -> RunEventBroker:
        return area().broker

    @router.get("/governance")
    async def governance() -> dict[str, Any]:
        return {
            "mcp_servers": sorted(mcp_servers()),
            "embedding_model": os.getenv("OLLAMA_EMBED_MODEL", "all-minilm"),
            "loop": loop_policy().model_dump(),
            "approval_required": True,
            "consequential_tools": [PUBLISH_TOOL],
            "policy": {
                "version": area().policy.version,
                "default": area().policy.default_effect.value,
                "rules": [
                    {"name": rule.name, "effect": rule.effect.value, "tool": rule.tool}
                    for rule in area().policy.rules
                ],
            },
        }

    async def enqueue(connection: AsyncConnection[Any] | None, run_id: UUID) -> int:
        principal = current_principal()
        return await enqueue_or_reuse(
            platform().jobs,
            run_id,
            tenant_id=principal.tenant_id,
            user_id=principal.subject,
            connection=connection,
        )

    @router.post("/runs", status_code=202)
    async def start(
        request: RunRequest,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, str]:
        if request.target_url is not None:
            try:
                await asyncio.to_thread(ensure_safe_target, str(request.target_url))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        try:
            run_id, created = await platform().store.admit_run(
                request, idempotency_key=idempotency_key, enqueue=enqueue
            )
            if created:
                await broker().publish(
                    run_id, "queued", message="Evidence run accepted and queued."
                )
            run = await platform().store.get_run(run_id)
        except Exception as exc:
            _LOGGER.exception("evidence run admission failed")
            raise HTTPException(
                503, f"unable to schedule evidence run ({type(exc).__name__})"
            ) from exc
        if created:
            area().metrics.runs.add(1, {"status": "queued"})
        return {
            "run_id": str(run_id),
            "status": run.status if run else "running",
            "execution_status": run.execution_status if run else "queued",
        }

    @router.get("/runs/{run_id}", response_model=RunView)
    async def get_run(run_id: UUID) -> RunView:
        run = await platform().store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        return run

    @router.get("/runs/{run_id}/events")
    async def stream_run(
        run_id: UUID,
        last_event_id: int = Header(default=0, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        if await platform().store.run_state(run_id) is None:
            raise HTTPException(404, "run not found")
        principal = current_principal()

        async def events() -> AsyncGenerator[str, None]:
            with principal_scope(principal):
                async with aclosing(
                    broker().stream(run_id, after=max(last_event_id, 0))
                ) as chunks:
                    async for chunk in chunks:
                        yield chunk

        return event_stream_response(events())

    @router.post("/runs/{run_id}/cancel", status_code=202)
    async def cancel_run(run_id: UUID) -> dict[str, str]:
        store = platform().store
        state = await store.run_state(run_id)
        if state is None:
            raise HTTPException(404, "run not found")
        if state.status in {"approved", "rejected"}:
            raise HTTPException(409, "run is not cancellable")
        principal = current_principal()
        reason = f"cancelled by {principal.subject}"
        pending_review = (
            state.execution_status == "paused"
            and state.approval is not None
            and state.approval.decision is None
        )
        if pending_review and state.approval is not None:
            await platform().approvals.withdraw(
                state.approval.action_id, actor=principal.subject
            )
            if await store.cancel_run(run_id, reason):
                return await _cancelled(run_id)
        manager = platform().jobs.job_manager
        # A paused run with a decided approval waits for its retried job.
        active = {"queued", "running", "paused"}
        if state.execution_status in active and state.job_id is not None:
            if await manager.cancel_job_by_id_async(state.job_id):
                if await store.cancel_run(run_id, reason):
                    return await _cancelled(run_id)
            elif await manager.cancel_job_by_id_async(state.job_id, abort=True):
                await broker().publish(
                    run_id, "cancelling", message="Cancellation requested."
                )
                return {"status": "cancelling"}
        raise HTTPException(409, "run is not cancellable")

    async def _cancelled(run_id: UUID) -> dict[str, str]:
        run = await platform().store.get_run(run_id)
        area().metrics.runs.add(1, {"status": "cancelled"})
        await broker().publish(
            run_id,
            "cancelled",
            message="The run was cancelled.",
            run=run.model_dump(mode="json") if run else None,
        )
        return {"status": "cancelled"}

    @router.post("/runs/{run_id}/decision")
    async def decide(run_id: UUID, request: DecisionRequest) -> dict[str, Any]:
        store = platform().store
        state = await store.run_state(run_id)
        if state is None:
            raise HTTPException(404, "run not found")
        approval = state.approval
        if (
            state.status != "awaiting_approval"
            or approval is None
            or approval.decision is not None
        ):
            raise HTTPException(409, "run is not awaiting approval")
        principal = current_principal()
        try:
            await platform().approvals.decide(
                approval.action_id,
                approve=request.decision == "approve",
                reviewer=principal.subject,
                tenant_id=principal.tenant_id,
                note=request.note,
            )
        except ApprovalAuthorizationError as exc:
            raise HTTPException(403, "you are not allowed to decide this run") from exc
        except ApprovalExpired as exc:
            if await store.requeue_paused(run_id, enqueue=enqueue):
                await broker().publish(
                    run_id, "decision", message="The approval window has closed."
                )
            raise HTTPException(409, "the approval window has closed") from exc
        except InvalidActionState as exc:
            raise HTTPException(409, "the action was already decided") from exc
        run = await store.record_decision(
            run_id, request.decision, request.note, enqueue=enqueue
        )
        if run is None:
            raise HTTPException(409, "run is not awaiting approval")
        area().metrics.decisions.add(1, {"decision": request.decision})
        await broker().publish(
            run_id,
            "decision",
            decision=request.decision,
            decided_by=principal.subject,
            message="Approved; publishing the evidence."
            if request.decision == "approve"
            else "Rejected; the evidence will not be published.",
            run=run.model_dump(mode="json"),
        )
        return {"decision": request.decision, "run": run.model_dump(mode="json")}

    return router
