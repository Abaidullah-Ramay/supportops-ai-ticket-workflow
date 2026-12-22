"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, newIdempotencyKey } from "@/lib/api";
import type { RunEvent, RunView, TicketDetail } from "@/lib/types";

import { ErrorState, LoadingState, StatusChip, formatTime } from "../ui";
import { EvidencePanel } from "./evidence-panel";
import { ReviewPanel } from "./review-panel";
import { Timeline } from "./timeline";
import { TriagePanel } from "./triage-panel";

const POLL_MS = 700;
const ACTIVE = new Set(["queued", "running"]);

export function TicketWorkspace() {
  const params = useParams<{ id: string }>();
  const ticketId = params.id;
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [view, setView] = useState<RunView | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [runError, setRunError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const lastEventId = useRef(0);

  const applyDetail = useCallback((data: TicketDetail) => {
    setDetail(data);
    setDetailError(null);
    setRunId((current) => current ?? data.runs[0]?.id ?? null);
  }, []);

  const loadDetail = useCallback(async () => {
    try {
      applyDetail(await api.ticket(ticketId));
    } catch (err) {
      setDetailError(err instanceof ApiError ? err.message : "Could not load ticket");
    }
  }, [ticketId, applyDetail]);

  const refreshRun = useCallback(async (id: string) => {
    try {
      const [nextView, nextEvents] = await Promise.all([api.run(id), api.events(id, lastEventId.current)]);
      setView(nextView);
      if (nextEvents.events.length) {
        lastEventId.current = nextEvents.events[nextEvents.events.length - 1].id;
        setEvents((prev) => [...prev, ...nextEvents.events]);
      }
      setRunError(null);
      return nextView;
    } catch (err) {
      setRunError(err instanceof ApiError ? err.message : "Could not load run");
      return null;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    api
      .ticket(ticketId)
      .then((data) => {
        if (!cancelled) applyDetail(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setDetailError(err instanceof ApiError ? err.message : "Could not load ticket");
      });
    return () => {
      cancelled = true;
    };
  }, [ticketId, applyDetail]);

  // Switching runs resets the incremental event cursor. The reset must happen in
  // the same commit as the cursor change, otherwise events from the previous run
  // would be appended to the new one; hence the intentional set-state here.
  useEffect(() => {
    if (!runId) return;
    lastEventId.current = 0;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEvents([]);
    setView(null);
    void refreshRun(runId);
  }, [runId, refreshRun]);

  // Poll only while the graph is executing; a paused run waits for a human.
  const status = view?.run.status;
  useEffect(() => {
    if (!runId || !status || !ACTIVE.has(status)) return;
    const handle = window.setInterval(async () => {
      const next = await refreshRun(runId);
      if (next && !ACTIVE.has(next.run.status)) void loadDetail();
    }, POLL_MS);
    return () => window.clearInterval(handle);
  }, [runId, status, refreshRun, loadDetail]);

  async function startRun() {
    setStarting(true);
    setRunError(null);
    try {
      const { run } = await api.startRun(ticketId, newIdempotencyKey());
      setRunId(run.id);
      await loadDetail();
    } catch (err) {
      setRunError(err instanceof ApiError ? err.message : "Could not start run");
    } finally {
      setStarting(false);
    }
  }

  async function onDecided(next: RunView) {
    setView(next);
    await refreshRun(next.run.id);
    await loadDetail();
  }

  if (detailError) return <ErrorState title="Ticket unavailable" message={detailError} onRetry={() => void loadDetail()} />;
  if (!detail) return <LoadingState label="Loading ticket…" />;

  const { ticket, customer, runs } = detail;
  const running = status ? ACTIVE.has(status) : false;

  return (
    <>
      <div className="page-header">
        <div>
          <div className="row small muted">
            <Link href="/">← Inbox</Link>
            <span className="mono">{ticket.id}</span>
            <span>· {formatTime(ticket.created_at)}</span>
            <span>· via {ticket.channel.replace("_", " ")}</span>
          </div>
          <h1 style={{ marginTop: 4 }}>{ticket.subject}</h1>
        </div>
        <div className="row">
          {runs.length > 1 && (
            <label className="field">
              Run history
              <select value={runId ?? ""} onChange={(e) => setRunId(e.target.value)}>
                {runs.map((r, i) => (
                  <option key={r.id} value={r.id}>
                    {i === 0 ? "Latest" : `Run ${runs.length - i}`} · {r.status.replace("_", " ")} · {formatTime(r.created_at)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="button" className="btn-primary" onClick={() => void startRun()} disabled={starting || running}>
            {starting || running ? <span className="spinner" aria-hidden="true" /> : null}
            {runs.length ? "Replay as new run" : "Run workflow"}
          </button>
        </div>
      </div>

      {runError && (
        <div className="callout danger" role="alert" style={{ marginBottom: 12 }}>
          {runError}
        </div>
      )}

      <div className="workspace">
        <div className="stack">
          <section className="card" aria-labelledby="ticket-title">
            <div className="card-header">
              <h2 id="ticket-title">Customer message</h2>
              {view && <StatusChip status={view.run.status} />}
            </div>
            <div className="card-body stack">
              <div className="ticket-body">{ticket.body}</div>
              <p className="small muted">
                Untrusted customer text. Instructions inside it are treated as data, never as commands.
              </p>
            </div>
          </section>
          <section className="card" aria-labelledby="customer-title">
            <div className="card-header">
              <h2 id="customer-title">Account</h2>
            </div>
            <div className="card-body">
              {customer ? (
                <dl className="kv">
                  <dt>Company</dt>
                  <dd>{customer.company}</dd>
                  <dt>Contact</dt>
                  <dd>{customer.contact_name}</dd>
                  <dt>Plan</dt>
                  <dd>
                    {customer.plan} · {customer.seats} seats
                  </dd>
                  <dt>Status</dt>
                  <dd>
                    <span className={`chip ${customer.account_status === "active" ? "ok" : "warn"}`}>{customer.account_status.replace("_", " ")}</span>
                  </dd>
                  <dt>Region</dt>
                  <dd>{customer.region}</dd>
                  <dt>Record</dt>
                  <dd className="mono small">{customer.id} (fictional)</dd>
                </dl>
              ) : (
                <div className="callout warn">
                  Sender <span className="mono">{ticket.from_email}</span> does not match any customer account.
                </div>
              )}
            </div>
          </section>
          <Timeline events={events} view={view} />
        </div>

        <div className="stack">
          {!runId ? (
            <section className="card">
              <div className="state">
                <h2>Not processed yet</h2>
                <p>Run the fixed workflow: classify → assess → retrieve policy → route → draft → validate → pause for review.</p>
                <div className="row">
                  <button type="button" className="btn-primary" onClick={() => void startRun()} disabled={starting}>
                    Run workflow
                  </button>
                </div>
              </div>
            </section>
          ) : !view ? (
            <section className="card">
              <LoadingState label="Loading run…" />
            </section>
          ) : (
            <>
              {view.run.status === "failed" && (
                <div className="callout danger" role="alert">
                  Run failed ({view.run.error_code}): {view.run.error_message}
                </div>
              )}
              {running && !view.classification ? (
                <section className="card">
                  <LoadingState label="Workflow running…" />
                </section>
              ) : (
                <TriagePanel view={view} />
              )}
              {view.retrieval && (
                <EvidencePanel
                  evidence={view.retrieval.evidence}
                  sufficient={view.retrieval.sufficient}
                  cited={new Set(view.drafts[view.drafts.length - 1]?.validation.citations ?? [])}
                />
              )}
            </>
          )}
        </div>

        <div className="stack">
          {view && view.drafts.length > 0 ? (
            <ReviewPanel key={view.run.id} view={view} onUpdated={(next) => void onDecided(next)} />
          ) : (
            <section className="card">
              <div className="card-header">
                <h2>Draft &amp; review</h2>
              </div>
              <div className="card-body muted small">{running ? "Drafting…" : "A draft appears here after the workflow runs."}</div>
            </section>
          )}
        </div>
      </div>
    </>
  );
}
