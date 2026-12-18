"""Declaring and detecting components that can only run asynchronously."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from langchain_core.tools import BaseTool, StructuredTool

from agloom.errors import ConfigurationError

if TYPE_CHECKING:
    from langchain.agents.middleware import AgentMiddleware

_MARKER = "__agloom_async_only__"
_MAX_UNWRAP = 32
_MIDDLEWARE_HOOKS = (
    ("before_agent", "abefore_agent"),
    ("before_model", "abefore_model"),
    ("after_model", "aafter_model"),
    ("after_agent", "aafter_agent"),
    ("wrap_model_call", "awrap_model_call"),
    ("wrap_tool_call", "awrap_tool_call"),
)


def async_only[T](target: T) -> T:
    """Declare that a function, method, or class can only run asynchronously.

    Synchronous agent APIs (`invoke`, `invoke_loop`, `stream`, `resume`, and
    `execute_capability`) reject a component carrying this declaration before
    any work starts, so a run never fails halfway, and a consequential call
    never leaves a recorded action behind. Decorate the synchronous entry point
    that only raises (a tool's `func` or `_run`, a router's `route`, a
    middleware hook) or the whole class.

    Most asynchronous components are detected without it: coroutine functions,
    `StructuredTool`s without `func`, and middleware that implements only the
    asynchronous form of a hook. Declare it where a synchronous method exists
    but cannot work.

    Raises:
        ConfigurationError: If the target does not accept attributes, such as a
            bound method; decorate the function or the class instead.
    """
    try:
        setattr(target, _MARKER, True)
    except (AttributeError, TypeError) as error:
        raise ConfigurationError(
            f"cannot declare {target!r} asynchronous-only; decorate its function "
            "or its class instead"
        ) from error
    return target


def declared_async_only(target: Any) -> bool:
    """Return whether the target, or what it wraps, is declared `async_only`."""
    for _ in range(_MAX_UNWRAP):
        if getattr(target, _MARKER, False) is True:
            return True
        if isinstance(target, functools.partial):
            target = target.func
            continue
        wrapped = getattr(target, "__wrapped__", None)
        if wrapped is None or wrapped is target:
            return False
        target = wrapped
    return False


def _coroutine(func: Any) -> bool:
    for _ in range(_MAX_UNWRAP):
        if inspect.iscoroutinefunction(func):
            return True
        if isinstance(func, functools.partial):
            func = func.func
            continue
        wrapped = getattr(func, "__wrapped__", None)
        if wrapped is None or wrapped is func:
            return False
        func = wrapped
    return False


def _cannot_run(func: Any) -> bool:
    return declared_async_only(func) or _coroutine(func)


def runs_only_asynchronously(capability: Any) -> bool:
    """Return whether a synchronous call of the capability cannot start.

    Checked before a consequential call is recorded, so a call that could never
    run leaves no action with an unknown outcome behind. Recognizes the
    `async_only` declaration on the object, its class, or its synchronous entry
    point (through `functools.wraps` and `functools.partial`), coroutine entry
    points, `StructuredTool`s without `func`, and objects offering only
    `ainvoke`.
    """
    if declared_async_only(capability) or declared_async_only(type(capability)):
        return True
    if isinstance(capability, StructuredTool):
        if capability.func is None:
            return capability.coroutine is not None
        return _cannot_run(capability.func)
    if isinstance(capability, BaseTool):
        kind = type(capability)
        return _cannot_run(kind._run) or _cannot_run(kind.invoke)
    invoke = getattr(capability, "invoke", None)
    if callable(invoke):
        return _cannot_run(invoke)
    if not callable(capability):
        return callable(getattr(capability, "ainvoke", None))
    if inspect.isroutine(capability) or isinstance(capability, functools.partial):
        return _cannot_run(capability)
    return _cannot_run(type(capability).__call__)


def middleware_runs_only_asynchronously(middleware: AgentMiddleware[Any, Any]) -> bool:
    """Return whether a synchronous run cannot pass through the middleware.

    True when the middleware or its class is declared `async_only`, a
    synchronous hook is declared `async_only` or is a coroutine, or a hook is
    implemented only in its asynchronous form.
    """
    from langchain.agents.middleware import AgentMiddleware

    kind = type(middleware)
    if declared_async_only(middleware) or declared_async_only(kind):
        return True
    for sync, asynchronous in _MIDDLEWARE_HOOKS:
        sync_hook = getattr(kind, sync)
        if _cannot_run(sync_hook):
            return True
        inherited = getattr(AgentMiddleware, asynchronous)
        if sync_hook is getattr(AgentMiddleware, sync) and (
            getattr(kind, asynchronous) is not inherited
        ):
            return True
    return False


def component_runs_only_asynchronously(component: Any, methods: Iterable[str]) -> bool:
    """Return whether the component, or one of its synchronous methods, is async-only.

    True when the component or its class is declared `async_only`, or one of
    the named synchronous methods is declared `async_only` or is a coroutine.
    """
    if component is None:
        return False
    kind = type(component)
    if declared_async_only(component) or declared_async_only(kind):
        return True
    return any(_cannot_run(getattr(kind, name, None)) for name in methods)
