# Maintainer concerns

## Highest-priority checks

| Area | What to verify before extending or deploying it |
| --- | --- |
| Checkpoints and authentication | Verify who sets the thread identifier and how the host authorizes the current principal for that thread. The library cannot infer who owns it. |
| Consequential actions | Use durable policy state and an idempotency key. A checkpoint cannot tell you whether an external effect succeeded before the process stopped. |
| Demonstration deployments | Workbench uses synthetic data and lacks customer authentication. Treat the observability stack and reference Compose deployments as local examples, not production access-control templates. |

## Maintenance

Several ecosystem packages define the integration contracts. Validate
changes to those contracts in the core and affected apps together. Each app
resolves its own dependency lockfile. The CI advisory job scans core runtime
dependencies, so track reference-app advisories separately.

## Security

The security policy explains which controls the library owns and which ones
the host must implement. Review model, tool, and callback trace data before
exporting it outside the host.

## Scaling

In-memory state does not survive process restart or synchronize across
workers. Durable checkpoints and job storage are needed for restart
recovery. Cancellation is cooperative, so set deadlines on blocking or remote
work as well as library-level limits.

## High-churn areas

A sample of the 12 commits through `4a29677` touched `agent/agent.py` most
often under `src/agloom/`, followed by `models.py`, `policy/manager.py`, and
`capabilities/providers.py`. Check the corresponding runtime and policy
tests when changing these files.

## Owner decisions

`[TODO]` Production ingress, identity provider configuration, and retention
settings are deployment-specific and cannot be verified from this checkout.

## Evidence

- `SECURITY.md`, `docs/guides/production.md`,
  `examples/enterprise_agent_workbench/README.md`
- `src/agloom/agent/agent.py`, `src/agloom/policy/manager.py`,
  `.github/workflows/ci.yml`, `git log -12 --format= --name-only 4a29677 -- src/agloom`
