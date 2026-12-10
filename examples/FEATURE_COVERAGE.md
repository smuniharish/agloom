# Capability map

Use the [example index](README.md) for commands and prerequisites. A runnable
example demonstrates one path; it does not promise coverage of every provider,
deployment, or failure mode.

| Capability | How to try it |
| --- | --- |
| Automatic execution, topologies, and recursion | [Numbered examples 01–12](README.md#execution-modes-and-topologies) |
| MCP, context, feedback, refresh, and explainability | [Integration examples](README.md#integrations) |
| Checkpoints, approvals, and recovery | [Persistence examples](README.md#persistence-people-and-operations); [47](47_postgres_checkpointer.py) verifies a separate worker can resume from PostgreSQL |
| Objective progression, budgets, and cancellation | [Loop examples](README.md#loop-engineering) |
| Tool governance, policy persistence, and reconciliation | [Policy examples](README.md#policy-manager); [44](44_policy_postgres.py) persists policy state independently of graph checkpoints |
| AGSkillManager, sufficiency, resource admission, and tool-output parsing | [48: incident triage middleware](48_triage_middleware.py) |
| Local document retrieval and RetrievalLoom capability routing | [49: retrieval and tool selection](49_retrieval_routing.py) |
| Sandboxed commands | [50: count report rows in a sandbox](50_sandbox.py); requires rootless Podman |
| A2A server and client | [51: authenticated A2A round trip](51_a2a_round_trip.py); uses the official SDK HTTP routes and client |
| Registry, router, strategy, custom topology, and loop extensions | [52: evidence review](52_evidence_extensions.py) |
| AG-UI, A2UI, and OpenUI | [Reference applications](README.md#reference-applications); no standalone Agloom renderer |
| A2A push delivery and trace propagation | [Integration guide](../docs/integrations/a2a.md); no dedicated runnable push-delivery example |
| Concurrent router shutdown, invalid structured decisions, and cross-caller A2A isolation | Regression tests; not separate tutorials |
| Model-generated executable UI, non-text A2A parts, and restart recovery with an in-memory saver | Unsupported by the corresponding integrations |
