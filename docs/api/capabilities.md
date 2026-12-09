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
