"""retrievalloom integration: hybrid lexical capability routing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from uuid import uuid4

from retrievalloom import (
    DocumentInput,
    IngestionRequest,
    PurgeRequest,
    RetrievalEngine,
    RetrievalRequest,
    Scope,
    TextRepresentation,
)

from agloom._asynchrony import async_only
from agloom.capabilities.registry import CapabilityDescriptor
from agloom.capabilities.router import (
    AllowAllCapabilities,
    CapabilityFilter,
    CapabilityRouter,
    CapabilitySelection,
)
from agloom.errors import CapabilityError, ConfigurationError
from agloom.integrations._shared import sync_unsupported

_LOGGER = logging.getLogger(__name__)


class RetrievalLoomCapabilityRouter(CapabilityRouter):
    """Select capabilities with a retrievalloom `RetrievalEngine`.

    1. The filter removes capabilities that may not be considered.
    2. The remaining capabilities are indexed once per distinct catalog, in a
       collection of `scope` named after the catalog's fingerprint, so a
       changed catalog never mixes with an old one.
    3. The task is the query; with the default engine, keyword, fuzzy, and
       BM25 search run locally and their rankings are fused. Configure the
       engine with embeddings or a reranker for semantic routing.
    4. At most `max_results` capabilities are selected, best first. When
       nothing matches, every allowed capability is selected (up to
       `max_results`), so a task in unexpected words never loses its tools.

    At most `max_catalogs` catalog collections are kept. Each routing call
    leases its collection; when a new catalog exceeds the bound, the least
    recently used collections that no call is using are purged from the
    engine. An eviction purge failure is logged and retried on a later route
    or by `aclose`.
    A catalog indexed again after eviction gets a new collection, so a purge
    never races a re-index. Bookkeeping is thread-safe and no lock is held
    while the engine works. Applications must respect the engine's own
    concurrency requirements. Concurrent first calls share one ingestion.
    If that attempt fails or is cancelled, another route can retry it.

    The application owns the engine and its lifecycle. Await `aclose` before
    closing the engine: the router rejects new routing calls, waits for
    in-flight engine operations, and purges its own collections. Retrieval is
    asynchronous: run the agent with `ainvoke`, `astream`, or `ainvoke_loop`.

    Args:
        engine: An initialized retrievalloom engine.
        tenant_id: The tenant the capability index belongs to.
        namespace: The namespace of the capability index.
        capability_filter: Visibility filter; admits everything by default.
        max_results: Maximum number of capabilities selected.
        max_catalogs: Maximum number of catalog collections kept.

    Raises:
        ConfigurationError: If `max_results` or `max_catalogs` is not positive.
    """

    def __init__(
        self,
        engine: RetrievalEngine,
        *,
        tenant_id: str = "agloom",
        namespace: str = "capabilities",
        capability_filter: CapabilityFilter | None = None,
        max_results: int = 20,
        max_catalogs: int = 8,
    ) -> None:
        if max_results < 1:
            raise ConfigurationError("max_results must be at least 1")
        if max_catalogs < 1:
            raise ConfigurationError("max_catalogs must be at least 1")
        self._engine = engine
        self._tenant_id = tenant_id
        self._namespace = namespace
        self._filter = capability_filter or AllowAllCapabilities()
        self._max_results = max_results
        self._max_catalogs = max_catalogs
        self._lock = threading.Lock()
        self._catalogs: OrderedDict[str, _Catalog] = OrderedDict()
        self._retired: list[_Catalog] = []
        self._instance_id = uuid4().hex
        self._generation = 0
        self._active = 0
        # Thread-safe futures let callers on different event loops share shutdown.
        self._drained: Future[None] | None = None
        self._close_attempt: Future[list[Exception] | None] | None = None

    @property
    def collections(self) -> tuple[Scope, ...]:
        """The scopes of the catalog collections currently kept, oldest first."""
        with self._lock:
            return tuple(entry.scope for entry in self._catalogs.values())

    @async_only
    def route(
        self, task: str, catalog: Sequence[CapabilityDescriptor]
    ) -> CapabilitySelection:
        """Reject synchronous routing; retrieval is asynchronous."""
        raise sync_unsupported("RetrievalLoomCapabilityRouter")

    async def aroute(
        self, task: str, catalog: Sequence[CapabilityDescriptor]
    ) -> CapabilitySelection:
        """Select the capabilities that best match the task.

        Raises:
            CapabilityError: If RetrievalLoom fails to ingest part of the catalog.
            ConfigurationError: If shutdown has started.
        """
        with self._lock:
            self._require_open()
        allowed = [
            capability
            for capability in catalog
            if self._filter.allows(task, capability)
        ]
        if not allowed or not task.strip():
            return CapabilitySelection(task, tuple(allowed[: self._max_results]))
        entry = self._lease(allowed)
        try:
            try:
                await self._ensure_indexed(entry, allowed)
                result = await self._engine.retrieve(
                    RetrievalRequest(
                        query=task,
                        scope=entry.scope,
                        top_k=min(self._max_results, len(allowed)),
                    )
                )
            finally:
                self._release(entry)
            if failures := await self._purge_retired():
                _LOGGER.warning(
                    "Capability catalog eviction failed; cleanup will be retried",
                    exc_info=ExceptionGroup(
                        "capability collections were not purged", failures
                    ),
                )
        finally:
            self._finish_route()
        selected: list[CapabilityDescriptor] = []
        for evidence in result.evidence:
            for source in evidence.sources:
                capability = allowed[int(source.document_id)]
                if capability not in selected:
                    selected.append(capability)
        if not selected:
            selected = allowed
        return CapabilitySelection(task, tuple(selected[: self._max_results]))

    async def aclose(self) -> None:
        """Stop accepting work, drain active routes, and purge owned collections.

        Concurrent calls share cleanup. If cleanup is cancelled, another caller
        can finish it. Cancellation does not reopen the router. Active routes
        are not cancelled; callers must bound or cancel stalled routes themselves.

        Raises:
            ExceptionGroup: If purges failed; they stay pending and the next
                `aclose` retries them.
        """
        with self._lock:
            if self._drained is None:
                self._drained = Future()
                if not self._active:
                    self._drained.set_result(None)
            drained = self._drained
        await asyncio.shield(asyncio.wrap_future(drained))

        while True:
            with self._lock:
                owner = self._close_attempt is None
                if self._close_attempt is None:
                    self._close_attempt = Future()
                    self._retired.extend(self._catalogs.values())
                    self._catalogs.clear()
                attempt = self._close_attempt
            if owner:
                failures: list[Exception] | None = None
                try:
                    failures = await self._purge_retired()
                finally:
                    with self._lock:
                        if failures is None or failures:
                            self._close_attempt = None
                        attempt.set_result(failures)
            else:
                failures = await asyncio.shield(asyncio.wrap_future(attempt))
            if failures is None:
                continue
            if failures:
                raise ExceptionGroup("capability collections were not purged", failures)
            return

    def _require_open(self) -> None:
        if self._drained is not None:
            raise ConfigurationError("RetrievalLoomCapabilityRouter is closed")

    def _lease(self, catalog: Sequence[CapabilityDescriptor]) -> _Catalog:
        fingerprint = _fingerprint(catalog)
        with self._lock:
            self._require_open()
            entry = self._catalogs.get(fingerprint)
            if entry is None:
                self._generation += 1
                entry = _Catalog(
                    scope=Scope(
                        tenant_id=self._tenant_id,
                        namespace=self._namespace,
                        collection=(
                            f"catalog-{self._instance_id}-{fingerprint}"
                            f"-{self._generation}"
                        ),
                    ),
                    size=len(catalog),
                )
                self._catalogs[fingerprint] = entry
            self._catalogs.move_to_end(fingerprint)
            entry.users += 1
            self._active += 1
            self._evict()
            return entry

    def _release(self, entry: _Catalog) -> None:
        with self._lock:
            entry.users -= 1
            self._evict()

    def _finish_route(self) -> None:
        with self._lock:
            self._active -= 1
            if self._drained is not None and not self._active:
                self._drained.set_result(None)

    def _evict(self) -> None:
        excess = len(self._catalogs) - self._max_catalogs
        for fingerprint, entry in tuple(self._catalogs.items()):
            if excess <= 0:
                return
            if entry.users == 0:
                del self._catalogs[fingerprint]
                self._retired.append(entry)
                excess -= 1

    async def _ensure_indexed(
        self, entry: _Catalog, catalog: Sequence[CapabilityDescriptor]
    ) -> None:
        while True:
            with self._lock:
                owner = entry.indexing is None
                if entry.indexing is None:
                    entry.indexing = Future()
                attempt = entry.indexing
            if owner:
                break
            if await asyncio.shield(asyncio.wrap_future(attempt)):
                return

        try:
            report = await self._engine.ingest(
                IngestionRequest(
                    documents=tuple(
                        DocumentInput(
                            id=str(position),
                            metadata={"capability_name": capability.name},
                            representations=(
                                TextRepresentation(text=_text(capability)),
                            ),
                        )
                        for position, capability in enumerate(catalog)
                    ),
                    scope=entry.scope,
                )
            )
            if failed := report.failed:
                first = failed[0]
                raise CapabilityError(
                    f"RetrievalLoom capability catalog ingestion rejected or failed "
                    f"for {len(failed)} document(s); first failure: "
                    f"{first.document_id!r} ({first.outcome})"
                )
        except BaseException:
            with self._lock:
                entry.indexing = None
                attempt.set_result(False)
            raise
        else:
            attempt.set_result(True)

    async def _purge_retired(self) -> list[Exception]:
        with self._lock:
            retired, self._retired = self._retired, []
        failures: list[Exception] = []
        for position, entry in enumerate(retired):
            try:
                await self._engine.purge(
                    PurgeRequest(
                        document_ids=tuple(str(item) for item in range(entry.size)),
                        scope=entry.scope,
                    )
                )
            except Exception as error:
                failures.append(error)
                with self._lock:
                    self._retired.append(entry)
            except BaseException:
                with self._lock:
                    self._retired.extend(retired[position:])
                raise
        return failures


@dataclass(eq=False)
class _Catalog:
    """One indexed catalog collection and the calls currently using it."""

    scope: Scope
    size: int
    users: int = 0
    indexing: Future[bool] | None = None


def _text(capability: CapabilityDescriptor) -> str:
    aliases = capability.metadata.get("aliases", ())
    words = capability.name.replace("_", " ").replace("-", " ").replace(".", " ")
    return " ".join([capability.name, words, *aliases, capability.description])


def _fingerprint(catalog: Sequence[CapabilityDescriptor]) -> str:
    payload = json.dumps(
        [[capability.name, _text(capability)] for capability in catalog],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:24]
