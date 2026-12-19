# Capability routing

Before analysis, Agloom routes each request: it selects the capabilities
(tools, services, MCP tools, resources, prompts) the analyzer and the model
may see. `DefaultCapabilityRouter` runs two stages:

1. A `CapabilityFilter` removes capabilities that may not be considered.
2. Optional ranking with `embeddings=`, `retriever=`, or `reranker=` keeps at
   most `max_results` (default 20). Without them, every allowed capability is
   selected.

## A filter

```python
from agloom import (
    AgentConfig,
    CapabilityConfig,
    CapabilityDescriptor,
    CapabilityFilter,
    DefaultCapabilityRouter,
    create_agent,
)


class NoAdminTools(CapabilityFilter):
    def allows(self, task: str, capability: CapabilityDescriptor) -> bool:
        return not capability.name.startswith("admin_")


agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        capabilities=CapabilityConfig(
            router=DefaultCapabilityRouter(capability_filter=NoAdminTools())
        ),
    )
)
```

- `allows` must return a `bool` and be deterministic for the same task and
  capability. Keep it cheap: it runs for every capability on every request.
- `CapabilityDescriptor` has `name`, `description`, `kind`
  (`CapabilityKind`), `value`, `provider` (`"application"`, `"mcp"`, ...),
  and read-only `metadata` (for example `aliases`).
- A filter controls visibility only. A hidden tool cannot be called by the
  model, but execution is governed by the `PolicyManager`. Write policy rules
  for anything sensitive.

## Ranking

- `embeddings=` ranks capability descriptions in an in-memory vector store,
  cached per catalog.
- `retriever=` returns documents whose metadata contains `capability_name`.
- `reranker=` is a LangChain `BaseDocumentCompressor`.
- Capabilities named in the task, by name or `aliases`, always come first.

## A whole router

Subclass `CapabilityRouter` and implement both `route(task, catalog)` and
`aroute(task, catalog)`, returning `CapabilitySelection(task, capabilities)`.
Do this only when filtering and ranking cannot express the need, for example
routing through an external service. For retrieval-based routing, use the
built-in `RetrievalLoomCapabilityRouter(RetrievalLoomRouterConfig(engine=engine, capability_filter=..., max_results=...))`
over a retrievalloom `RetrievalEngine`; it is async only.

## Testing

- `agent.route_capabilities(CapabilityRouteRequest(task=task))` (or `aroute_capabilities`) returns the
  `CapabilitySelection` without running the model; assert on `.names` and
  `.tool_names`.
- `python scripts/check_extension.py module:factory` checks a filter: type,
  `bool` result, determinism, and routing inside an agent.
