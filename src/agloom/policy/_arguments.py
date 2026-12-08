"""The arguments a governed tool call actually runs with."""

from __future__ import annotations

import copy
import inspect
import json
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any, cast

from jsonschema.validators import validator_for
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import (
    AliasChoices,
    AliasPath,
    BaseModel,
    PydanticUserError,
    ValidationError,
    create_model,
    model_validator,
)
from pydantic.fields import FieldInfo

_MAX_PROBLEMS = 5
_UNSUPPORTED = "the tool's argument schema is not a Pydantic v2 model or a JSON schema"
_INFERRED = (
    "the tool declares no argument schema, and its signature takes variadic or "
    "RunnableConfig parameters; declare an args_schema"
)
_VARIADIC = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
_ASYNC_ONLY = "__agloom_async_only__"


def mark_async_only[F: Callable[..., Any]](func: F) -> F:
    """Mark the synchronous function of a tool as a stub that only raises."""
    setattr(func, _ASYNC_ONLY, True)
    return func


def runs_only_asynchronously(capability: Any) -> bool:
    """Return whether a synchronous call of the capability cannot start.

    Checked before a consequential call is recorded, so a call that could never
    run leaves no action with an unknown outcome behind.
    """
    if isinstance(capability, StructuredTool):
        func = capability.func
        if func is None:
            return capability.coroutine is not None
        return bool(getattr(func, _ASYNC_ONLY, False))
    if isinstance(capability, BaseTool) or callable(
        getattr(capability, "invoke", None)
    ):
        return False
    return inspect.iscoroutinefunction(capability) or inspect.iscoroutinefunction(
        type(capability).__call__
    )


class InvalidArguments(ValueError):
    """The arguments of a tool call do not match the tool's schema."""


@dataclass(frozen=True)
class CallArguments:
    """Validated arguments of one tool call.

    Attributes:
        values: The input to pass on to the tool. For Pydantic schemas this is
            a dict-compatible wrapper whose ``copy`` returns the validated
            model instance to LangChain's tool-call adapter. Other schemas
            receive validated values directly.
        policy: The arguments the tool runs with, as JSON: what the policy
            evaluates and records.
    """

    values: Any
    policy: dict[str, Any]


class _ValidatedArguments(dict[str, Any]):
    """Keep JSON arguments visible while forwarding one validated model."""

    def __init__(
        self,
        model: BaseModel,
        fields: tuple[str, ...],
        schema: type[BaseModel],
        injected: frozenset[str],
        model_handoff: bool,
    ) -> None:
        super().__init__((name, getattr(model, name)) for name in fields)
        self._model = model
        self._schema = schema
        self._injected = injected
        self._model_handoff = model_handoff

    def copy(self) -> Any:
        """Return the validated instance when LangChain unwraps a tool call."""
        return self._model if self._model_handoff else dict(self)


_CURRENT_ARGUMENTS: ContextVar[_ValidatedArguments | None] = ContextVar(
    "agloom_validated_tool_arguments", default=None
)


@contextmanager
def use_validated_arguments(raw: Any) -> Generator[None, None, None]:
    """Make the current policy-validated model available during tool parsing."""
    if not isinstance(raw, _ValidatedArguments):
        yield
        return
    token = _CURRENT_ARGUMENTS.set(raw)
    try:
        yield
    finally:
        _CURRENT_ARGUMENTS.reset(token)


def tool_with_validated_arguments(tool: BaseTool, raw: Any) -> BaseTool:
    """Return a per-call tool copy that reuses the policy-validated model."""
    if not isinstance(raw, _ValidatedArguments):
        return tool
    schema = _reuse_validated(_validating(raw._schema, raw._injected))
    return tool.model_copy(update={"args_schema": schema})


def call_arguments(tool: BaseTool, raw: Any) -> CallArguments:
    """Validate arguments against the tool's schema, as invoking the tool would.

    A declared Pydantic argument model validates with its validators, settings,
    and defaults, then the validated model instance is passed on to LangChain.
    This avoids re-running stateful validators after the policy decision.
    Arguments LangChain injects later, such as the tool call id or graph state,
    are not part of the policy call.

    Tools whose schema is inferred from their signature, and JSON schemas, are
    not validated by LangChain, so their validated values are passed on: JSON
    schemas are checked strictly and their top-level defaults filled in, so a
    server cannot convert a value the policy never saw.

    Raises:
        InvalidArguments: If the arguments do not match the schema, or the tool
            declares no schema the policy can interpret.
    """
    schema = tool.args_schema
    if isinstance(schema, Mapping):
        return _json_schema_arguments(schema, raw)
    call_schema = _call_schema(tool)
    fields = tuple(call_schema.model_fields)
    full_schema = cast(type[BaseModel], tool.get_input_schema())
    injected = frozenset(full_schema.model_fields) - set(fields)
    model, policy = _validated(_validating(full_schema, injected), fields, raw)
    return CallArguments(
        _ValidatedArguments(
            model,
            fields,
            full_schema,
            injected,
            model_handoff=isinstance(schema, type) and issubclass(schema, BaseModel),
        ),
        policy,
    )


