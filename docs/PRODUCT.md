# Product brief — SupportOps — AI Support Ticket Workflow

## Why
A small SaaS support team wastes time triaging tickets, reading policies, and drafting replies. A workflow must save effort without silently issuing refunds or sending unapproved messages.

## Who
Support agent, support lead (simulated approval role).

## Outcome
Turn an incoming customer-support ticket into a validated classification, evidence-backed draft response, and human-approved action plan. A fixed graph controls the process; the LLM cannot decide which unrestricted tool to execute.

## Required v1 capabilities
- Inbox with seeded tickets and filterable status, priority, category, and confidence/uncertainty indicators.
- Structured classification (billing, access, bug, how-to, other), deterministic urgency policy, policy retrieval, and draft reply with citation IDs.
- Route missing information to clarification, high-risk requests to manual handling, and ready drafts to review.
- Persist graph state and demonstrate restart-safe approval, edit/reject/approve, and replay. No real customer messages or refunds are sent.
- Show node-level run timeline, elapsed time, estimated cost when known, and draft revisions.

## Non-goals
No live help-desk integration, customer contact, refunds, user auth/SSO, or autonomous decision authority in v1. Use a simulation.

## Experience
Design around the intended work surface, not a generic blank chat screen. Start the user on a useful fictional scenario or sample dataset; show data provenance, progress, outcomes and errors. Provide keyboard-accessible controls and sensible loading/empty/error states. Public-facing demo must make the synthetic/fixture mode visible. Use domain-appropriate layout, a clean visual hierarchy and a clear action/result relationship.

## Main demonstration
Replay ticket “charged twice after plan change”; show classification, evidence, safe draft, pause, edit and approve. Replay an injection-like ticket requesting automatic refund; observe mandatory review.
