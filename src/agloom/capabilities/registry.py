"""Capability descriptors and the agent-local capability catalog."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agloom._frozen import frozen_mapping
from agloom.errors import CapabilityResolutionError, ConfigurationError


class CapabilityKind(StrEnum):
    """Where a capability comes from."""

    TOOL = "tool"
    APPLICATION = "application"
    MCP = "mcp"


@dataclass(frozen=True)
class CapabilityDescriptor:
    """One discoverable capability and the object that implements it.

    A descriptor is an immutable contract: its metadata is deeply copied and
    read-only, so neither the mapping passed in nor the one returned can
    change it. `value` is the application's object and stays as given.

    Attributes:
        name: Stable, unique capability name.
        description: What the capability does; used for routing and analysis.
        kind: The capability source, as a `CapabilityKind` or its value.
        value: The implementing object (a LangChain tool, an application
            service, or an MCP capability handle).
        provider: The component that supplied the capability.
        metadata: Read-only routing metadata. `aliases` (a string or a
            sequence of strings; `None` means none) is normalized to a tuple
            of strings.

    Raises:
        ConfigurationError: If a field is blank, of the wrong type, or `kind`
            is not a `CapabilityKind`.
    """

    name: str
    description: str
    kind: CapabilityKind
    value: Any = field(repr=False, compare=False)
    provider: str = "application"
    metadata: Mapping[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        for label in ("name", "description", "provider"):
            if not isinstance(getattr(self, label), str):
                raise ConfigurationError(f"capability {label} must be a string")
        name = self.name.strip()
        provider = self.provider.strip()
        if not name:
            raise ConfigurationError("capability name must not be blank")
        if not provider:
            raise ConfigurationError("capability provider must not be blank")
        try:
            kind = CapabilityKind(self.kind)
        except ValueError:
            raise ConfigurationError(
                f"capability {name!r} has an unknown kind {self.kind!r}; expected "
                f"one of {[kind.value for kind in CapabilityKind]}"
            ) from None
        if not isinstance(self.metadata, Mapping):
            raise ConfigurationError(f"capability {name!r} metadata must be a mapping")
        metadata = dict(self.metadata)
        if "aliases" in metadata:
            metadata["aliases"] = _aliases(name, metadata["aliases"])
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "description", self.description.strip())
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "metadata", frozen_mapping(metadata))

    @property
    def model_callable(self) -> bool:
        """Whether the model can call this capability as a tool."""
        return self.kind is CapabilityKind.TOOL or (
            self.kind is CapabilityKind.MCP and self.metadata.get("mcp_type") == "tool"
        )


def _aliases(name: str, value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    items = (value,) if isinstance(value, str) else value
    if isinstance(items, Mapping) or not isinstance(items, Iterable):
        raise ConfigurationError(
            f"capability {name!r} aliases must be a string or a sequence of strings"
        )
    aliases: list[str] = []
    for alias in items:
        if not isinstance(alias, str):
            raise ConfigurationError(
                f"capability {name!r} aliases must be strings, not {alias!r}"
            )
        if alias.strip() and alias.strip() not in aliases:
            aliases.append(alias.strip())
    return tuple(aliases)


class CapabilityRegistry(ABC):
    """A catalog of capabilities shared by routing, analysis, and execution."""

    @abstractmethod
    def register(self, descriptor: CapabilityDescriptor) -> None:
        """Register one descriptor.

        Raises:
            ConfigurationError: If the name is already registered.
        """

    @abstractmethod
    def descriptor(self, name: str) -> CapabilityDescriptor:
        """Return one descriptor by its exact name.

        Raises:
            CapabilityResolutionError: If no capability has the name.
        """

    @abstractmethod
    def descriptors(self) -> tuple[CapabilityDescriptor, ...]:
        """Return a snapshot of every registered descriptor."""

    def resolve(self, name: str) -> Any:
        """Return the object that implements a capability."""
        return self.descriptor(name).value

    @property
    def names(self) -> tuple[str, ...]:
        """The registered capability names, in registration order."""
        return tuple(descriptor.name for descriptor in self.descriptors())


class InMemoryCapabilityRegistry(CapabilityRegistry):
    """A thread-safe, process-local capability catalog."""

    def __init__(self, descriptors: Iterable[CapabilityDescriptor] = ()) -> None:
        self._lock = threading.Lock()
        self._descriptors: dict[str, CapabilityDescriptor] = {}
        for descriptor in descriptors:
            self.register(descriptor)

    def register(self, descriptor: CapabilityDescriptor) -> None:
        """Register one descriptor, rejecting duplicate names."""
        with self._lock:
            if descriptor.name in self._descriptors:
                raise ConfigurationError(
                    f"capability {descriptor.name!r} is already registered"
                )
            self._descriptors[descriptor.name] = descriptor

    def descriptor(self, name: str) -> CapabilityDescriptor:
        """Return one descriptor by its exact name."""
        with self._lock:
            descriptor = self._descriptors.get(name)
        if descriptor is None:
            raise CapabilityResolutionError(f"capability {name!r} is not registered")
        return descriptor

    def descriptors(self) -> tuple[CapabilityDescriptor, ...]:
        """Return a snapshot of every registered descriptor."""
        with self._lock:
            return tuple(self._descriptors.values())
