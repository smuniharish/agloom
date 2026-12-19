# A2A

Agloom's adapters for the official A2A SDK: serve an agent over A2A, describe
it with an agent card, and call remote A2A agents as a tool. Every name is
importable from `agloom.a2a`; all except `A2AAuthorizer` are also exported
from `agloom`. See [A2A](../integrations/a2a.md).

Agloom-owned helpers take a single configuration or invocation object. The
older separate arguments still work but emit `DeprecationWarning`. SDK
protocol methods such as `AgloomAgentExecutor.execute(context, event_queue)`
and `cancel(context, event_queue)` are unchanged.

::: agloom.a2a.A2AExecutorConfig

::: agloom.a2a.A2AHandlerConfig

::: agloom.a2a.A2AAgentCardConfig

::: agloom.a2a.A2AInvocationRequest

::: agloom.a2a.A2ASendMessageToolConfig

::: agloom.a2a.AgloomAgentExecutor

::: agloom.a2a.A2AUser

::: agloom.a2a.A2AAuthorizer

::: agloom.a2a.create_a2a_agent_card

::: agloom.a2a.create_a2a_handler

::: agloom.a2a.invoke_in_process

::: agloom.a2a.a2a_send_message_tool
