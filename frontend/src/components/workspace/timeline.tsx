import type { RunEvent, RunView } from "@/lib/types";

// Pick a few human-meaningful fields from each node's structured event detail.
function summarize(event: RunEvent): string {
  const d = event.detail;
  const parts: string[] = [];
  const pick = (key: string, label = key) => {
    const value = d[key];
    if (value === undefined || value === null || (Array.isArray(value) && value.length === 0)) return;
    parts.push(`${label}: ${Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : String(value)}`);
  };
  switch (event.node) {
    case "ingest":
      pick("customer");
      pick("plan");
      pick("possible_duplicate_of", "duplicate of");
      break;
    case "classify":
      pick("category");
      pick("source");
      break;
    case "assess":
      pick("priority");
      pick("risk");
      pick("signals");
      break;
    case "retrieve":
      pick("sufficient");
      pick("sections");
      break;
    case "plan":
      pick("route");
      pick("required_role", "role");
      break;
    case "draft":
      pick("version", "v");
      pick("mode");
      pick("author");
      break;
    case "validate":
      pick("version", "v");
      pick("ok");
      pick("issues");
      break;
    case "await_review":
      pick("waiting_for");
      pick("action");
      break;
    case "apply_decision":
      pick("action");
      pick("reviewer");
      break;
    case "finalize":
      pick("kind");
      pick("actions");
      break;
    default:
      pick("error");
      pick("message");
      pick("reason");
  }
  if (event.status === "failed") pick("message");
  return parts.join(" · ");
}

export function Timeline({ events, view }: { events: RunEvent[]; view: RunView | null }) {
  const totalMs = events.reduce((sum, e) => sum + e.elapsed_ms, 0);
  const run = view?.run;
  const fixture = run?.provider === "fixture";
  return (
    <section className="card" aria-labelledby="timeline-title">
      <div className="card-header">
        <h2 id="timeline-title">Run timeline</h2>
        <span className="small muted">{events.length} events</span>
      </div>
      <div className="card-body stack">
        {run && (
          <dl className="kv">
            <dt>Node time</dt>
            <dd>{totalMs.toFixed(1)} ms (excludes time paused for review)</dd>
            <dt>Model calls</dt>
            <dd>
              {run.llm_calls} {fixture && <span className="faint">(fixture: deterministic, no network)</span>}
            </dd>
            <dt>Est. cost</dt>
            <dd>{run.est_cost_usd != null ? `$${run.est_cost_usd.toFixed(4)} (estimate from list prices)` : fixture ? "n/a — fixture mode" : "unknown"}</dd>
            <dt>Trace</dt>
            <dd className="mono small">{run.trace_id.slice(0, 16)}…</dd>
          </dl>
        )}
        {events.length === 0 ? (
          <p className="muted small">No events yet.</p>
        ) : (
          <ol className="timeline" aria-live="polite">
            {events.map((e) => (
              <li key={e.id}>
                <span className={`dot ${e.status}`} aria-hidden="true" />
                <div>
                  <span className="node">{e.node}</span> <span className="small faint">{e.status}</span>
                  <div className="detail">{summarize(e)}</div>
                </div>
                <span className="small faint">{e.elapsed_ms.toFixed(1)} ms</span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}
