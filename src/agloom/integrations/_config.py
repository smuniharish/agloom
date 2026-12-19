"""Config conventions and transitional call translation for integrations."""

from collections.abc import Callable
from functools import wraps
from typing import Any, cast
from warnings import warn

from pydantic import BaseModel, ConfigDict, ValidationError

from agloom.errors import ConfigurationError


class IntegrationConfig(BaseModel):
    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )


def config_compat[**P, R](
    config_type: type[IntegrationConfig], legacy_key: str, *, method: bool = False
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Expose the canonical signature while translating legacy calls."""

    def decorate(operation: Callable[P, R]) -> Callable[P, R]:
        invoke = cast("Callable[..., R]", operation)

        @wraps(operation)
        def wrapper(*args: Any, **kwargs: Any) -> R:
            receiver, inputs = (args[:1], args[1:]) if method else ((), args)
            if "config" in kwargs or (
                inputs and isinstance(inputs[0], IntegrationConfig)
            ):
                if (
                    not kwargs
                    and len(inputs) == 1
                    and isinstance(inputs[0], config_type)
                ):
                    return invoke(*args, **kwargs)
                if (
                    not inputs
                    and kwargs.keys() == {"config"}
                    and isinstance(kwargs["config"], config_type)
                ):
                    return invoke(*args, **kwargs)
                raise TypeError(f"Pass exactly one {config_type.__name__} object")
            if (
                len(inputs) > 1
                or (inputs and legacy_key in kwargs)
                or (not inputs and legacy_key not in kwargs)
            ):
                raise TypeError(f"Pass exactly one {config_type.__name__} object")
            if inputs:
                kwargs[legacy_key] = inputs[0]
            warn(
                f"The legacy {operation.__qualname__} arguments are deprecated; "
                f"pass a {config_type.__name__} object instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            try:
                config = config_type(**kwargs)
            except ValidationError as error:
                issue = error.errors(include_input=False)[0]
                field = ".".join(map(str, issue["loc"]))
                message = f"{field}: {issue['msg']}" if field else issue["msg"]
                raise ConfigurationError(message) from error
            return invoke(*receiver, config)

        return wrapper

    return decorate
