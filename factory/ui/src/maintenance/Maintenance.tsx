import { useState } from "react";
import { TicketStatus } from "../ticketstatus/TicketStatus";
import { Cleanup } from "./Cleanup";

type View = "ticket-status" | "cleanup";

/** Keeping things tidy: the tickets whose Jira status is off ("Ticket status"), and done tickets with their clones on disk ("Clean up"). */
export function Maintenance() {
  const [view, setView] = useState<View>("ticket-status");
  const tab = (v: View, icon: string, label: string) => (
    <button type="button" role="tab" aria-selected={view === v} className={`vtab ${view === v ? "active" : ""}`}
      onClick={() => setView(v)} data-testid={`maintenance-view-${v}`}>
      <span className="vtabicon" aria-hidden="true">{icon}</span><span className="vtablabel">{label}</span>
    </button>
  );
  return (
    <div className="inboxlayout">
      <div className="inboxviews" role="tablist" aria-label="Maintenance views" aria-orientation="vertical">
        {tab("ticket-status", "🏷️", "Ticket status")}
        {tab("cleanup", "🧹", "Clean up")}
      </div>
      <div className="inboxview" role="tabpanel">{view === "ticket-status" ? <TicketStatus /> : <Cleanup />}</div>
    </div>
  );
}
