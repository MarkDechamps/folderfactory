import { Approval } from "../api";

export const names = (who: string[]) => who.map((w) => "@" + w).join(", ");

/** Whether colleagues approved the pull request: a warning while they have not, never a block. */
export function ApprovalNote({ a }: { a: Approval }) {
  if (a.state === "approved") return <p className="approved" data-testid="approval">✓ <b>Approved on GitHub</b> by {names(a.approvedBy)}.</p>;
  if (a.state === "unknown") return <p className="muted" data-testid="approval">Could not check the approval on GitHub. {a.reason}</p>;
  return (
    <div className="warnbox" data-testid="approval" role="alert">
      {a.state === "changes_requested"
        ? <><b>⚠ {names(a.changesBy)} asked for changes on GitHub.</b> Read their review before you merge.</>
        : <><b>⚠ No colleague has approved the pull request yet.</b> It does not block the merge here, but the team usually approves on GitHub first.</>}
    </div>
  );
}

/** What a card at the merge step says: it waits for colleagues until the pull request is approved, then for you. */
export function MergeLine({ a }: { a: Approval | null | undefined }) {
  if (a?.state === "approved") return <div className="needs" data-testid="merge-line">Approved by {names(a.approvedBy)}: ready to merge</div>;
  if (a?.state === "changes_requested") return <div className="needs" data-testid="merge-line">{names(a.changesBy)} asked for changes on the PR</div>;
  if (a?.state === "waiting") return <div className="awaiting" data-testid="merge-line">Waiting for a colleague to approve the PR</div>;
  return <div className="needs">Waiting for you</div>;
}

/** When an approval was given, as "15 Dec 14:02" in the viewer's time zone. */
export const approvedOn = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

/** Next to a folded merge card's title: is it waiting for a colleague (yellow) or approved, by whom and when (green)? */
export function ApprovalBadge({ a }: { a: Approval }) {
  if (a.state === "approved") {
    const when = approvedOn(a.approvedAt);
    return <span className="abadge ok" data-testid="approval-badge">✓ Approved by {names(a.approvedBy)}{when && ` on ${when}`}</span>;
  }
  if (a.state === "changes_requested") return <span className="abadge wait" data-testid="approval-badge">{names(a.changesBy)} asked for changes</span>;
  if (a.state === "waiting") return <span className="abadge wait" data-testid="approval-badge">Waiting for approval</span>;
  return null;
}
