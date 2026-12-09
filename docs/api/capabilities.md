# Capabilities

The capability catalog and router shared by task analysis, tool exposure, and
direct capability execution. See [Capabilities and MCP](../concepts/capabilities.md).

## Catalog

::: agloom.CapabilityDescriptor

::: agloom.CapabilityKind

::: agloom.CapabilityRegistry

::: agloom.InMemoryCapabilityRegistry

## Routing

::: agloom.CapabilityRouter

::: agloom.DefaultCapabilityRouter

::: agloom.CapabilitySelection

::: agloom.CapabilityFilter

::: agloom.AllowAllCapabilities

## Asynchronous execution

Synchronous agent APIs reject components that only run asynchronously before
any work starts. Most are recognized by inspection; declare the rest with
`async_only`.

::: agloom.async_only

When providing a `StructuredTool` through `AgentConfig.tools` or the capability
registry, its function or coroutine may be a `functools.partial`. Provide an
explicit `args_schema` when constructing the tool instead of relying on
LangChain's schema inference for partials. Agloom preserves bound arguments
and runtime annotations on all supported Python versions.
