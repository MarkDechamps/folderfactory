import { useEffect, useState } from "react";
import { askAbout, getThread, InboxItem } from "../api";
import { Prose } from "../text/Prose";

export function AskBox({ item, onTask }: { item: InboxItem; onTask?: (task: string) => void }) {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [thread, setThread] = useState<{ q: string; a?: string; task?: string | null; err?: string }[]>([]);
  // The thread is kept beside the item: earlier questions come back after a reload, and the AI sees them when it answers the next one.
  useEffect(() => {
    let live = true;
    getThread(item).then((r) => live && setThread((t) => [...r.turns.map((x) => ({ q: x.question, a: x.answer, task: x.task })), ...t]), () => {});
    return () => { live = false; };
  }, [item.ticket, item.runId, item.gateId]);
  const send = async () => {
    const question = q.trim();
    if (!question || busy) return;
    setBusy(true);
    setQ("");
    setThread((t) => [...t, { q: question }]);
    try {
      const r = await askAbout(item, question);
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, a: r.answer, task: r.task } : x)));
    } catch (e) {
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, err: String(e instanceof Error ? e.message : e) } : x)));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="askbox" data-testid="ask">
      {thread.map((m, i) => (
        <div key={i} className="askturn">
          <p className="askq">{m.q}</p>
          {m.a ? <><div className="aska" data-testid="ask-answer"><Prose text={m.a} /></div>
            {m.task && onTask && <button className="secondary" data-testid="ask-use-task" onClick={() => onTask(m.task!)}>Use this as the instruction below</button>}</> : m.err ? <p className="error">{m.err}</p> : <p className="muted">Thinking…</p>}
        </div>
      ))}
      <label className="fieldlabel" htmlFor="ask-input">Ask the AI <span className="muted">(it only explains; it never decides for you)</span></label>
      <div className="askrow">
        <input id="ask-input" value={q} placeholder="Not sure? Ask the AI about this…" data-testid="ask-input" maxLength={2000}
               onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") send(); }} />
        <button className="secondary" disabled={busy || !q.trim()} onClick={send} data-testid="ask-send">{busy ? "…" : "Ask"}</button>
      </div>
    </div>
  );
}
