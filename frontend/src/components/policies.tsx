"use client";

import { useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { PolicyDoc } from "@/lib/types";

import { ErrorState, SkeletonRows } from "./ui";

export function Policies() {
  const [docs, setDocs] = useState<PolicyDoc[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api.policies()
      .then((data) => {
        if (cancelled) return;
        setDocs(data.policies);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "Could not load policies");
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
          <h1>Policy handbook</h1>
          <p>The fictional policies the workflow retrieves and cites. Section ids (e.g. POL-01.2) are the citation ids used in drafts.</p>
        </div>
      </div>
      {error ? (
        <ErrorState title="Policies unavailable" message={error} onRetry={retry} />
      ) : docs === null ? (
        <section className="card">
          <SkeletonRows />
        </section>
      ) : (
        <div className="stack">
          {docs.map((doc) => (
            <section key={doc.id} id={doc.id} className="card policy-doc" aria-labelledby={`${doc.id}-title`}>
              <div className="card-header">
                <h2 id={`${doc.id}-title`}>
                  <span className="mono faint">{doc.id}</span> {doc.title}
                </h2>
                <div className="row">
                  {doc.categories.map((c) => (
                    <span key={c} className="chip outline">
                      {c}
                    </span>
                  ))}
                  {doc.kind === "standard" && <span className="chip info">standard</span>}
                  <span className="chip mono">{doc.version}</span>
                </div>
              </div>
              <div className="card-body">
                {doc.sections.map((s) => (
                  <div key={s.id} id={s.id} className="policy-section">
                    <div className="row">
                      <span className="chip mono accent">{s.id}</span>
                      <strong>{s.heading}</strong>
                      <span className={`chip ${s.audience === "internal" ? "warn" : ""}`}>{s.audience}</span>
                    </div>
                    <p style={{ marginTop: 6 }}>{s.text}</p>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </>
  );
}
