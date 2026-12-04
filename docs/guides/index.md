# Guides

Task-oriented guides for building and running agents with Agloom. Each guide
states its goal and prerequisites, walks through the steps with working code,
and shows the expected result. Read the matching
[concept](../concepts/index.md) page when you need the model behind a task.

| I want to... | Guide |
| --- | --- |
| Allow, deny, or require approval for tool calls, and make side effects exactly-once | [Write policies](writing-policies.md) |
| Keep working on a request until an objective is met, within budgets | [Run objective loops](loops.md) |
| Show model tokens or Agloom events to users while a run executes | [Stream output](streaming.md) |
| Pause runs for approvals, reviews, or breakpoints, keep conversation memory, and resume | [Human-in-the-loop and resume](human-in-the-loop.md) |
| Get a validated object back instead of free text | [Structured output](structured-output.md) |
| Test my agents offline, deterministically, and in CI | [Test agents](testing.md) |
| Run agents in production with durable state, authorization, cancellation, and telemetry | [Deploy to production](production.md) |
| Understand an error message or unexpected behavior | [Troubleshooting](troubleshooting.md) |

New to Agloom? Start with the [Quickstart](../getting-started/quickstart.md)
and [Configuration](../getting-started/configuration.md).
