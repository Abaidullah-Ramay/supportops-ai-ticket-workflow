// Typed client for the SupportOps API. All calls are same-origin (/api/*) and proxied
// to FastAPI by next.config.ts, so no API URL or secret is ever in the browser bundle.

import type {
  ApiErrorBody,
  AppConfig,
  DecisionPayload,
  PolicyDoc,
  RunEvent,
  RunRow,
  RunView,
  TicketDetail,
  TicketListItem,
  Outcome,
} from "./types";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the SupportOps API. Is it running on port 8101?");
  }
  const text = await response.text();
  const body: unknown = text ? safeJson(text) : null;
  if (!response.ok) {
    const err = (body as ApiErrorBody | null)?.error;
    if (err) throw new ApiError(response.status, err.code, err.message, err.details);
    const proxyDown = response.status >= 500 && response.status !== 503;
    throw new ApiError(
      response.status,
      proxyDown ? "api_unreachable" : "http_error",
      proxyDown ? "The API did not respond. Start it with `uv run supportops serve`." : `Request failed (${response.status})`,
    );
  }
  return body as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export interface TicketFilters {
  status?: string;
  priority?: string;
  category?: string;
  q?: string;
}

export const api = {
  config: () => request<AppConfig>("/api/config"),
  tickets: (filters: TicketFilters = {}) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
    const qs = params.toString();
    return request<{ items: TicketListItem[]; total: number }>(`/api/tickets${qs ? `?${qs}` : ""}`);
  },
  ticket: (id: string) => request<TicketDetail>(`/api/tickets/${encodeURIComponent(id)}`),
  startRun: (ticketId: string, idempotencyKey: string) =>
    request<{ run: RunRow; created: boolean }>("/api/runs", {
      method: "POST",
      body: JSON.stringify({ ticket_id: ticketId }),
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  run: (runId: string) => request<RunView>(`/api/runs/${encodeURIComponent(runId)}`),
  events: (runId: string, after = 0) =>
    request<{ events: RunEvent[] }>(`/api/runs/${encodeURIComponent(runId)}/events?after=${after}`),
  decide: (runId: string, payload: DecisionPayload, idempotencyKey: string) =>
    request<RunView & { applied: boolean }>(`/api/runs/${encodeURIComponent(runId)}/decisions`, {
      method: "POST",
      body: JSON.stringify(payload),
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  policies: () => request<{ policies: PolicyDoc[] }>("/api/policies"),
  outbox: () => request<{ items: Outcome[]; simulated: boolean }>("/api/outbox"),
};
