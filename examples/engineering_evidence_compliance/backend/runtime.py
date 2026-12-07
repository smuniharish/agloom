"""Composition of the application: shared telemetry and storage, both areas.

The compliance audits and change investigations areas share one set of
observers and OpenTelemetry providers, one PostgreSQL pool, one agentbarrier
store, and one embedding model; each area owns its MCP servers, policy, index,
and agent.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from agentbarrier.runtime import PostgresRuntimeStore
from langchain_ollama import OllamaEmbeddings

from .changes import mcp_servers as changes_servers
from .changes import runtime as changes_runtime
from .common import chat_model
from .compliance import mcp_servers as compliance_servers
from .compliance import runtime as compliance_runtime
from .egress import EgressProxy, ProxiedProbe
from .observability import AppTelemetry, start_telemetry
from .settings import Settings
from .stores import open_pool


@dataclass
class Runtime:
    """Both running feature areas and the telemetry they share."""

    settings: Settings
    telemetry: AppTelemetry
    compliance: compliance_runtime.Runtime
    changes: changes_runtime.Runtime


@asynccontextmanager
async def production_runtime() -> AsyncIterator[Runtime]:
    """Run both areas against PostgreSQL, Ollama, and the npm MCP servers.

    The browsers of both areas reach the network only through one egress proxy
    that enforces the outbound URL policy.
    """
    settings = Settings.from_environment()
    telemetry = start_telemetry(settings)
    async with AsyncExitStack() as stack:
        stack.callback(telemetry.shutdown)
        policy = settings.url_policy()
        proxy = await stack.enter_async_context(EgressProxy(policy))
        probe = ProxiedProbe(proxy.url)
        embeddings = OllamaEmbeddings(
            model=settings.embedding_model, base_url=settings.ollama_url
        )
        pool = await asyncio.to_thread(open_pool, settings.database_url)
        stack.callback(pool.close)
        policy_store = await asyncio.to_thread(
            PostgresRuntimeStore,
            settings.database_url,
            schema="agentbarrier",
            create_schema=True,
            migrate=True,
        )
        stack.callback(policy_store.close)
        compliance_backends = await asyncio.to_thread(
            compliance_runtime.postgres_backends, pool, policy_store, embeddings
        )
        changes_backends = await asyncio.to_thread(
            changes_runtime.postgres_backends, pool, policy_store, embeddings
        )
        audits = await stack.enter_async_context(
            compliance_runtime.open_runtime(
                settings,
                compliance_backends,
                model=chat_model(settings, timeout=90),
                mcp_targets=compliance_servers.server_targets(settings, proxy.url),
                telemetry=telemetry,
                check_url=lambda url: policy.follow(url, probe),
            )
        )
        investigations = await stack.enter_async_context(
            changes_runtime.open_runtime(
                settings,
                changes_backends,
                model=chat_model(settings, timeout=120),
                embeddings=embeddings,
                mcp_targets=changes_servers.server_targets(settings, proxy.url),
                telemetry=telemetry,
            )
        )
        yield Runtime(
            settings=settings,
            telemetry=telemetry,
            compliance=audits,
            changes=investigations,
        )
