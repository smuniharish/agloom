# Integrations

Adapters for the Agloom ecosystem packages: LangChain middleware, a
retrieval-based capability router, and a sandboxed command tool, all
importable from `agloom`. See
[Ecosystem packages](../integrations/ecosystem.md). The A2A adapters are on the
[A2A](a2a.md) page.

Each adapter takes one typed configuration object. To migrate existing calls,
move the dependency and keyword options into the matching config, then pass
that config to the adapter. For example,
`SkillsMiddleware(manager, top_k=1)` becomes
`SkillsMiddleware(SkillsMiddlewareConfig(manager=manager, top_k=1))`.
Legacy forms still work and emit `DeprecationWarning`. Do not mix a config
object with legacy options. LangChain callback signatures are unchanged.

## Middleware

::: agloom.integrations.SkillsMiddlewareConfig

::: agloom.SkillsMiddleware

::: agloom.integrations.SufficiencyMiddlewareConfig

::: agloom.SufficiencyMiddleware

::: agloom.integrations.ResourceAdmissionConfig

::: agloom.ResourceAdmissionMiddleware

::: agloom.integrations.ToolOutputParsingConfig

::: agloom.ToolOutputParsingMiddleware

::: agloom.integrations.ContextMiddlewareConfig

::: agloom.context_middleware

::: agloom.integrations.BehaviorMiddlewareConfig

::: agloom.behavior_middleware

## Routing

::: agloom.integrations.RetrievalLoomRouterConfig

::: agloom.RetrievalLoomCapabilityRouter

## Tools

::: agloom.integrations.SandboxToolConfig

::: agloom.sandbox_tool

::: agloom.SandboxCommand
