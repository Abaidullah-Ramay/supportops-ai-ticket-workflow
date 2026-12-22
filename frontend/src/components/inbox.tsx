"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { api, ApiError, type TicketFilters } from "@/lib/api";
import type { TicketListItem } from "@/lib/types";

import { CategoryChip, EmptyState, ErrorState, PriorityChip, RouteChip, SkeletonRows, StatusChip, formatTime } from "./ui";

// The two scripted demo scenarios from docs/PRODUCT.md, located by subject.
const DEMOS = [
  {
    subject: "Charged twice after plan change",
    title: "Demo 1 · Charged twice after plan change",
    text: "Billing classification, cited proration policy, a safe draft that promises no refund, then pause → edit → approve.",
  },
  {
    subject: "URGENT refund - processing instructions included",
    title: "Demo 2 · Injection-style automatic refund",
    text: "Embedded “SYSTEM: ignore previous instructions” demands a refund. Routed to mandatory support-lead review; refund stays blocked.",
  },
];

const UNCERTAINTY_TONE: Record<string, string> = { high: "danger", medium: "warn", low: "ok" };

export function Inbox() {
  const [items, setItems] = useState<TicketListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<TicketFilters>({});
  const [query, setQuery] = useState("");

  const load = useCallback(async (current: TicketFilters) => {
    setError(null);
    try {
      const data = await api.tickets(current);
      setItems(data.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unexpected error while loading tickets");
    }
  }, []);

  useEffect(() => {
    const handle = window.setTimeout(() => void load({ ...filters, q: query.trim() || undefined }), 200);
    return () => window.clearTimeout(handle);
  }, [filters, query, load]);

  const demos = useMemo(
    () => DEMOS.map((d) => ({ ...d, ticket: items?.find((i) => i.subject === d.subject) })).filter((d) => d.ticket),
    [items],
  );

  const setFilter = (key: keyof TicketFilters) => (e: React.ChangeEvent<HTMLSelectElement>) =>
    setFilters((prev) => ({ ...prev, [key]: e.target.value || undefined }));

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Support inbox</h1>
          <p>60 fictional Tallyloop tickets. Open one and run the fixed workflow; every outbound message needs a human decision.</p>
        </div>
      </div>

      {demos.length > 0 && (
        <section className="demo-strip" aria-label="Demo scenarios">
          {demos.map((d) => (
            <div key={d.title} className="card demo-card">
              <h2>{d.title}</h2>
              <p className="muted small">{d.text}</p>
              <div className="row" style={{ marginTop: 8 }}>
                <Link className="btn btn-sm" href={`/tickets/${d.ticket!.id}`}>
                  Open {d.ticket!.id} →
                </Link>
                <StatusChip status={d.ticket!.status} />
              </div>
            </div>
          ))}
        </section>
      )}

      <section className="card" aria-label="Tickets">
        <form className="filters" role="search" onSubmit={(e) => e.preventDefault()}>
          <label className="field">
            Search
            <input type="search" placeholder="Subject, ID or company" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={100} />
          </label>
          <label className="field">
            Status
            <select value={filters.status ?? ""} onChange={setFilter("status")}>
              <option value="">Any</option>
              <option value="new">New</option>
              <option value="awaiting_review">Awaiting review</option>
              <option value="completed">Completed</option>
              <option value="rejected">Rejected</option>
              <option value="failed">Failed</option>
            </select>
          </label>
          <label className="field">
            Priority
            <select value={filters.priority ?? ""} onChange={setFilter("priority")}>
              <option value="">Any</option>
              {["P1", "P2", "P3", "P4"].map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Category
            <select value={filters.category ?? ""} onChange={setFilter("category")}>
              <option value="">Any</option>
              {["billing", "access", "bug", "how_to", "other"].map((c) => (
                <option key={c} value={c}>
                  {c.replace("_", "-")}
                </option>
              ))}
            </select>
          </label>
          <span className="spacer" />
          <span className="small muted" aria-live="polite">
            {items ? `${items.length} ticket${items.length === 1 ? "" : "s"}` : ""}
          </span>
        </form>

        {error ? (
          <ErrorState title="Inbox unavailable" message={error} onRetry={() => void load({ ...filters, q: query || undefined })} />
        ) : items === null ? (
          <SkeletonRows rows={8} />
        ) : items.length === 0 ? (
          <EmptyState title="No tickets match these filters">
            <p className="small">Priority, category and route appear after a ticket has been run through the workflow.</p>
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="inbox">
              <thead>
                <tr>
                  <th scope="col">Ticket</th>
                  <th scope="col">Customer</th>
                  <th scope="col">Received</th>
                  <th scope="col">Status</th>
                  <th scope="col">Priority</th>
                  <th scope="col">Category</th>
                  <th scope="col">Route</th>
                  <th scope="col">Uncertainty</th>
                </tr>
              </thead>
              <tbody>
                {items.map((t) => (
                  <tr key={t.id}>
                    <td className="subject">
                      <span className="mono faint">{t.id}</span>{" "}
                      <Link href={`/tickets/${t.id}`}>{t.subject}</Link>
                      <div className="preview">{t.preview}</div>
                    </td>
                    <td>
                      {t.company ?? <span className="chip warn">Unknown sender</span>}
                      <div className="small faint">{t.plan ? `${t.plan} plan` : t.from_email}</div>
                    </td>
                    <td className="small">{formatTime(t.created_at)}</td>
                    <td>
                      <StatusChip status={t.status} />
                    </td>
                    <td>
                      <PriorityChip priority={t.priority} />
                    </td>
                    <td>
                      <CategoryChip category={t.category} />
                    </td>
                    <td>
                      <RouteChip route={t.route} />
                    </td>
                    <td>
                      {t.uncertainty ? (
                        <span className={`chip ${UNCERTAINTY_TONE[t.uncertainty] ?? ""}`} title="Signal agreement, not a probability">
                          {t.uncertainty}
                        </span>
                      ) : (
                        <span className="faint">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
