# Consolidation matrix

Agloom 3.0.0 ships seven independently runnable full-stack reference
applications. The four UI protocol demonstrations stay separate, so none of
them depends on another protocol. The seven earlier domain applications were
merged into three applications grouped by workflow. Each merged application
has one backend, one frontend, one `uv.lock`, one test suite, and one
`compose.yaml`.

```mermaid
flowchart LR
    subgraph Before["Before: 11 applications"]
        A1["A2UI Support Desk"]
        A2["AG-UI Incident Console"]
        A3["OpenUI Analytics Studio"]
        A4["OpenUI over AG-UI"]
        K["Enterprise Knowledge Assistant"]
        Q["QA Customer Chatbot"]
        R["RCA Generator"]
        W["Web Compliance Auditor"]
        C["Engineering Change Investigator"]
        P["Autonomous Product Studio"]
        E["Continuous Evidence Lab"]
    end
    subgraph After["After: 7 applications"]
        B1["A2UI Support Desk<br/>and Topology Explorer"]
        B2["AG-UI Incident Console"]
        B3["OpenUI Analytics Studio"]
        B4["OpenUI over AG-UI<br/>Analytics Desk"]
        B5["Enterprise Agent Workbench"]
        B6["Engineering Evidence<br/>and Compliance"]
        B7["Project Engineering Studio"]
    end
    A1 --> B1
    A2 --> B2
    A3 --> B3
    A4 --> B4
    K --> B5
    Q --> B5
    R --> B5
    W --> B6
    C --> B6
    P --> B7
    E --> B7
```

## Retained applications

| Application | Directory | Change |
|---|---|---|
| A2UI Support Desk and Topology Explorer | [`a2ui_support_desk/`](a2ui_support_desk/) | Retained. The explorer reads topology metadata from Agloom's public `TopologyName` instead of a local catalogue. |
| AG-UI Incident Console | [`agui_incident_console/`](agui_incident_console/) | Retained. Production approval now matches exact service names. |
| OpenUI Analytics Studio | [`openui_analytics_studio/`](openui_analytics_studio/) | Retained; it does not depend on AG-UI. |
| OpenUI over AG-UI Analytics Desk | [`openui_agui_analytics/`](openui_agui_analytics/) | Retained. |

## Enterprise Agent Workbench

[`enterprise_agent_workbench/`](enterprise_agent_workbench/) serves three
workflows from one FastAPI application (API port 8101, UI port 3101), with one
tab per workflow.

| Original | Original item | New location |
|---|---|---|
| Enterprise Knowledge Assistant | Backend: agent, documents, read-only policy | `backend/knowledge/` |
| Enterprise Knowledge Assistant | `/api/documents`, `/api/chat`, `/api/conversations/{id}`, `/api/governance` | `/api/knowledge/documents`, `/api/knowledge/chat`, `/api/knowledge/conversations/{id}`, `/api/knowledge/governance` |
| Enterprise Knowledge Assistant | Chat screen with citations | `frontend/src/knowledge/KnowledgeApp.tsx` |
| Enterprise Knowledge Assistant | Unit, live, and observability tests | `tests/knowledge/` |
| QA Customer Chatbot | Backend: support agent, tools, BehaviorWeave guardrails, feedback | `backend/chatbot/` |
| QA Customer Chatbot | Chat, feedback, and feedback-resolution endpoints, `/api/governance` | `/api/chat`, `/api/chat/feedback`, `/api/chat/feedback/{message_id}`, `/api/chat/feedback/{id}/resolve`, `/api/chat/governance` |
| QA Customer Chatbot | Support chat and reviewer screens | `frontend/src/chatbot/SupportApp.tsx` |
| QA Customer Chatbot | Unit, live, and observability tests | `tests/support/` |
| RCA Generator | Backend: Pipeline topology, incidents, structured reports | `backend/rca/` |
| RCA Generator | `/api/incidents`, `/api/analyze`, `/api/governance` | `/api/rca/incidents`, `/api/rca/analyze`, `/api/rca/governance` |
| RCA Generator | Incident and report screen | `frontend/src/rca/RcaApp.tsx` |
| RCA Generator | Unit, live, and observability tests | `tests/rca/` |
| All three | Three `compose.yaml` files, health endpoints, observability set-up | One `compose.yaml`; `GET /api/health` reports every area; shared shutdown (`tests/test_app.py`, `tests/test_observability.py`) |
| All three | Observability `apps` profile services | `enterprise-agent-workbench-api` in [`observability/compose.yaml`](observability/compose.yaml) |

## Engineering Evidence and Compliance

[`engineering_evidence_compliance/`](engineering_evidence_compliance/) serves
two workflows (API port 8003, UI port 5176) on one PostgreSQL with pgvector,
one Ollama, and one target site.

