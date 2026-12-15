import { RunSummary } from "../api";

export function Ticket({ r }: { r: RunSummary }) {
  const name = `${r.ticketKey || r.ticket}${r.ticketTitle ? `: ${r.ticketTitle}` : ""}`;
  return r.ticketUrl
    ? <a className="ticketlink" href={r.ticketUrl} target="_blank" rel="noopener noreferrer" title="Open the ticket">{name}</a>
    : <>{name}</>;
}
