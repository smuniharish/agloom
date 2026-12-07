"""Product area HTTP routes, mounted under `/api/product`.

Projects with acceptance criteria, tasks, bounded build runs with live events,
evidence, release approvals and reconciliations, and artifact search.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any
from uuid import UUID

from agentbarrier import Decision
from agentbarrier.errors import (
    ApprovalAuthorizationError,
    ApprovalExpired,
    InvalidActionState,
    RuntimeStoreError,
)
from agentbarrier.runtime import RuntimeReconciliation
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from ..auth import current_principal
from ..config import APP_ROOT
from ..streaming import event_stream_response
from .governance import (
    POLICY_NAMESPACE,
    reconciliation_refusal,
    reviewer,
    with_decision,
)
from .mcp import PLAYWRIGHT_SERVER_ID
from .models import (
    ACTIVE_RUN_STATUSES,
    Approval,
    ApprovalDecision,
    LoopRun,
    Project,
    ProjectCreate,
    ReconciliationDecision,
    Task,
    TaskCreate,
)
from .services import StudioServices

PREFIX = "/api/product"
SEED_SPEC = APP_ROOT / "seed" / "product_spec.json"
_DECIDED = {"approved", "succeeded"}


def studio(request: Request) -> StudioServices:
    return request.app.state.product


def health(services: StudioServices) -> dict[str, Any]:
    """The Product area's part of `/api/health`."""
    return {
        "runs_agents": services.settings.embedded_worker,
        "mcp_servers": [PLAYWRIGHT_SERVER_ID]
        if services.settings.browser_validation
        else [],
        "policy": {"namespace": POLICY_NAMESPACE, "version": services.policy.version},
    }


async def ready(services: StudioServices) -> None:
    """Raise unless the Product store and the job queue answer."""
    await asyncio.to_thread(services.store.ping)
    if not await services.jobs.ping():
        raise ConnectionError("job queue unavailable")


def _seed(services: StudioServices) -> None:
    store = services.store
    if store.list_projects() or not SEED_SPEC.is_file():
        return
    store.create_project(
        ProjectCreate.model_validate_json(Path(SEED_SPEC).read_text(encoding="utf-8"))
    )


