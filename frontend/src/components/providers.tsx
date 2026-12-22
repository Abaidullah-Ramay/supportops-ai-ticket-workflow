"use client";

// App-wide client state: API config (fixture vs live mode) and the *simulated*
// reviewer identity. There is no authentication in this demo; the role selector
// exists to exercise the server-side role checks, which are enforced by the API.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, ApiError } from "@/lib/api";
import type { AppConfig, ReviewerRole } from "@/lib/types";

interface Reviewer {
  name: string;
  role: ReviewerRole;
}

interface AppContextValue {
  config: AppConfig | null;
  configError: string | null;
  reviewer: Reviewer;
  setReviewer: (reviewer: Reviewer) => void;
}

const DEFAULT_REVIEWER: Reviewer = { name: "Alex (agent)", role: "support_agent" };
const STORAGE_KEY = "supportops.reviewer";

const AppContext = createContext<AppContextValue | null>(null);

function readStoredReviewer(): Reviewer {
  if (typeof window === "undefined") return DEFAULT_REVIEWER;
  try {
    const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null") as Partial<Reviewer> | null;
    if (parsed && typeof parsed.name === "string" && (parsed.role === "support_agent" || parsed.role === "support_lead")) {
      return { name: parsed.name.slice(0, 80), role: parsed.role };
    }
  } catch {
    // ignore corrupt storage and fall back to the default
  }
  return DEFAULT_REVIEWER;
}

export function AppProviders({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [reviewer, setReviewerState] = useState<Reviewer>(DEFAULT_REVIEWER);

  useEffect(() => {
    // Hydrate from localStorage after mount to keep server and client markup identical.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setReviewerState(readStoredReviewer());
    api
      .config()
      .then(setConfig)
      .catch((err: unknown) => setConfigError(err instanceof ApiError ? err.message : "Could not load configuration"));
  }, []);

  const setReviewer = useCallback((next: Reviewer) => {
    setReviewerState(next);
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  }, []);

  const value = useMemo(() => ({ config, configError, reviewer, setReviewer }), [config, configError, reviewer, setReviewer]);
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside <AppProviders>");
  return ctx;
}