def policy_schema(tool: BaseTool) -> Mapping[str, Any]:
    """Return the JSON schema of the arguments the policy judges for a tool.

    Raises:
        InvalidArguments: If the tool does not declare its arguments with a
            Pydantic v2 model or a JSON schema, or they have no JSON form.
    """
    schema = tool.args_schema
    if isinstance(schema, Mapping):
        return schema
    try:
        return _call_schema(tool).model_json_schema()
    except PydanticUserError as error:
        raise InvalidArguments("the tool's arguments have no JSON form") from error


def may_be_string(schema: Mapping[str, Any], name: str) -> bool:
    """Return whether the schema declares `name` and allows it to be a string.

    Unconstrained or referenced types count as possible strings; every call
    still checks the value itself.
    """
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or name not in properties:
        return False
    return _allows_string(properties[name])


def _allows_string(spec: Any) -> bool:
    if not isinstance(spec, Mapping):
        return spec is not False
    options = [*spec.get("anyOf", ()), *spec.get("oneOf", ())]
    if options:
        return any(_allows_string(option) for option in options)
    declared = spec.get("type")
    if declared is None:
        return True
    return "string" in (declared if isinstance(declared, list) else [declared])


def _call_schema(tool: BaseTool) -> type[BaseModel]:
    """Return the model of the arguments the model supplies, without injected ones.

    Raises:
        InvalidArguments: If the tool declares a schema other than a Pydantic v2
            model, or LangChain cannot infer a complete one from its signature.
    """
    schema = tool.args_schema
    if schema is None:
        return _inferred_schema(tool)
    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
        raise InvalidArguments(_UNSUPPORTED)
    model = cast(type[BaseModel], tool.tool_call_schema)
    if any(
        candidate.model_config.get("revalidate_instances", "never") != "never"
        for candidate in (schema, model)
    ):
        raise InvalidArguments(
            "Pydantic argument models must not revalidate instances, so validated "
            "values can be passed to the tool unchanged"
        )
    return model


def _inferred_schema(tool: BaseTool) -> type[BaseModel]:
    """Return the schema LangChain infers from `_run`, when it describes the call.

    Variadic parameters, such as those of a single-input `Tool`, and a
    `RunnableConfig` parameter appear in the inferred schema, but they are not
    arguments the model supplies, and `**kwargs` accepts arguments no schema
    describes, so such tools must declare their arguments.
    """
    schema = cast(type[BaseModel], tool.tool_call_schema)
    parameters = inspect.signature(tool._run).parameters.values()
    if any(parameter.kind in _VARIADIC for parameter in parameters) or any(
        field.annotation is RunnableConfig for field in schema.model_fields.values()
    ):
        raise InvalidArguments(_INFERRED)
    return schema


@lru_cache(maxsize=256)
def _validating(schema: type[BaseModel], injected: frozenset[str]) -> type[BaseModel]:
    """Return the argument model with injected arguments made optional.

    LangChain supplies injected arguments only after the policy judged the call;
    every validator and setting of the model still applies. LangChain's injected
    fields are then assigned without revalidating the remaining arguments.
    """
    if not injected:
        return schema
    overrides: dict[str, Any] = {}
    for name in sorted(injected):
        field = schema.model_fields[name]
        annotation = cast(Any, field.annotation)
        annotation = (
            Annotated[annotation, *field.metadata] if field.metadata else annotation
        )
        overrides[name] = (annotation, None)
    model = create_model(
        schema.__name__,
        __base__=schema,
        __module__=schema.__module__,
        **overrides,
    )
    model.__setitem__ = _set_injected_argument
    return model


