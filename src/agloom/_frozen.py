"""Deeply immutable copies of JSON-like data held by public contracts."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, NoReturn


def _immutable(self: object, *args: Any, **kwargs: Any) -> NoReturn:
    raise TypeError(f"{type(self).__name__} is immutable")


class FrozenDict(dict[Any, Any]):
    """A read-only `dict`; still JSON-serializable and equal to plain dicts."""

    __slots__ = ()
    __setitem__ = _immutable
    __delitem__ = _immutable
    __ior__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable

    def __reduce__(self) -> tuple[type[FrozenDict], tuple[dict[Any, Any]]]:
        return type(self), (dict(self),)


class FrozenList(list[Any]):
    """A read-only `list`; still JSON-serializable and equal to plain lists."""

    __slots__ = ()
    __setitem__ = _immutable
    __delitem__ = _immutable
    __iadd__ = _immutable
    __imul__ = _immutable
    append = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    clear = _immutable
    sort = _immutable
    reverse = _immutable

    def __reduce__(self) -> tuple[type[FrozenList], tuple[list[Any]]]:
        return type(self), (list(self),)


def freeze(value: Any) -> Any:
    """Return a deeply immutable copy of mappings, lists, tuples, and sets.

    Other values are returned as they are: they are either immutable scalars or
    application objects whose mutability the application owns.
    """
    if isinstance(value, FrozenDict | FrozenList | frozenset):
        return value
    if isinstance(value, Mapping):
        return FrozenDict({key: freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return FrozenList(freeze(item) for item in value)
    if isinstance(value, tuple) and not hasattr(value, "_fields"):
        return tuple(freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(value)
    return value


def frozen_mapping(value: Mapping[Any, Any]) -> Mapping[Any, Any]:
    """Return a read-only view of a deeply immutable copy of a mapping."""
    return MappingProxyType({key: freeze(item) for key, item in value.items()})
