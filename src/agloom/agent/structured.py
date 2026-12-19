"""Configuration for the agent's xstructured adapter."""

from langchain_core.runnables import Runnable
from pydantic import BaseModel, ConfigDict
from xstructured import ParserRequest
from xstructured.contracts import (
    InstructionInjector,
    InstructionRenderer,
    Observer,
    OutputTextExtractor,
    RepairPromptBuilder,
)
from xstructured.core.config import RepairConfig


class StructuredOutputConfig(BaseModel):
    """Configure parser, instruction injection, and optional output repair."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, arbitrary_types_allowed=True
    )

    parser: ParserRequest
    inject_instructions: bool = True
    extractor: OutputTextExtractor | None = None
    renderer: InstructionRenderer | None = None
    repair: Runnable | None = None
    repair_config: RepairConfig | None = None
    repair_prompt: RepairPromptBuilder | None = None
    observer: Observer | None = None
    name: str | None = None
    injector: InstructionInjector | None = None
