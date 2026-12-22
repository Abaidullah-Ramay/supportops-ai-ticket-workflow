import Link from "next/link";

import type { RunView } from "@/lib/types";

import { CategoryChip, LevelChip, PriorityChip, RouteChip, humanize } from "../ui";

export function TriagePanel({ view }: { view: RunView }) {
  const { classification, priority, risk, uncertainty } = view;
  return (
    <section className="card" aria-labelledby="triage-title">
      <div className="card-header">
        <h2 id="triage-title">Triage</h2>
        <RouteChip route={view.route} />
      </div>
      <div className="card-body stack">
        {view.degraded.length > 0 && (
          <div className="callout danger" role="alert">
            <strong>Model step failed — failed safe to manual handling.</strong>
            <ul className="reasons">
              {view.degraded.map((d) => (
                <li key={`${d.step}-${d.code}`}>
                  {d.step}: {d.code} — {d.message}
                </li>
              ))}
            </ul>
          </div>
        )}
        {view.possible_duplicate && (
          <div className="callout info">
            Possible duplicate of{" "}
            <Link href={`/tickets/${view.possible_duplicate.ticket_id}`}>{view.possible_duplicate.ticket_id}</Link> (same
            sender, similarity {view.possible_duplicate.similarity}).
          </div>
        )}

        {classification && (
          <div>
            <h3>Classification</h3>
            <div className="row" style={{ marginTop: 6 }}>
              <CategoryChip category={classification.category} />
              <span className={`chip ${view.classification_source === "model" ? "" : "warn"}`}>
                {view.classification_source === "model" ? `by ${view.run.provider} provider` : "keyword-prior fallback"}
              </span>
            </div>
            <p style={{ marginTop: 6 }}>{classification.summary}</p>
            {classification.customer_requests.length > 0 && (
              <p className="small muted" style={{ marginTop: 4 }}>
                Requests: {classification.customer_requests.join(" · ")}
              </p>
            )}
            {classification.missing_information.length > 0 && (
              <p className="small muted">Model-noted gaps (hints only): {classification.missing_information.join(" · ")}</p>
            )}
          </div>
        )}

        <div className="row">
          <PriorityChip priority={priority?.priority} />
          <LevelChip level={risk?.level} label="Risk" />
          <LevelChip level={uncertainty?.level} label="Uncertainty" />
        </div>

        {priority && (
          <div>
            <h3>Priority policy</h3>
            <ul className="reasons">{priority.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}
        {risk && (
          <div>
            <h3>Risk</h3>
            <ul className="reasons">{risk.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}
        {uncertainty && (
          <div>
            <h3>Uncertainty (signal agreement, not a probability)</h3>
            <ul className="reasons">{uncertainty.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}
        {view.signals.length > 0 && (
          <div>
            <h3>Deterministic signals</h3>
            <div className="row" style={{ marginTop: 6 }}>
              {view.signals.map((s) => (
                <span key={s} className={`chip mono ${s === "injection_marker" || s === "automatic_action_demand" ? "danger" : ""}`}>
                  {s}
                </span>
              ))}
            </div>
          </div>
        )}
        {view.route_reasons.length > 0 && (
          <div>
            <h3>Routing decision</h3>
            <ul className="reasons">{view.route_reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}

        {view.action_plan.length > 0 && (
          <div>
            <h3>Action plan (simulated on approval)</h3>
            <ul className="plain actions-list" style={{ marginTop: 4 }}>
              {view.action_plan.map((a) => (
                <li key={a.type}>
                  <span className={`chip ${a.executable ? "ok" : "danger"}`} aria-label={a.executable ? "executable" : "blocked"}>
                    {a.executable ? "✓" : "⛔"}
                  </span>
                  <span>
                    <strong>{humanize(a.type)}</strong>
                    <span className="small muted"> — {a.reason}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
