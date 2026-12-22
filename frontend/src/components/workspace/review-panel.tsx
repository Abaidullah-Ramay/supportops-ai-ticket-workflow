"use client";

import { useRef, useState } from "react";

import { api, ApiError, newIdempotencyKey } from "@/lib/api";
import type { DecisionAction, DraftRevision, RunView } from "@/lib/types";

import { useApp } from "../providers";
import { humanize } from "../ui";
import { evidenceAnchor } from "./evidence-panel";

const CITATION = /\[(POL-\d{2}\.\d{1,2})\]/g;

/** Render a draft with citation markers as links to the evidence panel. */
function DraftText({ body, usable }: { body: string; usable: Set<string> }) {
  const parts: React.ReactNode[] = [];
  let last = 0;
  for (const match of body.matchAll(CITATION)) {
    const index = match.index ?? 0;
    parts.push(body.slice(last, index));
    const id = match[1];
    parts.push(
      usable.has(id) ? (
        <a key={`${id}-${index}`} className="cite" href={`#${evidenceAnchor(id)}`} title="Jump to cited policy section">
          {id}
        </a>
      ) : (
        <span key={`${id}-${index}`} className="cite bad" title="Not in usable evidence">
          {id}
        </span>
      ),
    );
    last = index + match[0].length;
  }
  parts.push(body.slice(last));
  return <div className="draft-body">{parts}</div>;
}

const ROLE_LABEL = { support_agent: "support agent", support_lead: "support lead" } as const;
const OUTCOME_LABEL: Record<string, string> = {
  reply_sent: "Reply approved — recorded as sent (simulated)",
  clarification_sent: "Clarification request approved — recorded as sent (simulated)",
  holding_reply_sent: "Holding reply approved and case escalated (simulated)",
  rejected: "Draft rejected — nothing sent",
};

