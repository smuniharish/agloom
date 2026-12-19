"""Typed inputs for Agloom-owned agent operations."""

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, field_validator


class _AgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ResumeRequest(_AgentRequest):
    """Select a checkpoint thread and supply its interrupt value and context."""

    config: RunnableConfig
    value: object = True
    context: object = None


class LoopInvocationRequest(_AgentRequest):
    """Run the agent and retain Loop Engineering state alongside the answer."""

    input: object
    config: RunnableConfig | None = None
    context: object = None


class CapabilityRouteRequest(_AgentRequest):
    """Describe the task whose available capabilities should be selected."""

    task: str


class CapabilityExecutionRequest(_AgentRequest):
    """Run a named capability with its native input payload."""

    name: str
    input: object = None

    @field_validator("name")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("capability name must not be blank")
        return value