@lru_cache(maxsize=256)
def _reuse_validated(schema: type[BaseModel]) -> type[BaseModel]:
    """Make LangChain reuse the policy model after its tool node copies args."""

    def reuse(cls: type[BaseModel], value: Any, handler: Any) -> BaseModel:
        arguments = _CURRENT_ARGUMENTS.get()
        if arguments is None or type(arguments._model) is not schema:
            return handler(value)
        values = {
            name: getattr(arguments._model, name)
            for name in schema.model_fields
            if hasattr(arguments._model, name)
        }
        if isinstance(value, Mapping):
            values.update(
                (name, value[name]) for name in arguments._injected if name in value
            )
        return cls.model_construct(**values)

    reuse_validator = model_validator(mode="wrap")(reuse)
    return create_model(
        f"{schema.__name__}Validated",
        __base__=schema,
        __module__=schema.__module__,
        __validators__={"_reuse_validated": cast(Any, reuse_validator)},
    )


def _set_injected_argument(model: BaseModel, name: str, value: Any) -> None:
    """Let LangChain add an injected value without revalidating the model."""
    if name not in type(model).model_fields:
        raise KeyError(name)
    object.__setattr__(model, name, value)
    model.__pydantic_fields_set__.add(name)


def _validated(
    model_type: type[BaseModel], fields: tuple[str, ...], raw: Any
) -> tuple[BaseModel, dict[str, Any]]:
    """Validate the call and return the model and the JSON arguments it supplies."""
    if isinstance(raw, str) and fields:
        # LangChain passes a plain string input to the tool's first argument.
        raw = {fields[0]: raw}
    arguments = _mapping(raw)
    injected = model_type.model_fields.keys() - set(fields)
    for name in injected:
        for input_name in _field_input_names(name, model_type.model_fields[name]):
            arguments.pop(input_name, None)
    allowed = set(fields)
    for name, field in model_type.model_fields.items():
        allowed.update(_field_input_names(name, field))
    extras = arguments.keys() - allowed
    if model_type.model_config.get("extra") == "allow" and extras:
        raise InvalidArguments(f"undeclared arguments: {', '.join(sorted(extras))}")
    try:
        model = model_type.model_validate(arguments)
        policy = {name: getattr(model, name) for name in fields}
        return model, _strict_json(policy)
    except ValidationError as error:
        raise InvalidArguments(
            "; ".join(
                f"{_location(problem['loc'])}: {problem['msg']}"
                for problem in error.errors()[:_MAX_PROBLEMS]
            )
        ) from error


def _field_input_names(name: str, field: FieldInfo) -> set[str]:
    """Return field names and declared aliases accepted as input keys."""
    names = {name}
    for alias in (field.alias, field.validation_alias):
        if isinstance(alias, str):
            names.add(alias)
        elif isinstance(alias, AliasChoices):
            names.update(choice for choice in alias.choices if isinstance(choice, str))
        elif (
            isinstance(alias, AliasPath)
            and alias.path
            and isinstance(alias.path[0], str)
        ):
            names.add(alias.path[0])
    return names


def _strict_json(value: Any) -> dict[str, Any]:
    """Return canonical JSON data, rejecting NaN, infinities, and opaque values."""
    try:
        return json.loads(json.dumps(_field_values(value), allow_nan=False))
    except (TypeError, ValueError) as error:
        raise InvalidArguments("the arguments are not JSON-compatible") from error


def _field_values(value: Any) -> Any:
    """Expand nested models to their raw field values, bypassing serializers."""
    if isinstance(value, BaseModel):
        return {
            name: _field_values(getattr(value, name))
            for name in type(value).model_fields
        }
    if isinstance(value, Mapping):
        return {key: _field_values(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_field_values(item) for item in value]
    return value


def _json_schema_arguments(schema: Mapping[str, Any], raw: Any) -> CallArguments:
    arguments = _mapping(raw)
    for name, spec in (schema.get("properties") or {}).items():
        if name not in arguments and isinstance(spec, Mapping) and "default" in spec:
            arguments[name] = copy.deepcopy(spec["default"])
    validator = validator_for(schema)(schema)
    problems = sorted(
        validator.iter_errors(arguments), key=lambda problem: list(problem.path)
    )
    if problems:
        raise InvalidArguments(
            "; ".join(
                f"{_location(problem.absolute_path)}: {problem.message}"
                for problem in problems[:_MAX_PROBLEMS]
            )
        )
    policy = _strict_json(arguments)
    return CallArguments(arguments, policy)


def _mapping(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise InvalidArguments("the arguments must be an object")
    return dict(raw)


def _location(path: Any) -> str:
    return ".".join(str(part) for part in path) or "arguments"
