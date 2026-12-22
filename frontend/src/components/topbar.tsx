"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { useApp } from "./providers";

const LINKS = [
  { href: "/", label: "Inbox" },
  { href: "/outbox", label: "Simulated outbox" },
  { href: "/policies", label: "Policy handbook" },
];

export function NavLinks() {
  const pathname = usePathname();
  return (
    <nav className="nav" aria-label="Primary">
      {LINKS.map((link) => {
        const active = link.href === "/" ? pathname === "/" || pathname.startsWith("/tickets") : pathname.startsWith(link.href);
        return (
          <Link key={link.href} href={link.href} aria-current={active ? "page" : undefined}>
            {link.label}
          </Link>
        );
      })}
    </nav>
  );
}

export function ModeBadge() {
  const { config, configError } = useApp();
  if (configError) {
    return (
      <span className="mode-badge live" role="status">
        <span className="mode-dot" aria-hidden="true" /> API offline
      </span>
    );
  }
  if (!config) return <span className="mode-badge fixture">Checking mode…</span>;
  const live = config.provider !== "fixture";
  return (
    <span className={`mode-badge ${live ? "live" : "fixture"}`} title={config.mode_label}>
      <span className="mode-dot" aria-hidden="true" />
      {live ? `LIVE · ${config.model}` : "FIXTURE · simulated model"}
    </span>
  );
}

export function ReviewerSwitcher() {
  const { reviewer, setReviewer } = useApp();
  return (
    <div className="reviewer">
      <label htmlFor="reviewer-name">Acting as</label>
      <input
        id="reviewer-name"
        value={reviewer.name}
        maxLength={80}
        size={14}
        onChange={(e) => setReviewer({ ...reviewer, name: e.target.value })}
      />
      <label htmlFor="reviewer-role" className="sr-only">
        Simulated role
      </label>
      <select
        id="reviewer-role"
        value={reviewer.role}
        onChange={(e) => setReviewer({ ...reviewer, role: e.target.value as typeof reviewer.role })}
      >
        <option value="support_agent">Support agent</option>
        <option value="support_lead">Support lead</option>
      </select>
    </div>
  );
}
