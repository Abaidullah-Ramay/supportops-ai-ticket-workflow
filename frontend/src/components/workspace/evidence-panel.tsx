import type { Evidence } from "@/lib/types";

export function evidenceAnchor(sectionId: string): string {
  return `evidence-${sectionId.replace(".", "-")}`;
}

export function EvidencePanel({
  evidence,
  sufficient,
  cited,
}: {
  evidence: Evidence[];
  sufficient: boolean;
  cited: Set<string>;
}) {
  const substantive = evidence.filter((e) => e.kind === "substantive");
  const standards = evidence.filter((e) => e.kind === "standard");
  const maxScore = Math.max(1, ...substantive.map((e) => e.score));

  const renderItem = (e: Evidence) => (
    <li
      key={e.section_id}
      id={evidenceAnchor(e.section_id)}
      className={`evidence-item ${e.usable ? "usable" : "unusable"} ${cited.has(e.section_id) ? "cited" : ""}`}
    >
      <div className="row">
        <span className="chip mono accent">{e.section_id}</span>
        <strong className="small">
          {e.doc_title} — {e.heading}
        </strong>
        <span className="spacer" />
        {cited.has(e.section_id) && <span className="chip info">cited</span>}
        <span className={`chip ${e.audience === "internal" ? "warn" : ""}`}>{e.audience}</span>
      </div>
      <p className="small" style={{ marginTop: 6 }}>
        {e.text}
      </p>
      {e.kind === "substantive" && (
        <div className="row small muted" style={{ marginTop: 6 }}>
          BM25 {e.score.toFixed(2)}
          <span className="scorebar" aria-hidden="true">
            <span style={{ width: `${Math.min(100, (e.score / maxScore) * 100)}%` }} />
          </span>
          {e.usable ? "usable as evidence" : "shown for transparency — not usable (weak or other category)"}
        </div>
      )}
    </li>
  );

  return (
    <section className="card" aria-labelledby="evidence-title">
      <div className="card-header">
        <h2 id="evidence-title">Policy evidence</h2>
        <span className={`chip ${sufficient ? "ok" : "danger"}`}>{sufficient ? "sufficient" : "insufficient — no policy to cite"}</span>
      </div>
      <div className="card-body stack">
        {substantive.length === 0 ? (
          <p className="muted small">No substantive policy section matched this ticket.</p>
        ) : (
          <ul className="plain stack">{substantive.map(renderItem)}</ul>
        )}
        <details>
          <summary className="small muted">Always-attached communication &amp; security standards ({standards.length})</summary>
          <ul className="plain stack" style={{ marginTop: 8 }}>
            {standards.map(renderItem)}
          </ul>
        </details>
      </div>
    </section>
  );
}
