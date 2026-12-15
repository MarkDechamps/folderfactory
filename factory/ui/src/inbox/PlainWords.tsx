import { useEffect, useState } from "react";
import { explain, InboxItem } from "../api";
import { Prose } from "../text/Prose";

// A question box under an Inbox item: the AI explains it in plain words. It only answers; the decision stays with the person.
// Every Inbox item opens with the "wait, what?" explanation: the item in plain words, asked once and kept per item.
export function PlainWords({ item }: { item: InboxItem }) {
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    explain(item).then((r) => live && setText(r.answer), (e) => live && setErr(String(e instanceof Error ? e.message : e)));
    return () => { live = false; };
  }, [item.ticket, item.runId, item.gateId]);
  return (
    <div className="plainwords" data-testid="plain-words">
      <h4>In plain words <span className="muted">(written by the AI)</span></h4>
      {text ? <Prose text={text} /> : err ? <p className="muted">The AI could not explain this: {err}</p> : <p className="muted">Explaining…</p>}
    </div>
  );
}
