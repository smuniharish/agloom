"""retrievalloom integration: hybrid lexical capability routing."""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass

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
from agloom.errors import ConfigurationError
from agloom.integrations._shared import sync_unsupported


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
    engine. A purge that fails is retried on the next eviction or by `aclose`.
    A catalog indexed again after eviction gets a new collection, so a purge
    never races a re-index. Bookkeeping is thread-safe and no lock is held
    while the engine works, so one router can serve concurrent calls on any
    event loop; concurrent first calls for the same catalog may both ingest
    it, which retrievalloom treats as an unchanged redelivery.

    The application owns the engine and its lifecycle; call `aclose` before
    closing the engine to remove the router's collections. Retrieval is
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
        self._generation = 0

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
        """Select the capabilities that best match the task."""
        allowed = [
            capability
            for capability in catalog
            if self._filter.allows(task, capability)
        ]
        if not allowed or not task.strip():
            return CapabilitySelection(task, tuple(allowed[: self._max_results]))
        entry = self._lease(allowed)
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
        await self._purge_retired()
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
        """Purge every collection no call is using, retrying failed purges.

        Raises:
            ExceptionGroup: If purges failed; they stay pending and the next
                `aclose` retries them.
        """
        with self._lock:
            for fingerprint, entry in tuple(self._catalogs.items()):
                if entry.users == 0:
                    del self._catalogs[fingerprint]
                    self._retired.append(entry)
        failures = await self._purge_retired()
        if failures:
            raise ExceptionGroup("capability collections were not purged", failures)

    def _lease(self, catalog: Sequence[CapabilityDescriptor]) -> _Catalog:
        fingerprint = _fingerprint(catalog)
        with self._lock:
            entry = self._catalogs.get(fingerprint)
            if entry is None:
                self._generation += 1
                entry = _Catalog(
                    scope=Scope(
                        tenant_id=self._tenant_id,
                        namespace=self._namespace,
                        collection=f"catalog-{fingerprint}-{self._generation}",
                    ),
                    size=len(catalog),
                )
                self._catalogs[fingerprint] = entry
            self._catalogs.move_to_end(fingerprint)
            entry.users += 1
            self._evict()
            return entry

    def _release(self, entry: _Catalog) -> None:
        with self._lock:
            entry.users -= 1
            self._evict()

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
        if entry.indexed:
            return
        await self._engine.ingest(
            IngestionRequest(
                documents=tuple(
                    DocumentInput(
                        id=str(position),
                        metadata={"capability_name": capability.name},
                        representations=(TextRepresentation(text=_text(capability)),),
                    )
                    for position, capability in enumerate(catalog)
                ),
                scope=entry.scope,
            )
        )
        entry.indexed = True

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
    indexed: bool = False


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
