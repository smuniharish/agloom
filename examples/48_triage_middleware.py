"""Triage a checkout incident with skills, clarification and governed log reads.

The middleware asks for the service if it is missing, loads a registered
triage checklist, admits the log read, and parses the resulting log. The
scripted model also observes a refused log read without running the tool.

Run:
    uv run python examples/48_triage_middleware.py
"""

import asyncio
import json
from typing import Any

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import ToolMessage
from parsefabric.builtins import ApplicationLogParser
from resourcera import ResourceManager, WorkloadRequirements
from skill_manager.api import SkillManager
from skill_manager.models import Skill, SkillMetadata
from skill_manager.requests import RegisterSkillRequest
from sufficiency_engine import EngineDependencies, SufficiencyEngine

from agloom import (
    AgentConfig,
    ResourceAdmissionConfig,
    ResourceAdmissionMiddleware,
    SkillsMiddleware,
    SkillsMiddlewareConfig,
    SufficiencyMiddleware,
    SufficiencyMiddlewareConfig,
    ToolOutputParsingConfig,
    ToolOutputParsingMiddleware,
    TopologyConfig,
    create_agent,
)

CHECKLIST = "Report the timestamp and upstream dependency for each checkout error."
QUESTION = "Which service should I triage?"


async def assess(messages: list[dict[str, Any]]) -> dict[str, Any]:
    task = json.loads(messages[-1]["content"])["task"]
    known = "checkout" in task
    return {
        "requirements": [
            {
                "key": "service",
                "description": "Service name",
                "classification": "mandatory",
                "status": "available" if known else "unresolved",
                "evidence_quote": "checkout" if known else None,
                "necessity": "must_ask",
                "reason": "The service determines which log to read.",
                "question": QUESTION,
                "answer_type": "string",
            }
        ]
    }


async def main() -> None:
    reads: list[str] = []
    model_calls: list[ModelCall] = []

    def read_log(service: str) -> str:
        """Return the local log for the supplied service."""
        reads.append(service)
        return (
            "2026-10-04T08:15:02Z INFO checkout started\n"
            "2026-10-04T08:15:04Z ERROR payment gateway timed out\n"
        )

    def reply(call: ModelCall):
        model_calls.append(call)
        assert CHECKLIST in call.system
        latest = call.messages[-1]
        if isinstance(latest, ToolMessage):
            if latest.status == "error":
                assert "not enough capacity" in latest.text
                return "The log read was refused; retry when capacity is available."
            assert "error x1" in latest.text
            assert latest.artifact.parser_name == "application-log"
            assert "payment gateway timed out" in latest.text
            return "Checkout: payment gateway timed out at 08:15:04 UTC."
        return call_tool("read_log", service="checkout")

    async with SkillManager() as skills, ResourceManager() as resources:
        await skills.register_skill(
            RegisterSkillRequest(
                skill=Skill(
                    metadata=SkillMetadata(
                        name="checkout-triage",
                        version="1.0.0",
                        description="Triage checkout incidents using service logs",
                    ),
                    instructions=(CHECKLIST,),
                )
            )
        )

        def triage_agent(memory: str):
            return create_agent(
                AgentConfig(
                    model=DemoModel(reply=reply),
                    tools=[read_log],
                    topology=TopologyConfig(pattern="react"),
                    middleware=[
                        SufficiencyMiddleware(
                            SufficiencyMiddlewareConfig(
                                engine=SufficiencyEngine(
                                    EngineDependencies(model_call=assess)
                                )
                            )
                        ),
                        SkillsMiddleware(
                            SkillsMiddlewareConfig(manager=skills, top_k=1)
                        ),
                        ResourceAdmissionMiddleware(
                            ResourceAdmissionConfig(
                                manager=resources,
                                tools=WorkloadRequirements(memory=memory),
                                wait=False,
                            )
                        ),
                        ToolOutputParsingMiddleware(
                            ToolOutputParsingConfig(
                                parsers={"read_log": ApplicationLogParser()}
                            )
                        ),
                    ],
                )
            )

        agent = triage_agent("1MiB")
        assert QUESTION in (await agent.ainvoke("Triage the incident.")).text
        assert not model_calls
        task = "Triage the checkout incident and inspect the service log."
        answer = await agent.ainvoke(task)
        assert answer.text == "Checkout: payment gateway timed out at 08:15:04 UTC."
        refused = await triage_agent("1PiB").ainvoke(task)
        assert "log read was refused" in refused.text
        assert reads == ["checkout"]
        print(answer.text)
        print(refused.text)


if __name__ == "__main__":
    asyncio.run(main())
