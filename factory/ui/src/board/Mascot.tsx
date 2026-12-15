import moodCheer from "../mascot/cheer.png";
import moodIdle from "../mascot/idle.png";
import moodKing from "../mascot/king.png";
import moodSad from "../mascot/sad.png";
import moodThink from "../mascot/think.png";
import moodWave from "../mascot/wave.png";
import { RunSummary } from "../api";
import { isStuck } from "./stuck";

/** The mascot's mood for a Run: what a glance at the board should tell. */
function moodOf(r: RunSummary): [string, string] {
  if (r.status === "succeeded") return [moodKing, "Done"];
  if (["failed", "cancelled", "aborted"].includes(r.status)) return [moodSad, "Stopped"];
  if (r.status === "waiting_gate" && r.progress?.at === "merge-approval") {
    if (r.approval?.state === "waiting") return [moodIdle, "Waiting for a colleague to approve the pull request"];
    if (r.approval?.state === "changes_requested") return [moodWave, "A colleague asked for changes on the pull request"];
    return [moodCheer, r.approval?.state === "approved" ? "Approved: ready to merge" : "Ready to merge: waiting for you"];
  }
  if (r.status === "waiting_gate" || r.status === "waiting_input") return [moodWave, "Waiting for you"];
  if (r.status === "running") return [moodThink, "Working on it"];
  return [moodIdle, "Waiting for its turn"];
}

export function Mascot({ r }: { r: RunSummary }) {
  if (isStuck(r)) {
    return <span className="mascot bomb" role="img" aria-label="Stuck: it needs you" title="Stuck: it needs you" data-testid="mascot">💣</span>;
  }
  const [src, alt] = moodOf(r);
  return <img className="mascot" src={src} alt={alt} title={alt} data-testid="mascot" />;
}
