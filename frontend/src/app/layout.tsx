import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { AppProviders } from "@/components/providers";
import { ModeBadge, NavLinks, ReviewerSwitcher } from "@/components/topbar";

import "./globals.css";

export const metadata: Metadata = {
  title: "SupportOps — human-approved support workflow",
  description: "Fixed-graph AI support workflow with evidence-cited drafts and human approval (synthetic demo data).",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <a className="skip-link" href="#main">
          Skip to content
        </a>
        <AppProviders>
          <header className="topbar">
            <Link href="/" className="brand">
              <span className="brand-mark" aria-hidden="true">
                SO
              </span>
              SupportOps
            </Link>
            <Suspense fallback={<nav className="nav" aria-label="Primary" />}>
              <NavLinks />
            </Suspense>
            <div className="topbar-right">
              <ReviewerSwitcher />
              <ModeBadge />
            </div>
          </header>
          <div className="notice-bar">
            Synthetic demo: “Tallyloop” and every customer are fictional. Reviewer roles are simulated and nothing is
            ever sent — approved outcomes go to a simulated outbox.
          </div>
          <main id="main" className="page">
            {children}
          </main>
        </AppProviders>
      </body>
    </html>
  );
}
