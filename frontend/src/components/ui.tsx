// Small presentational building blocks shared across pages.

import type { ReactNode } from "react";

const STATUS_LABEL: Record<string, [string, string]> = {
  new: ["New", "outline"],
  queued: ["Queued", "info"],
  running: ["Running", "info"],
  awaiting_review: ["Awaiting review", "warn"],
  completed: ["Completed", "ok"],
  rejected: ["Rejected", "danger"],
  failed: ["Failed", "danger"],
};

export function StatusChip({ status }: { status: string }) {
  const [label, tone] = STATUS_LABEL[status] ?? [status, ""];
  return (
    <span className={`chip ${tone}`}>
      {(status === "running" || status === "queued") && <span className="spinner" aria-hidden="true" />}
      {label}
    </span>
  );
}

const PRIORITY_TONE: Record<string, string> = { P1: "danger", P2: "warn", P3: "info", P4: "" };

export function PriorityChip({ priority }: { priority: string | null | undefined }) {
  if (!priority) return <span className="faint">—</span>;
  return (
    <span className={`chip ${PRIORITY_TONE[priority] ?? ""}`} title="Deterministic urgency policy v1">
      {priority}
    </span>
  );
}

const LEVEL_TONE: Record<string, string> = { high: "danger", medium: "warn", low: "ok" };

export function LevelChip({ level, label }: { level: string | null | undefined; label: string }) {
  if (!level) return <span className="faint">—</span>;
  return (
    <span className={`chip ${LEVEL_TONE[level] ?? ""}`}>
      {label}: {level}
    </span>
  );
}

const ROUTE_LABEL: Record<string, [string, string]> = {
  review: ["Agent review", "accent"],
  clarify: ["Clarification", "info"],
  escalate: ["Escalated · lead", "danger"],
};

export function RouteChip({ route }: { route: string | null | undefined }) {
  if (!route) return <span className="faint">—</span>;
  const [label, tone] = ROUTE_LABEL[route] ?? [route, ""];
  return <span className={`chip ${tone}`}>{label}</span>;
}

export function CategoryChip({ category }: { category: string | null | undefined }) {
  if (!category) return <span className="faint">—</span>;
  return <span className="chip outline">{category.replace("_", "-")}</span>;
}

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="state" role="status" aria-live="polite">
      <div className="row">
        <span className="spinner" aria-hidden="true" /> {label}
      </div>
    </div>
  );
}

export function SkeletonRows({ rows = 6 }: { rows?: number }) {
  return (
    <div className="card-body stack" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton" style={{ width: `${70 + ((i * 13) % 30)}%` }} />
      ))}
    </div>
  );
}

export function ErrorState({ title, message, onRetry }: { title: string; message: string; onRetry?: () => void }) {
  return (
    <div className="state" role="alert">
      <h2>{title}</h2>
      <p>{message}</p>
      {onRetry && (
        <div className="row">
          <button type="button" onClick={onRetry}>
            Retry
          </button>
        </div>
      )}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state">
      <h2>{title}</h2>
      {children}
    </div>
  );
}

export function formatTime(iso: string): string {
  const date = new Date(iso);
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function humanize(value: string): string {
  return value.replaceAll("_", " ");
}
