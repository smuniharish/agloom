"""retrievalloom integration: hybrid lexical capability routing."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence

from retrievalloom import (
    DocumentInput,
    IngestionRequest,
    RetrievalEngine,
    RetrievalRequest,
    Scope,
    TextRepresentation,
)

from agloom.capabilities.registry import CapabilityDescriptor
from agloom.capabilities.router import (
    AllowAllCapabilities,
    CapabilityFilter,
    CapabilityRouter,
    CapabilitySelection,
)
from agloom.errors import ConfigurationError
from agloom.integrations._shared import async_only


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

    The application owns the engine and its lifecycle. Retrieval is
    asynchronous: run the agent with `ainvoke`, `astream`, or `ainvoke_loop`.

    Args:
        engine: An initialized retrievalloom engine.
        tenant_id: The tenant the capability index belongs to.
        namespace: The namespace of the capability index.
        capability_filter: Visibility filter; admits everything by default.
        max_results: Maximum number of capabilities selected.

    Raises:
        ConfigurationError: If `max_results` is not positive.
    """

    def __init__(
        self,
        engine: RetrievalEngine,
        *,
        tenant_id: str = "agloom",
        namespace: str = "capabilities",
        capability_filter: CapabilityFilter | None = None,
        max_results: int = 20,
    ) -> None:
        if max_results < 1:
            raise ConfigurationError("max_results must be at least 1")
        self._engine = engine
        self._tenant_id = tenant_id
        self._namespace = namespace
        self._filter = capability_filter or AllowAllCapabilities()
        self._max_results = max_results
        self._indexed: set[str] = set()
        self._lock = asyncio.Lock()

    def route(
        self, task: str, catalog: Sequence[CapabilityDescriptor]
    ) -> CapabilitySelection:
        """Reject synchronous routing; retrieval is asynchronous."""
        raise async_only("RetrievalLoomCapabilityRouter")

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
        scope = await self._index(allowed)
        result = await self._engine.retrieve(
            RetrievalRequest(
                query=task, scope=scope, top_k=min(self._max_results, len(allowed))
            )
        )
        selected: list[CapabilityDescriptor] = []
        for evidence in result.evidence:
            for source in evidence.sources:
                capability = allowed[int(source.document_id)]
                if capability not in selected:
                    selected.append(capability)
        if not selected:
            selected = allowed
        return CapabilitySelection(task, tuple(selected[: self._max_results]))

    async def _index(self, catalog: Sequence[CapabilityDescriptor]) -> Scope:
        fingerprint = _fingerprint(catalog)
        scope = Scope(
            tenant_id=self._tenant_id,
            namespace=self._namespace,
            collection=f"catalog-{fingerprint}",
        )
        async with self._lock:
            if fingerprint not in self._indexed:
                await self._engine.ingest(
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
                        scope=scope,
                    )
                )
                self._indexed.add(fingerprint)
        return scope


def _text(capability: CapabilityDescriptor) -> str:
    aliases = capability.metadata.get("aliases") or ()
    words = capability.name.replace("_", " ").replace("-", " ").replace(".", " ")
    return " ".join(
        [capability.name, words, *map(str, aliases), capability.description]
    )


def _fingerprint(catalog: Sequence[CapabilityDescriptor]) -> str:
    payload = json.dumps(
        [[capability.name, _text(capability)] for capability in catalog],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:24]
