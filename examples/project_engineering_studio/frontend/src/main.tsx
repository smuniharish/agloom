import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import keycloak, { initializeAuth } from "./auth";
import { EvidenceLab } from "./evidence/EvidenceLab";
import { ProductStudio } from "./product/ProductStudio";
import "./shell.css";

type Area = "product" | "evidence";
const AREAS: { id: Area; label: string }[] = [
  { id: "product", label: "Product Studio" },
  { id: "evidence", label: "Evidence Lab" },
];

function App() {
  const [area, setArea] = useState<Area>(() => (location.hash === "#evidence" ? "evidence" : "product"));

  function select(next: Area) {
    setArea(next);
    history.replaceState(null, "", `#${next}`);
  }

  // Both areas stay mounted so that a run streaming in one keeps streaming while the other is shown.
  return (
    <>
      <nav className="shell">
        <strong>Project Engineering Studio</strong>
        <div role="tablist" aria-label="Studio areas">
          {AREAS.map(({ id, label }) => (
            <button key={id} type="button" role="tab" aria-selected={area === id} onClick={() => select(id)}>
              {label}
            </button>
          ))}
        </div>
        <span>
          Signed in as {keycloak.subject} · tenant {String(keycloak.tokenParsed?.tenant_id)}{" "}
          <button type="button" onClick={() => keycloak.logout()}>Logout</button>
        </span>
      </nav>
      <div className="product-area" role="tabpanel" hidden={area !== "product"}><ProductStudio /></div>
      <div className="evidence-area" role="tabpanel" hidden={area !== "evidence"}><EvidenceLab /></div>
    </>
  );
}

initializeAuth()
  .then(() => createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>))
  .catch((error) => { document.getElementById("root")!.textContent = `Authentication failed: ${String(error)}`; });