| Original | Original item | New location |
|---|---|---|
| Web Compliance Auditor | Backend: auditor, governance, policies, MCP servers, stores | `backend/compliance/` |
| Web Compliance Auditor | `/api/*` (audits, approval, record, feedback, policy refresh, capabilities, governance, health) | `/api/compliance/*` |
| Web Compliance Auditor | Audit screen | `frontend/src/ComplianceAudits.tsx`, tab `#compliance` |
| Web Compliance Auditor | Target site, workspace, policies | `target/compliance/`, `workspace/compliance/`, `data/policies.json` |
| Web Compliance Auditor | Audit, governance, configuration, PostgreSQL tests | `tests/compliance/` |
| Engineering Change Investigator | Backend: investigator, evidence, governance, MCP servers, agxai explainability | `backend/changes/` |
| Engineering Change Investigator | `/api/*` (investigate, approval, publication, feedback, refresh, capabilities, governance, health) | `/api/changes/*` |
| Engineering Change Investigator | Investigation screen | `frontend/src/ChangeInvestigations.tsx`, tab `#changes` |
| Engineering Change Investigator | Target site and workspace | `target/changes/`, `workspace/changes/` |
| Engineering Change Investigator | Investigation, governance, configuration, PostgreSQL tests | `tests/changes/` |
| Both | Shared settings, MCP launch, model factory, feedback store, error mapping | `backend/{settings,observability,mcp_launch,common,stores,api,runtime,app}.py` |
| Both | Two Compose stacks | One `compose.yaml` (ollama, db, target-site, backend, frontend); combined `GET /api/health`; `tests/test_live.py` |
| Both | `COMPLIANCE_TEST_DATABASE_URL`, `ENGINEERING_TEST_DATABASE_URL` | `EVIDENCE_TEST_DATABASE_URL` |
| Both | `WORKSPACE_DIR` | `COMPLIANCE_WORKSPACE_DIR`, `CHANGES_WORKSPACE_DIR` |

## Project Engineering Studio

[`project_engineering_studio/`](project_engineering_studio/) runs both
long-running workflows (API port 8010, UI port 5182) on one PostgreSQL schema,
one Procrastinate queue, one worker, and one Keycloak client
(`project-engineering-studio`).

| Original | Original item | New location |
|---|---|---|
| Autonomous Product Studio | Backend: product loop, release gate, validation executor, Playwright MCP, governance | `backend/product/` |
| Autonomous Product Studio | `/api/projects`, `/api/projects/{id}`, `/api/projects/{id}/tasks`, `/api/tasks/{id}/run`, `/api/runs/{id}` (events, cancel, evidence, approvals, reconciliations), `/api/projects/{id}/artifacts/search` | The same paths under `/api/product` |
| Autonomous Product Studio | Product screen | `frontend/src/product/ProductStudio.tsx` |
| Autonomous Product Studio | Agent, API, execution, MCP, migrations, observability, PostgreSQL, runs, safety, store tests | `tests/product/` |
| Continuous Evidence Lab | Backend: evidence loop, refresh, review, isolated browser proxy | `backend/evidence/` |
| Continuous Evidence Lab | `/api/runs` (create, get, events, cancel, decision), `/api/governance` | The same paths under `/api/evidence` |
| Continuous Evidence Lab | Evidence screen | `frontend/src/evidence/EvidenceLab.tsx` |
| Continuous Evidence Lab | Accuracy, app, auth, browser proxy, live, migrations, PostgreSQL, runner, store tests | `tests/evidence/` |
| Both | Two Alembic histories | One baseline revision whose schema matches both originals |
| Both | Two Keycloak clients (`product-studio`, `evidence-lab`) | One client, created by [`keycloak/bootstrap.sh`](keycloak/bootstrap.sh) |
| Both | Two API processes and two workers | One API (`/api/health`, `/api/ready`) and one worker; `WORKER_IN_API` runs the worker in the API process |
| Autonomous Product Studio | `vite`, `typescript`, `@vitejs/plugin-react` as runtime dependencies | `devDependencies` |

## Removed

No capability, endpoint, screen, or test was dropped. The original directories
`enterprise_knowledge_assistant/`, `qa_customer_chatbot/`, `rca_generator/`,
`web_compliance_auditor/`, `engineering_change_investigator/`,
`autonomous_product_studio/`, and `continuous_evidence_lab/` were removed
after their tests passed in the merged applications.

## Focused Python examples

The numbered scripts in this directory are not full-stack applications and
were not merged. Each one demonstrates one capability; see
[`FEATURE_COVERAGE.md`](FEATURE_COVERAGE.md) for the mapping from capability
to script, tests, and live result.
