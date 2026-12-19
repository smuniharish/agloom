"""isolattice integration: a tool that runs commands in an isolated sandbox."""

from __future__ import annotations

import json
from typing import Any, Protocol, runtime_checkable

from isolattice import (
    ExecutionRequest,
    SandboxCapabilityError,
    SandboxError,
    SandboxInstance,
    SandboxPolicy,
    SandboxTimeoutError,
)
from langchain_core.tools import BaseTool, StructuredTool, ToolException
from pydantic import BaseModel, Field

from agloom._asynchrony import async_only
from agloom.errors import ConfigurationError
from agloom.integrations._config import IntegrationConfig, config_compat
from agloom.integrations._shared import sync_unsupported

_DESCRIPTION = (
    "Run a command in an isolated sandbox and return its exit code, standard "
    "output, and standard error as JSON. Pass the program and its arguments as "
    "a list, for example ['python', '-c', 'print(1 + 1)']."
)


class SandboxCommand(BaseModel):
    """Arguments of the sandbox tool."""

    argv: list[str] = Field(
        min_length=1, description="The program and its arguments, one item each."
    )
    stdin: str | None = Field(
        default=None, description="Text written to the command's standard input."
    )
    time_limit: float | None = Field(
        default=None, gt=0, description="Maximum run time in seconds."
    )


@runtime_checkable
class _SandboxFactory(Protocol):
    async def create(
        self, *, policy: SandboxPolicy | None = None
    ) -> SandboxInstance: ...


class SandboxToolConfig(IntegrationConfig):
    """Sandbox and the generated tool's policy, metadata, and limits."""

    sandbox: _SandboxFactory
    policy: SandboxPolicy | None = None
    name: str = "run_in_sandbox"
    description: str = _DESCRIPTION
    cwd: str = "/"
    max_output_chars: int = Field(default=8_000, ge=1)


@config_compat(SandboxToolConfig, "sandbox")
def sandbox_tool(config: SandboxToolConfig) -> BaseTool:
    """Return a tool that runs commands in a fresh isolattice sandbox instance.

    Every call creates a sandbox instance with `policy`, runs one command, and
    removes the instance, so calls never share state. The policy enforces
    network, filesystem, memory, CPU, process, and output limits; an
    instance that cannot enforce a required guarantee is never created.

    The tool is an ordinary capability: route it, and govern it with a
    `PolicyManager` like any other tool. Its result is JSON with `exit_code`,
    `stdout`, `stderr`, `truncated`, and `duration`. Timeouts and sandbox
    failures are returned to the model as tool errors, while a missing
    isolation capability raises `ConfigurationError`.

    The application owns the `Sandbox` and its backend. Sandboxes are
    asynchronous: run the agent with `ainvoke`, `astream`, or `ainvoke_loop`.

    Args:
        config: The sandbox, its policy, and the tool's metadata and limits.
    """

    @async_only
    def run_sync(**_: Any) -> str:
        raise sync_unsupported(f"the {config.name} sandbox tool")

    async def run(
        argv: list[str], stdin: str | None = None, time_limit: float | None = None
    ) -> str:
        request = ExecutionRequest(
            argv=tuple(argv),
            stdin=stdin.encode() if stdin is not None else None,
            cwd=config.cwd,
            timeout=time_limit,
        )
        try:
            async with await config.sandbox.create(policy=config.policy) as instance:
                result = await instance.run(request)
        except SandboxCapabilityError as error:
            raise ConfigurationError(
                f"the sandbox cannot enforce its policy: {error}"
            ) from error
        except SandboxTimeoutError as error:
            raise ToolException(f"The command timed out: {error}") from error
        except SandboxError as error:
            raise ToolException(f"The sandbox failed: {error}") from error
        stdout = result.stdout.decode(errors="replace")
        stderr = result.stderr.decode(errors="replace")
        max_output_chars = config.max_output_chars
        return json.dumps(
            {
                "exit_code": result.exit_code,
                "stdout": stdout[:max_output_chars],
                "stderr": stderr[:max_output_chars],
                "truncated": result.stdout_truncated
                or result.stderr_truncated
                or len(stdout) > max_output_chars
                or len(stderr) > max_output_chars,
                "duration": result.duration,
            },
            ensure_ascii=False,
        )

    return StructuredTool.from_function(
        func=run_sync,
        coroutine=run,
        name=config.name,
        description=config.description,
        args_schema=SandboxCommand,
        handle_tool_error=True,
    )
