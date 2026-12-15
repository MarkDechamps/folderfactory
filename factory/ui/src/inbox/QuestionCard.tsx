import { useState } from "react";
import { answer, InboxItem } from "../api";
import { Inline } from "../text/Inline";

// A question is written as "context line(s)" then the question on the last line.
function QuestionText({ q }: { q: string }) {
  const lines = q.split("\n").map((l) => l.trim()).filter(Boolean);
  const ask = lines[lines.length - 1] ?? q;
  return (
    <>
      {lines.slice(0, -1).map((l, i) => <span key={i} className="qctx"><Inline text={l} /></span>)}
      <span className="qask"><Inline text={ask} /></span>
    </>
  );
}

// Older questions carry the agent's own proposal inside the text ("... Proposal: yes. Confirm or correct.").
// Lift a single, clear proposal out so it becomes a recommended answer.
function liftProposal(q: string): { ask: string; proposal: string } | null {
  const parts = q.split(/\bProposals?:\s*/i);
  if (parts.length !== 2) return null;
  const proposal = parts[1].replace(/\s*(Confirm or correct( these limits)?|Confirm|Is that right)\W*$/i, "").trim();
  if (!proposal || proposal.includes("?")) return null;
  return { ask: parts[0].trim(), proposal: proposal.replace(/\.$/, "") };
}

export function QuestionCard({ item, done }: { item: InboxItem; done: () => void }) {
  const questions = item.questions ?? [];
  const [values, setValues] = useState<string[]>(questions.map(() => ""));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [remarks, setRemarks] = useState("");
  const answered = values.filter((v) => v.trim() !== "").length;
  const ready = answered === questions.length;
  const lifted = questions.map(liftProposal);
  const sug = (i: number): { answer: string; why?: string } | null =>
    item.suggestions?.[i]?.answer ? item.suggestions[i] : lifted[i] ? { answer: lifted[i]!.proposal } : null;
  const text = (i: number) => (!item.suggestions?.[i]?.answer && lifted[i] ? lifted[i]!.ask : questions[i]);
  const set = (i: number, text: string) => setValues((vs) => vs.map((v, j) => (j === i ? text : v)));
  const anySuggestion = questions.some((_, i) => sug(i));
  const send = async () => {
    setBusy(true);
    try { await answer(item, { answers: values, remarks }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <>
      {item.summary && (
        <div className="briefing"><b>What this is about</b><p><Inline text={item.summary} /></p></div>
      )}
      <p className="intro">
        {questions.length === 1 ? "I have 1 question." : `I have ${questions.length} questions.`}
        {anySuggestion && " I added my recommended answer to each. Accept it or change it."}
      </p>
      {questions.map((q, i) => {
        const s = sug(i);
        const opts = Array.from(new Set([...(s ? [s.answer] : []), ...(item.suggestions?.[i]?.options ?? [])]));
        void q;
        return (
          <section key={i} className={`question ${values[i].trim() ? "answered" : ""}`}>
            <div className="qnum">Question {i + 1} of {questions.length}</div>
            <div className="qtext"><QuestionText q={text(i)} /></div>
            {opts.length > 0 && (
              <div className="opts" data-testid={`suggestion-${i}`}>
                {opts.map((o, k) => (
                  <button key={o} type="button" className={`opt ${values[i] === o ? "chosen" : ""} ${k === 0 && s ? "recommended" : ""}`}
                    onClick={() => set(i, o)} data-testid={k === 0 && s ? `use-suggestion-${i}` : `option-${i}-${k}`}>
                    {k === 0 && s && <small>Recommended</small>}{o}
                  </button>
                ))}
              </div>
            )}
            {s?.why && <p className="why">Why: {s.why}</p>}
            <textarea data-testid={`answer-${i}`} value={values[i]} rows={2} placeholder="Or type your own answer"
              onChange={(e) => set(i, e.target.value)} />
          </section>
        );
      })}
      <section className="question">
        <div className="qnum">Optional</div>
        <div className="qtext"><span className="qask">Anything else the agent should know?</span></div>
        <textarea data-testid="remarks" value={remarks} rows={3} placeholder="Extra remarks, context or wishes (optional)"
          onChange={(e) => setRemarks(e.target.value)} />
      </section>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="choices sticky">
        <span className="muted">{answered} of {questions.length} answered</span>
        {anySuggestion && <button type="button" className="secondary" disabled={busy} data-testid="accept-all"
          onClick={() => setValues((vs) => vs.map((v, i) => (sug(i) && v.trim() === "" ? sug(i)!.answer : v)))}>Accept all recommendations</button>}
        <button data-testid="send-answers" disabled={!ready || busy} onClick={send}>Send answers</button>
      </div>
    </>
  );
}