def create_router() -> APIRouter:
    router = APIRouter(prefix=PREFIX, tags=["product"])

    @router.get("/projects", response_model=list[Project])
    def projects(request: Request) -> list[Project]:
        services_ = studio(request)
        _seed(services_)
        return services_.store.list_projects()

    @router.post("/projects", response_model=Project)
    def create_project(request: Request, payload: ProjectCreate) -> Project:
        return studio(request).store.create_project(payload)

    @router.get("/projects/{project_id}", response_model=Project)
    def project(request: Request, project_id: UUID) -> Project:
        value = studio(request).store.get_project(project_id)
        if value is None:
            raise HTTPException(404, "project not found")
        return value

    @router.post("/projects/{project_id}/tasks", response_model=Task)
    def create_task(request: Request, project_id: UUID, payload: TaskCreate) -> Task:
        try:
            return studio(request).store.create_task(project_id, payload)
        except LookupError as exc:
            raise HTTPException(404, "project not found") from exc

    @router.post("/tasks/{task_id}/run", response_model=LoopRun, status_code=202)
    async def run_task(
        request: Request,
        task_id: UUID,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> LoopRun:
        services_ = studio(request)
        try:
            run, created = await services_.store.schedule_run(
                task_id,
                idempotency_key=idempotency_key,
                enqueue=services_.jobs.enqueue_run,
            )
        except LookupError as exc:
            raise HTTPException(404, "task not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if created:
            await asyncio.to_thread(
                services_.events.publish,
                run.id,
                "queued",
                message="Bounded build accepted and queued.",
                run=run.model_dump(mode="json"),
            )
        return run

    @router.get("/runs/{run_id}", response_model=LoopRun)
    def get_run(request: Request, run_id: UUID) -> LoopRun:
        value = studio(request).store.get_run(run_id)
        if value is None:
            raise HTTPException(404, "run not found")
        return value

    @router.get("/runs/{run_id}/events")
    def stream_run(
        request: Request,
        run_id: UUID,
        last_event_id: int = Header(default=0, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        services_ = studio(request)
        if services_.store.get_run(run_id) is None:
            raise HTTPException(404, "run not found")
        return event_stream_response(
            services_.events.stream(
                run_id, principal=current_principal(), after=max(last_event_id, 0)
            )
        )

    @router.post("/runs/{run_id}/cancel", status_code=202)
    async def cancel_run(request: Request, run_id: UUID) -> dict[str, str]:
        services_ = studio(request)
        store = services_.store
        run = await asyncio.to_thread(store.get_run, run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        if run.status not in ACTIVE_RUN_STATUSES:
            raise HTTPException(409, "run is not cancellable")
        if run.status == "awaiting_reconciliation":
            raise HTTPException(
                409,
                "a release outcome is unknown; reconcile it before cancelling the run",
            )
        if run.status == "awaiting_approval":
            await asyncio.to_thread(
                _reject_pending, services_, run, "the run was cancelled"
            )
            return {"status": await _end_run(services_, run, "cancelled", {})}
        job_id = await asyncio.to_thread(store.run_job_id, run_id)
        outcome = await services_.jobs.cancel(job_id) if job_id else "finished"
        if outcome == "cancelled":
            return {"status": await _end_run(services_, run, "cancelled", {})}
        if outcome == "aborting":
            await asyncio.to_thread(
                services_.events.publish,
                run_id,
                "cancelling",
                message="Cancellation requested; the agent stops at its next step.",
            )
            return {"status": "cancelling"}
        raise HTTPException(409, "run is not cancellable")

    @router.get("/runs/{run_id}/evidence")
    def evidence(request: Request, run_id: UUID) -> list[Any]:
        store = studio(request).store
        if store.get_run(run_id) is None:
            raise HTTPException(404, "run not found")
        return store.evidence_for_run(run_id)

    @router.get("/runs/{run_id}/approvals", response_model=list[Approval])
    def approvals(request: Request, run_id: UUID) -> list[Approval]:
        services_ = studio(request)
        run = services_.store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        return [_current(services_, approval) for approval in run.approvals]

    @router.post("/runs/{run_id}/approvals/{action_id}", response_model=LoopRun)
    async def decide(
        request: Request, run_id: UUID, action_id: str, payload: ApprovalDecision
    ) -> LoopRun:
        services_ = studio(request)
        store = services_.store
        principal = current_principal()
        run = await asyncio.to_thread(store.get_run, run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        if not any(
            item.action_id == action_id and item.kind == "approval"
            for item in run.approvals
        ):
            raise HTTPException(404, "approval not found")
        if run.status != "awaiting_approval":
            raise HTTPException(409, "the run is not awaiting approval")
        decision = (
            Decision.APPROVE if payload.decision == "approve" else Decision.REJECT
        )
        try:
            await asyncio.to_thread(
                services_.policy_store.decide_authorized,
                action_id,
                decision,
                authorization=reviewer(
                    principal,
                    separate_approver=services_.settings.require_separate_approver,
                ),
                reason=payload.reason,
            )
        except ApprovalAuthorizationError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (ApprovalExpired, InvalidActionState) as exc:
            raise HTTPException(409, str(exc)) from exc
        await asyncio.to_thread(
            services_.events.publish,
            run_id,
            "approval_decided",
            action_id=action_id,
            decision=payload.decision,
            decided_by=principal.subject,
            message=f"Release {payload.decision}d by {principal.subject}.",
        )
        if decision is Decision.REJECT:
            await _end_run(
                services_,
                run,
                "rejected",
                {"rejected_by": principal.subject, "reason": payload.reason},
            )
        else:
            current = [_current(services_, item) for item in run.approvals]
            if all(item.status in _DECIDED for item in current):
                with contextlib.suppress(ValueError):
                    await store.requeue_run(run_id, enqueue=services_.jobs.enqueue_run)
                    await asyncio.to_thread(
                        services_.events.publish,
                        run_id,
                        "queued",
                        message="Release approved; the run resumes from its checkpoint.",
                    )
        updated = await asyncio.to_thread(store.get_run, run_id)
        assert updated is not None
        return updated

    @router.post("/runs/{run_id}/reconciliations/{action_id}", response_model=LoopRun)
    async def reconcile(
        request: Request,
        run_id: UUID,
        action_id: str,
        payload: ReconciliationDecision,
    ) -> LoopRun:
        """Record whether a release whose tool raised took effect, then resume."""
        services_ = studio(request)
        store = services_.store
        principal = current_principal()
        run = await asyncio.to_thread(store.get_run, run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        if not any(
            item.action_id == action_id and item.kind == "reconciliation"
            for item in run.approvals
        ):
            raise HTTPException(404, "reconciliation not found")
        if run.status != "awaiting_reconciliation":
            raise HTTPException(409, "the run is not awaiting reconciliation")
        policy_store = services_.policy_store
        try:
            action = await asyncio.to_thread(policy_store.get_action, action_id)
        except RuntimeStoreError as exc:
            raise HTTPException(404, "reconciliation not found") from exc
        refusal = reconciliation_refusal(
            action,
            principal,
            separate_approver=services_.settings.require_separate_approver,
        )
        if refusal is not None:
            raise HTTPException(403, refusal)
        committed = payload.outcome == "committed"
        result = (
            payload.result
            if payload.result is not None
            else {"reconciled": "committed", "reason": payload.reason}
        )
        try:
            await asyncio.to_thread(
                policy_store.reconcile,
                action_id,
                RuntimeReconciliation(payload.outcome),
                resolved_by=principal.subject,
                reason=payload.reason,
                result=result if committed else None,
            )
        except InvalidActionState as exc:
            raise HTTPException(409, str(exc)) from exc
        await asyncio.to_thread(
            services_.events.publish,
            run_id,
            "reconciled",
            action_id=action_id,
            outcome=payload.outcome,
            reconciled_by=principal.subject,
            message=(
                f"{principal.subject} recorded that the release "
                f"{'took effect' if committed else 'did not take effect'}."
            ),
        )
        current = [_current(services_, item) for item in run.approvals]
        if all(item.status != "unknown" for item in current):
            with contextlib.suppress(ValueError):
                await store.requeue_run(run_id, enqueue=services_.jobs.enqueue_run)
                await asyncio.to_thread(
                    services_.events.publish,
                    run_id,
                    "queued",
                    message=(
                        "Release outcome reconciled; the run resumes from its "
                        "checkpoint."
                    ),
                )
        updated = await asyncio.to_thread(store.get_run, run_id)
        assert updated is not None
        return updated

    @router.get("/projects/{project_id}/artifacts/search")
    def search(
        request: Request,
        project_id: UUID,
        q: str = Query(min_length=1, max_length=500),
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        store = studio(request).store
        if store.get_project(project_id) is None:
            raise HTTPException(404, "project not found")
        return store.search_artifacts(project_id, q, min(max(limit, 1), 20))

    return router


def _current(services: StudioServices, approval: Approval) -> Approval:
    try:
        return with_decision(
            approval, services.policy_store.get_action(approval.action_id)
        )
    except RuntimeStoreError:
        return approval


def _reject_pending(services: StudioServices, run: LoopRun, reason: str) -> None:
    principal = current_principal()
    for approval in run.approvals:
        if _current(services, approval).status != "pending":
            continue
        with contextlib.suppress(ApprovalExpired, InvalidActionState):
            services.policy_store.decide(
                approval.action_id,
                Decision.REJECT,
                decided_by=principal.subject,
                reason=reason,
            )


async def _end_run(
    services: StudioServices, run: LoopRun, status: str, result: dict[str, Any]
) -> str:
    """End a run that no job is executing, then let a worker discard its state."""
    principal = current_principal()
    proof = run.proof.model_copy(update={"termination_reason": status})
    finished = await asyncio.to_thread(
        services.store.finish_run, run.id, status, proof, result
    )
    await asyncio.to_thread(
        services.events.publish,
        run.id,
        status,
        message="Run cancelled." if status == "cancelled" else "Release rejected.",
        run=finished.model_dump(mode="json") if finished else None,
    )
    await services.jobs.enqueue_discard(run.id, principal)
    return status
