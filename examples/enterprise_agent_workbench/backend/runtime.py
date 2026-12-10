"""Lifecycle shared by the workbench areas."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from typing import Protocol

from fastapi import APIRouter, HTTPException

from agloom import Observer, PolicyManager
from backend.observability import AppTelemetry


class Closeable(Protocol):
    def close(self) -> None: ...


class Area(Protocol):
    """One feature area: its routes, its lifecycle, and its health report."""

    key: str
    features: list[str]
    router: APIRouter

    def start(self, telemetry: AppTelemetry) -> None: ...

    async def close(self) -> None: ...

    def health(self) -> dict[str, object]: ...


class LazyRunner[R: Closeable]:
    """Owns an area's tool policy and observers and builds its runner on first use.

    The runner (an agent or a wrapper around one) is created on the first
    request that needs a model, so the service starts without credentials.
    """

    def __init__(
        self,
        *,
        metadata: Mapping[str, str],
        policy: Callable[[], PolicyManager],
        build: Callable[[PolicyManager, Sequence[Observer]], R],
    ) -> None:
        self._metadata = dict(metadata)
        self._policy_factory = policy
        self._build = build
        self._lock = asyncio.Lock()
        self._runner: R | None = None
        self.policy: PolicyManager | None = None
        self.observers: tuple[Observer, ...] = ()

    def start(self, telemetry: AppTelemetry) -> None:
        self.observers = telemetry.observers(self._metadata)
        self.policy = self._policy_factory()

    async def get(self) -> R:
        async with self._lock:
            if self.policy is None:
                raise HTTPException(
                    status_code=503, detail="The service is not started"
                )
            if self._runner is None:
                try:
                    self._runner = self._build(self.policy, self.observers)
                except RuntimeError as exc:
                    raise HTTPException(status_code=503, detail=str(exc)) from exc
            return self._runner

    def close(self) -> None:
        """Close the runner, which stops its observers, or stop them directly."""
        runner, policy, observers = self._runner, self.policy, self.observers
        self._runner, self.policy, self.observers = None, None, ()
        with ExitStack() as stack:
            if policy is not None:
                stack.callback(policy.store.close)
            if runner is not None:
                stack.callback(runner.close)
            else:
                for observer in observers:
                    stack.callback(observer.shutdown)