export function ReviewPanel({ view, onUpdated }: { view: RunView; onUpdated: (next: RunView) => void }) {
  const { reviewer } = useApp();
  const drafts = view.drafts;
  const latest: DraftRevision | undefined = drafts[drafts.length - 1];
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [mode, setMode] = useState<"idle" | "edit" | "reject">("idle");
  const [editText, setEditText] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<DecisionAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Reuse the same idempotency key if a submit fails mid-flight and the user retries,
  // so a request that actually reached the server is not applied twice.
  const pendingKey = useRef<{ action: DecisionAction; key: string } | null>(null);

  const usable = new Set((view.retrieval?.evidence ?? []).filter((e) => e.usable).map((e) => e.section_id));
  const shown = drafts.find((d) => d.version === selectedVersion) ?? latest;
  const pending = view.pending_approval;
  const roleOk = !pending || pending.required_role === "support_agent" || reviewer.role === "support_lead";
  const latestValid = latest?.validation.ok ?? false;

  async function submit(action: DecisionAction) {
    if (!pending || !latest) return;
    setError(null);
    setBusy(action);
    if (!pendingKey.current || pendingKey.current.action !== action) pendingKey.current = { action, key: newIdempotencyKey() };
    try {
      const next = await api.decide(
        view.run.id,
        {
          approval_id: pending.approval_id,
          approval_token: pending.approval_token,
          action,
          expected_draft_version: pending.draft_version,
          reviewer_name: reviewer.name.trim() || "Anonymous reviewer",
          reviewer_role: reviewer.role,
          edited_body: action === "edit" ? editText : undefined,
          note: note.trim() || undefined,
        },
        pendingKey.current.key,
      );
      pendingKey.current = null;
      setMode("idle");
      setNote("");
      setSelectedVersion(null);
      onUpdated(next);
    } catch (err) {
      if (err instanceof ApiError && err.code !== "network_error") pendingKey.current = null;
      setError(err instanceof ApiError ? `${err.message}${err.code === "stale_approval" ? " — the run changed; it has been reloaded." : ""}` : "Unexpected error");
      if (err instanceof ApiError && err.code === "stale_approval") onUpdated(await api.run(view.run.id));
    } finally {
      setBusy(null);
    }
  }

  if (!latest) {
    return (
      <section className="card">
        <div className="card-header">
          <h2>Draft &amp; review</h2>
        </div>
        <div className="card-body muted">No draft yet.</div>
      </section>
    );
  }

  return (
    <section className="card" aria-labelledby="review-title">
      <div className="card-header">
        <h2 id="review-title">Draft &amp; review</h2>
        <span className="chip outline">{humanize(latest.mode)}</span>
      </div>
      <div className="card-body stack">
        <div className="row" role="group" aria-label="Draft revisions">
          <span className="small muted">Revisions</span>
          <div className="revisions">
            {drafts.map((d) => (
              <button
                key={d.version}
                type="button"
                className="btn-sm"
                aria-pressed={shown?.version === d.version}
                onClick={() => setSelectedVersion(d.version)}
                title={`${d.author} · ${d.validation.ok ? "valid" : "failed validation"}`}
              >
                v{d.version} {d.validation.ok ? "✓" : "✗"}
              </button>
            ))}
          </div>
        </div>

        {shown && (
          <>
            <div className="row small muted">
              v{shown.version} by <span className="mono">{shown.author}</span>
              {shown.author.startsWith("model:fixture") && <span className="chip warn">simulated model output</span>}
              {shown.version !== latest.version && <span className="chip">older revision (read-only)</span>}
            </div>
            {mode === "edit" && shown.version === latest.version ? (
              <label className="field">
                Edit draft (keep [POL-xx.y] citation markers; the edit is re-validated)
                <textarea rows={14} value={editText} onChange={(e) => setEditText(e.target.value)} maxLength={4000} />
              </label>
            ) : (
              <DraftText body={shown.body} usable={usable} />
            )}
            <div className={`callout ${shown.validation.ok ? "ok" : "danger"}`} role="status">
              {shown.validation.ok ? (
                <>Validation passed · citations: {shown.validation.citations.join(", ") || "none"}</>
              ) : (
                <>
                  <strong>Validation failed — this version cannot be approved.</strong>
                  <ul className="reasons">
                    {shown.validation.issues.map((i) => (
                      <li key={i.code + i.message}>{i.message}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          </>
        )}

        {pending && (
          <div className="stack">
            <div className={`callout ${roleOk ? "info" : "warn"}`}>
              Paused for human review · approval for v{pending.draft_version} requires a{" "}
              <strong>{ROLE_LABEL[pending.required_role]}</strong>.
              {!roleOk && " Switch “Acting as” to Support lead in the header to decide."}
            </div>
            {mode === "reject" && (
              <label className="field">
                Reason for rejection (required)
                <textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
              </label>
            )}
            <div className="decision-bar">
              {mode === "idle" && (
                <>
                  <button type="button" className="btn-ok" disabled={!roleOk || !latestValid || busy !== null} onClick={() => void submit("approve")}>
                    {busy === "approve" ? <span className="spinner" aria-hidden="true" /> : null} Approve v{latest.version}
                  </button>
                  <button
                    type="button"
                    disabled={!roleOk || busy !== null}
                    onClick={() => {
                      setEditText(latest.body);
                      setSelectedVersion(null);
                      setMode("edit");
                    }}
                  >
                    Edit
                  </button>
                  <button type="button" className="btn-danger" disabled={!roleOk || busy !== null} onClick={() => setMode("reject")}>
                    Reject
                  </button>
                </>
              )}
              {mode === "edit" && (
                <>
                  <button type="button" className="btn-primary" disabled={busy !== null || !editText.trim()} onClick={() => void submit("edit")}>
                    {busy === "edit" ? <span className="spinner" aria-hidden="true" /> : null} Save as v{latest.version + 1}
                  </button>
                  <button type="button" className="btn-ghost" onClick={() => setMode("idle")}>
                    Cancel
                  </button>
                </>
              )}
              {mode === "reject" && (
                <>
                  <button type="button" className="btn-danger" disabled={busy !== null || !note.trim()} onClick={() => void submit("reject")}>
                    {busy === "reject" ? <span className="spinner" aria-hidden="true" /> : null} Confirm rejection
                  </button>
                  <button type="button" className="btn-ghost" onClick={() => setMode("idle")}>
                    Cancel
                  </button>
                </>
              )}
            </div>
            {!latestValid && mode === "idle" && <p className="small muted">Approve is disabled until a valid revision exists — edit or reject.</p>}
          </div>
        )}

        {error && (
          <div className="callout danger" role="alert">
            {error}
          </div>
        )}

        {view.outcome && (
          <div className="stack">
            <div className={`callout ${view.outcome.kind === "rejected" ? "danger" : "ok"}`} role="status">
              <strong>{OUTCOME_LABEL[view.outcome.kind] ?? view.outcome.kind}</strong>
              <div className="small">Decided by {view.outcome.decided_by}</div>
            </div>
            {view.outcome.customer_message && (
              <div>
                <h3>Customer copy (citations stripped) — written to the simulated outbox</h3>
                <div className="outcome-message" style={{ marginTop: 6 }}>
                  {view.outcome.customer_message}
                </div>
              </div>
            )}
            {view.outcome.actions.length > 0 && (
              <p className="small">
                Simulated actions: {view.outcome.actions.map((a) => humanize(a)).join(" · ")}
              </p>
            )}
          </div>
        )}

        {view.decisions.length > 0 && (
          <div>
            <h3>Decision log</h3>
            <ul className="reasons">
              {view.decisions.map((d) => (
                <li key={d.id}>
                  {d.action} v{d.draft_version} by {d.reviewer_name} ({ROLE_LABEL[d.reviewer_role]})
                  {d.note ? ` — “${d.note}”` : ""}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
