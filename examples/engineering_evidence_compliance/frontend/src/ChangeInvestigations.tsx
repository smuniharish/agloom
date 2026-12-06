import { useState, type FormEvent } from "react";
import { postJson, runner, type RegisterStatus } from "./api";

type Evidence = { claim: string; citation: string };
type Report = {
  decision: "go" | "no_go";
  risk: "low" | "medium" | "high" | "critical";
  summary: string;
  evidence: Evidence[];
  recommendation: string;
};
type ReleaseDecision = {
  status: RegisterStatus;
  action_id: string | null;
  policy_rule: string | null;
  decided_by: string | null;
  recorded_at: string | null;
};
type Investigation = {
  investigation_id: string;
  question: string;
  report: Report;
  mcp_checks: Record<string, string>;
  release_decision: ReleaseDecision;
  created_at: string;
};

const STATUS_TEXT: Record<RegisterStatus, string> = {
  recorded: "Published to the release register",
  awaiting_approval: "Waiting for a release manager",
  rejected: "Rejected by a release manager",
  expired: "Approval window expired",
  outcome_unknown: "Publication outcome unknown: an operator must reconcile it"
};

export default function ChangeInvestigations() {
  const [question, setQuestion] = useState(
    "Is checkout release 4.9 ready to deploy, and what evidence supports the decision?"
  );
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");

  const run = runner(setBusy, setError);
  const path = investigation && `/api/changes/investigations/${investigation.investigation_id}`;

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      setFeedback("");
      setInvestigation(await postJson<Investigation>("/api/changes/investigate", { question }));
    });
  }

  function review(approve: boolean) {
    if (!path) return;
    void run(async () => {
      setInvestigation(await postJson<Investigation>(`${path}/approval`, { approve, reviewer }));
    });
  }

  function publishReconciled() {
    if (!path) return;
    void run(async () => {
      setInvestigation(await postJson<Investigation>(`${path}/publication`, {}));
    });
  }

  function rate(rating: "up" | "down") {
    if (!path) return;
    void run(async () => {
      await postJson(`${path}/feedback`, { rating });
      setFeedback("Thanks, your feedback was recorded.");
    });
  }

  const report = investigation?.report;
  const decision = investigation?.release_decision;

  return (
    <>
      <section className="card">
        <h2>Investigate a release</h2>
        <form onSubmit={submit}>
          <label htmlFor="question">Release question</label>
          <textarea id="question" value={question} onChange={(e) => setQuestion(e.target.value)} />
          <button disabled={busy}>{busy ? "Working…" : "Run investigation"}</button>
        </form>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <p className="note">
          Correlates change records, runbooks, the live release status page, and MCP evidence.
        </p>
      </section>
      {report && decision && investigation && (
        <section className="grid">
          <article className="card wide">
            <span className={`badge ${report.decision}`}>
              {report.decision === "go" ? "Go" : "No go"}
            </span>
            <span className="badge risk">{report.risk} risk</span>
            <h2>Decision</h2>
            <p>{report.summary}</p>
            <h3>Recommendation</h3>
            <p>{report.recommendation}</p>
          </article>
          <article className="card">
            <h2>Grounded evidence</h2>
            {report.evidence.map((item, index) => (
              <div className="finding pass" key={index}>
                <b>{item.citation}</b>
                <p>{item.claim}</p>
              </div>
            ))}
          </article>
          <article className="card">
            <h2>Release register</h2>
            <p className={`status ${decision.status}`}>{STATUS_TEXT[decision.status]}</p>
            {decision.policy_rule && <p className="note">Policy rule: {decision.policy_rule}</p>}
            {decision.decided_by && <p className="note">Reviewed by {decision.decided_by}</p>}
            {decision.status === "outcome_unknown" && decision.action_id && (
              <div className="review">
                <p className="note">agentbarrier action: {decision.action_id}</p>
                <div className="row">
                  <button disabled={busy} onClick={publishReconciled}>
                    Publish after reconciliation
                  </button>
                </div>
              </div>
            )}
            {decision.status === "awaiting_approval" && (
              <div className="review">
                <label htmlFor="release-reviewer">Release manager</label>
                <input
                  id="release-reviewer"
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                  placeholder="Your name"
                />
                <div className="row">
                  <button disabled={busy || !reviewer.trim()} onClick={() => review(true)}>
                    Approve and publish
                  </button>
                  <button
                    className="secondary"
                    disabled={busy || !reviewer.trim()}
                    onClick={() => review(false)}
                  >
                    Reject
                  </button>
                </div>
              </div>
            )}
          </article>
          <article className="card wide">
            <h2>MCP verification</h2>
            <ul className="checks">
              {Object.entries(investigation.mcp_checks).map(([name, status]) => (
                <li key={name}>
                  {name}: {status}
                </li>
              ))}
            </ul>
            <div className="row">
              <button className="secondary" disabled={busy} onClick={() => rate("up")}>
                Helpful
              </button>
              <button className="secondary" disabled={busy} onClick={() => rate("down")}>
                Not helpful
              </button>
            </div>
            {feedback && <p className="note">{feedback}</p>}
          </article>
        </section>
      )}
    </>
  );
}
