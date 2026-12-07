import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import ChangeInvestigations from "./ChangeInvestigations";
import ComplianceAudits from "./ComplianceAudits";
import { setApiToken } from "./api";
import "./styles.css";

const AREAS = {
  compliance: {
    label: "Compliance audits",
    summary: "Grounded URL audits against your approved policies"
  },
  changes: {
    label: "Change investigations",
    summary: "Governed go/no-go release decisions from engineering evidence"
  }
} as const;
type Area = keyof typeof AREAS;

function areaFromHash(): Area {
  return window.location.hash === "#changes" ? "changes" : "compliance";
}

function App() {
  const [area, setArea] = useState<Area>(areaFromHash);
  const [token, setToken] = useState("");

  useEffect(() => {
    const follow = () => setArea(areaFromHash());
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  return (
    <main>
      <header>
        <span className="mark">✓</span>
        <div>
          <h1>Engineering Evidence and Compliance</h1>
          <p>{AREAS[area].summary}</p>
        </div>
      </header>
      <section className="card token">
        <label htmlFor="api-token">API token</label>
        <input
          id="api-token"
          type="password"
          autoComplete="off"
          value={token}
          onChange={(e) => {
            setToken(e.target.value);
            setApiToken(e.target.value);
          }}
          placeholder="Bearer token issued by your operator"
        />
        <p className="note">
          Your token identifies you and your role; reviewers are always the signed-in principal.
        </p>
      </section>
      <nav className="tabs" aria-label="Feature areas">
        {(Object.keys(AREAS) as Area[]).map((key) => (
          <a key={key} href={`#${key}`} aria-current={key === area ? "page" : undefined}>
            {AREAS[key].label}
          </a>
        ))}
      </nav>
      {/* Both areas stay mounted so switching tabs keeps their results. */}
      <div hidden={area !== "compliance"}>
        <ComplianceAudits />
      </div>
      <div hidden={area !== "changes"}>
        <ChangeInvestigations />
      </div>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
