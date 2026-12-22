// Explicit contracts for the SupportOps HTTP API (see src/supportops/api/app.py).

export type RunStatus = "queued" | "running" | "awaiting_review" | "completed" | "rejected" | "failed";
export type TicketStatus = RunStatus | "new";
export type Route = "review" | "clarify" | "escalate";
export type ReviewerRole = "support_agent" | "support_lead";
export type DecisionAction = "approve" | "edit" | "reject";

export interface ApiErrorBody {
  error: { code: string; message: string; details?: Record<string, unknown> };
}

export interface AppConfig {
  provider: "fixture" | "anthropic";
  mode_label: string;
  model: string;
  limits: {
    max_llm_calls_per_run: number;
    max_run_cost_usd: number;
    max_redraft_attempts: number;
    llm_timeout_seconds: number;
    max_ticket_chars: number;
  };
  dataset: { version: string; sha256: string; notice: string };
  simulated_roles: boolean;
  dev_approval_secret: boolean;
}

export interface TicketListItem {
  id: string;
  subject: string;
  preview: string;
  from_email: string;
  company: string | null;
  plan: string | null;
  channel: string;
  created_at: string;
  status: TicketStatus;
  run_id: string | null;
  category: string | null;
  priority: string | null;
  risk_level: string | null;
  route: Route | null;
  uncertainty: string | null;
}

export interface Ticket {
  id: string;
  from_email: string;
  subject: string;
  body: string;
  channel: string;
  created_at: string;
}

export interface Customer {
  id: string;
  company: string;
  contact_name: string;
  email: string;
  plan: string;
  seats: number;
  account_status: string;
  region: string;
}

export interface RunRow {
  id: string;
  ticket_id: string;
  status: RunStatus;
  provider: string;
  trace_id: string;
  category: string | null;
  priority: string | null;
  risk_level: string | null;
  route: Route | null;
  uncertainty: string | null;
  required_role: ReviewerRole | null;
  draft_version: number;
  llm_calls: number;
  est_cost_usd: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface TicketDetail {
  ticket: Ticket;
  customer: Customer | null;
  runs: RunRow[];
}

export interface Evidence {
  section_id: string;
  doc_id: string;
  doc_title: string;
  heading: string;
  text: string;
  audience: "customer" | "internal";
  kind: "substantive" | "standard";
  score: number;
  usable: boolean;
}

export interface ValidationIssue {
  code: string;
  message: string;
}

export interface DraftRevision {
  run_id: string;
  version: number;
  mode: "reply" | "clarification" | "holding";
  author: string;
  body: string;
  validation: { ok: boolean; issues: ValidationIssue[]; citations: string[] };
  created_at: string;
}

export interface ActionItem {
  type: string;
  executable: boolean;
  reason: string;
}

export interface DecisionRow {
  id: number;
  action: DecisionAction;
  reviewer_name: string;
  reviewer_role: ReviewerRole;
  draft_version: number;
  note: string | null;
  created_at: string;
}

export interface Outcome {
  run_id: string;
  ticket_id: string;
  kind: "reply_sent" | "clarification_sent" | "holding_reply_sent" | "rejected";
  draft_version: number | null;
  customer_message: string | null;
  actions: string[];
  decided_by: string;
  created_at: string;
}

export interface PendingApproval {
  approval_id: string;
  draft_version: number;
  required_role: ReviewerRole;
  approval_token: string;
}

export interface LlmUsage {
  provider: string;
  model: string;
  operation: string;
  latency_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
}

export interface RunView {
  run: RunRow;
  ticket_id: string;
  classification: {
    category: string;
    summary: string;
    customer_requests: string[];
    missing_information: string[];
  } | null;
  classification_source: "model" | "keyword_prior_fallback" | null;
  prior_scores: Record<string, number> | null;
  signals: string[];
  priority: { priority: string; reasons: string[] } | null;
  risk: { level: string; reasons: string[] } | null;
  uncertainty: { level: string; reasons: string[] } | null;
  possible_duplicate: { ticket_id: string; similarity: number } | null;
  retrieval: { evidence: Evidence[]; sufficient: boolean; top_score: number } | null;
  route: Route | null;
  route_reasons: string[];
  action_plan: ActionItem[];
  degraded: { step: string; code: string; message: string }[];
  input_notes: string[];
  llm_usage: LlmUsage[];
  drafts: DraftRevision[];
  decisions: DecisionRow[];
  pending_approval: PendingApproval | null;
  outcome: Outcome | null;
}

export interface RunEvent {
  id: number;
  run_id: string;
  node: string;
  status: "completed" | "paused" | "failed";
  started_at: string;
  elapsed_ms: number;
  detail: Record<string, unknown>;
}

export interface PolicySection {
  id: string;
  doc_id: string;
  heading: string;
  text: string;
  audience: "customer" | "internal";
}

export interface PolicyDoc {
  id: string;
  title: string;
  version: string;
  categories: string[];
  kind: "substantive" | "standard";
  sections: PolicySection[];
}

export interface DecisionPayload {
  approval_id: string;
  approval_token: string;
  action: DecisionAction;
  expected_draft_version: number;
  reviewer_name: string;
  reviewer_role: ReviewerRole;
  edited_body?: string;
  note?: string;
}
