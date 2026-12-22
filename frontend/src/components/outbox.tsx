"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { Outcome } from "@/lib/types";

import { EmptyState, ErrorState, SkeletonRows, formatTime, humanize } from "./ui";

export function Outbox() {
  const [items, setItems] = useState<Outcome[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api.outbox()
      .then((data) => {
        if (cancelled) return;
        setItems(data.items);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "Could not load outbox");
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const retry = () => {
    setError(null);
    setAttempt((n) => n + 1);
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Simulated outbox</h1>
          <p>Every human decision that ended a run. Nothing here was sent anywhere; actions are recorded, not executed.</p>
        </div>
      </div>
      <section className="card">
        {error ? (
          <ErrorState title="Outbox unavailable" message={error} onRetry={retry} />
        ) : items === null ? (
          <SkeletonRows />
        ) : items.length === 0 ? (
          <EmptyState title="No decisions yet">
            <p>
              Approve or reject a draft from the <Link href="/">inbox</Link> and it will appear here.
            </p>
          </EmptyState>
        ) : (
          <ul className="plain">
            {items.map((o) => (
              <li key={o.run_id} className="card-body" style={{ borderBottom: "1px solid var(--border)" }}>
                <div className="row">
                  <Link className="mono" href={`/tickets/${o.ticket_id}`}>
                    {o.ticket_id}
                  </Link>
                  <span className={`chip ${o.kind === "rejected" ? "danger" : "ok"}`}>{humanize(o.kind)}</span>
                  <span className="small muted">
                    by {o.decided_by} · {formatTime(o.created_at)}
                    {o.draft_version ? ` · draft v${o.draft_version}` : ""}
                  </span>
                </div>
                {o.customer_message && (
                  <div className="outcome-message" style={{ marginTop: 8 }}>
                    {o.customer_message}
                  </div>
                )}
                {o.actions.length > 0 && <p className="small muted" style={{ marginTop: 6 }}>Simulated actions: {o.actions.map(humanize).join(" · ")}</p>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
