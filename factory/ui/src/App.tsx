import { useCallback, useEffect, useState } from "react";
import { answer, getInbox, getRuns, InboxItem, RunSummary } from "./api";

function usePoll<T>(load: () => Promise<T>, ms = 2000): [T | null, string | null, () => void] {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(() => {
    load().then((d) => { setData(d); setError(null); }).catch((e: Error) => setError(e.message));
  }, [load]);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, ms);
    return () => clearInterval(t);
  }, [refresh, ms]);
  return [data, error, refresh];
}

function QuestionCard({ item, done }: { item: InboxItem; done: () => void }) {
  const questions = item.questions ?? [];
  const [values, setValues] = useState<string[]>(questions.map(() => ""));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ready = values.every((v) => v.trim() !== "");
  const send = async () => {
    setBusy(true);
    try { await answer(item, { answers: values }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <>
      {item.summary && <p className="muted">{item.summary}</p>}
      {questions.map((q, i) => (
        <label key={i} className="field">
          <span>{q}</span>
          <textarea data-testid={`answer-${i}`} value={values[i]} rows={2}
            onChange={(e) => setValues(values.map((v, j) => (j === i ? e.target.value : v)))} />
        </label>
      ))}
      {error && <p className="error" role="alert">{error}</p>}
      <button data-testid="send-answers" disabled={!ready || busy} onClick={send}>Send answers</button>
    </>
  );
}

function GateCard({ item, done }: { item: InboxItem; done: () => void }) {
  const ports = Object.entries(item.outputs ?? {});
  const choice = ports.length === 1 && ports[0][1].enum ? ports[0] : null;
  const [raw, setRaw] = useState("{}");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (outputs: Record<string, unknown>) => {
    setBusy(true);
    try { await answer(item, { outputs }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  const last = item.context?.lastOutputs ?? {};
  return (
    <>
      <p className="gate-question">{item.question}</p>
      {item.context && (
        <details>
          <summary>Review pack: {item.context.completed.length} {item.context.completed.length === 1 ? "step" : "steps"} done</summary>
          <ul>{item.context.completed.map((n) => <li key={n}>{n}</li>)}</ul>
          <pre>{JSON.stringify(last, null, 2)}</pre>
        </details>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {choice ? (
        <div className="choices">
          {choice[1].enum!.map((opt) => (
            <button key={opt} data-testid={`choice-${opt}`} disabled={busy} onClick={() => send({ [choice[0]]: opt })}>{opt}</button>
          ))}
        </div>
      ) : (
        <>
          <textarea data-testid="outputs-json" value={raw} rows={3} onChange={(e) => setRaw(e.target.value)} />
          <button disabled={busy} onClick={() => { try { send(JSON.parse(raw)); } catch { setError("Not valid JSON"); } }}>Submit</button>
        </>
      )}
    </>
  );
}

function Inbox() {
  const [items, error, refresh] = usePoll(getInbox);
  if (error) return <p className="error">Cannot load the inbox: {error}</p>;
  if (!items) return <p className="muted">Loading…</p>;
  if (items.length === 0) return <p className="muted" data-testid="inbox-empty">Nothing needs you right now.</p>;
  return (
    <div className="cards">
      {items.map((it) => (
        <article key={it.gateId + it.runId} className="card" data-testid="inbox-item">
          <header>
            <strong>{it.ticket}</strong> <span className="muted">· {it.node} · {it.kind === "input" ? "question" : "approval"}</span>
          </header>
          {it.kind === "input" ? <QuestionCard item={it} done={refresh} /> : <GateCard item={it} done={refresh} />}
        </article>
      ))}
    </div>
  );
}

function ago(iso?: string | null): string {
  if (!iso) return "";
  const sec = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
  return sec < 90 ? `${sec}s` : sec < 5400 ? `${Math.round(sec / 60)}m` : `${(sec / 3600).toFixed(1)}h`;
}

function Runs() {
  const [runs, error] = usePoll<RunSummary[]>(getRuns);
  if (error) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  if (runs.length === 0) return <p className="muted">No runs yet.</p>;
  return (
    <table>
      <thead><tr><th>Ticket</th><th>Run</th><th>Status</th><th>Progress</th><th>Cost</th><th>Updated</th></tr></thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.ticket + r.runId} data-testid="run-row">
            <td>{r.ticket}</td><td>{r.runId}</td>
            <td><span className={`pill ${r.status}`} data-testid="run-status">{r.status}</span>{r.reason && <small className="muted"> {r.reason}</small>}</td>
            <td data-testid="run-progress">
              <div className="phasebar">{r.progress.steps.map((st) => <span key={st.id} className={`seg ${st.state}`} title={`${st.id}: ${st.state}`} />)}</div>
              <small>step {Math.min(r.progress.stepsDone + 1, r.progress.stepsTotal)} of {r.progress.stepsTotal}
                {r.progress.current && <> · <b>{r.progress.current.node}</b> #{r.progress.current.attempt}{r.progress.current.failedAttempts > 0 && ` (${r.progress.current.failedAttempts} failed)`} · on node {ago(r.progress.current.startedAt)}{r.progress.current.lastActivityAt && ` · active ${ago(r.progress.current.lastActivityAt)} ago`}</>}</small>
              {r.progress.lastActivity && <small className="muted"> · {r.progress.lastActivity}</small>}
            </td>
            <td>${r.progress.costUsd.toFixed(2)}</td><td className="muted">{ago(r.updatedAt)} ago</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function App() {
  const [tab, setTab] = useState<"inbox" | "runs">("inbox");
  const [inbox] = usePoll(getInbox, 3000);
  return (
    <main>
      <h1>Factory</h1>
      <nav>
        <button className={tab === "inbox" ? "active" : ""} onClick={() => setTab("inbox")} data-testid="tab-inbox">
          Inbox{inbox && inbox.length > 0 ? <span className="badge" data-testid="inbox-count">{inbox.length}</span> : null}
        </button>
        <button className={tab === "runs" ? "active" : ""} onClick={() => setTab("runs")} data-testid="tab-runs">Runs</button>
      </nav>
      {tab === "inbox" ? <Inbox /> : <Runs />}
    </main>
  );
}
