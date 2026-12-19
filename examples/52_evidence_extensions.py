"""Customize an evidence review with public Agloom extension contracts.

Register tools by evidence domain, route only the matching domain, select
a custom Pipeline builder for evidence queries, and finish only after
the application validates the cited evidence. Record the run's events.

Run:
    uv run python examples/52_evidence_extensions.py
"""

from collections.abc import Sequence

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool

from agloom import (
    AgentConfig,
    AgentEvent,
    ArchitectureCompiler,
    CapabilityConfig,
    CapabilityDescriptor,
    CapabilityKind,
    CapabilityRouter,
    CapabilityRouteRequest,
    CapabilitySelection,
    ConfigurationError,
    DefaultLoopController,
    DefaultLoopEvaluator,
    EventName,
    ExecutionDecision,
    ExecutionMode,
    InMemoryCapabilityRegistry,
    LoopBudget,
    LoopConfig,
    LoopDecision,
    LoopEvaluation,
    LoopInvocationRequest,
    LoopObservation,
    LoopPolicy,
    LoopState,
    LoopTerminationReason,
    ObservabilityConfig,
    StrategyEngine,
    TaskAnalysis,
    TopologyArtifact,
    TopologyBuildContext,
    TopologyConfig,
    TopologyName,
    create_agent,
)

EVIDENCE = "manifest-17"


class EvidenceRegistry(InMemoryCapabilityRegistry):
    def register(self, descriptor: CapabilityDescriptor) -> None:
        if descriptor.metadata.get("domain") not in {"release", "billing"}:
            raise ConfigurationError("register evidence tools with a known domain")
        super().register(descriptor)


class EvidenceRouter(CapabilityRouter):
    def route(
        self, task: str, catalog: Sequence[CapabilityDescriptor]
    ) -> CapabilitySelection:
        domain = "release" if "release" in task.casefold() else "billing"
        return CapabilitySelection(
            task, tuple(item for item in catalog if item.metadata["domain"] == domain)
        )

    async def aroute(
        self, task: str, catalog: Sequence[CapabilityDescriptor]
    ) -> CapabilitySelection:
        return self.route(task, catalog)


class EvidenceStrategy(StrategyEngine):
    def decide(
        self,
        analysis: TaskAnalysis,
        candidates: Sequence[TopologyName] | None = None,
        *,
        allow_direct: bool = True,
    ) -> ExecutionDecision:
        if analysis.requires_tools and (
            candidates is None or TopologyName.PIPELINE in candidates
        ):
            return ExecutionDecision(
                mode=ExecutionMode.TOPOLOGY,
                topology=TopologyName.PIPELINE,
                reason="evidence review requires a sourced report",
            )
        return super().decide(analysis, candidates, allow_direct=allow_direct)


class EvidenceTopology:
    name = TopologyName.PIPELINE

    def build(self, context: TopologyBuildContext) -> TopologyArtifact:
        graph = context.agent(
            "Cite the evidence ID from the selected evidence tool.",
            name="evidence_review",
        )

        def report(state: dict[str, list[BaseMessage]]) -> dict[str, str]:
            answer = state["messages"][-1]
            if not isinstance(answer, AIMessage) or not answer.text:
                raise ValueError("the evidence agent did not produce a report")
            return {"output": answer.text}

        return TopologyArtifact(self.name, graph | RunnableLambda(report))


class CiteEvidence(DefaultLoopEvaluator):
    def evaluate(
        self, state: LoopState, observation: LoopObservation, policy: LoopPolicy
    ) -> LoopEvaluation:
        checked = (
            observation.success
            and isinstance(observation.result, AIMessage)
            and f"[{EVIDENCE}]" in observation.result.text
        )
        return super().evaluate(
            state, observation.model_copy(update={"validation_passed": checked}), policy
        )


class EvidenceController(DefaultLoopController):
    def decide(
        self,
        state: LoopState,
        observation: LoopObservation,
        evaluation: LoopEvaluation,
        policy: LoopPolicy,
        budget: LoopBudget,
    ) -> LoopDecision:
        decision = super().decide(state, observation, evaluation, policy, budget)
        if evaluation.objective_complete:
            return decision.model_copy(
                update={
                    "reason": "The result cites the verified release manifest.",
                    "termination_reason": LoopTerminationReason.VALIDATED,
                }
            )
        return decision


@tool
def release_manifest() -> str:
    """Read the release's evidence manifest."""
    return f"Evidence [{EVIDENCE}]: the release has a rollback plan."


@tool
def billing_report() -> str:
    """Read billing evidence."""
    return "Payment reconciliation is complete."


def reply(call: ModelCall):
    if "TaskAnalysis" in call.tools:
        return call_tool(
            "TaskAnalysis", complexity=2, estimated_steps=2, requires_tools=True
        )
    assert "Cite the evidence ID" in call.system
    latest = call.messages[-1]
    if isinstance(latest, ToolMessage):
        return latest.text
    assert call.tools == ("release_manifest",)
    return call_tool("release_manifest")


def main() -> None:
    registry = EvidenceRegistry()
    for domain, source in (("release", release_manifest), ("billing", billing_report)):
        registry.register(
            CapabilityDescriptor(
                source.name,
                source.description,
                CapabilityKind.TOOL,
                source,
                metadata={"domain": domain},
            )
        )
    events: list[AgentEvent] = []
    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            capabilities=CapabilityConfig(registry=registry, router=EvidenceRouter()),
            topology=TopologyConfig(
                pattern=["pipeline", "react"],
                compiler=ArchitectureCompiler(
                    {TopologyName.PIPELINE: EvidenceTopology()}
                ),
                strategy=EvidenceStrategy(),
            ),
            loop=LoopConfig(
                evaluator=CiteEvidence(),
                controller=EvidenceController(),
                policy=LoopPolicy(max_iterations=2),
            ),
            observability=ObservabilityConfig(observers=[events.append]),
        )
    )
    request = "Does the release have a rollback plan?"
    assert agent.route_capabilities(CapabilityRouteRequest(task=request)).names == (
        "release_manifest",
    )
    result = agent.invoke_loop(LoopInvocationRequest(input=request))
    assert result.state.active_topology is TopologyName.PIPELINE
    assert result.state.termination_reason is LoopTerminationReason.VALIDATED, (
        result.state.termination_reason
    )
    assert result.state.iteration == 1
    assert (
        result.state.decision.reason
        == "The result cites the verified release manifest."
    )
    assert any(event.name == EventName.LOOP_COMPLETED for event in events)
    assert isinstance(result.result, AIMessage)
    assert result.result.text == (
        f"Evidence [{EVIDENCE}]: the release has a rollback plan."
    )
    print(result.result.text)


if __name__ == "__main__":
    main()
