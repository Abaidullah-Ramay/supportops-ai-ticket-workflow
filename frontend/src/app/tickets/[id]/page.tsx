import { Suspense } from "react";

import { LoadingState } from "@/components/ui";
import { TicketWorkspace } from "@/components/workspace/ticket-workspace";

// The workspace reads the dynamic [id] with useParams inside a Suspense boundary so
// Cache Components can prerender the shell and stream the client part.
export default function TicketPage() {
  return (
    <Suspense fallback={<LoadingState label="Loading ticket…" />}>
      <TicketWorkspace />
    </Suspense>
  );
}
