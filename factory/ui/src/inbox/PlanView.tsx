import { Inline } from "../text/Inline";

// The plan agent writes "## In short" for people and "## Details" for engineers.
export function PlanView({ plan, assumptions }: { plan: string; assumptions: string[] }) {
  const m = /^([\s\S]*?)\n?##\s*Details\s*\n([\s\S]*)$/i.exec(plan);
  const hasSummary = /^\s*##\s*In short/i.test(plan);
  const short = (m ? m[1] : plan).replace(/^##\s*In short\s*/i, "").trim();
  return (
    <div className="plan" data-testid="plan-view">
      {hasSummary ? (
        <>
          <h4>What I will build</h4>
          <div className="text"><Inline text={short} /></div>
        </>
      ) : (
        <>
          <h4>The plan, in technical words</h4>
          <p className="muted">The agent did not write a plain summary. To approve it anyway, read the text below. Or ask for a plain version in the box.</p>
          <div className="text techplan"><Inline text={short} /></div>
        </>
      )}
      {assumptions.length > 0 && (
        <>
          <h4>What I decided myself</h4>
          <p className="muted">Tell me if one of these is wrong.</p>
          <ul>{assumptions.map((a, i) => <li key={i}><Inline text={a} /></li>)}</ul>
        </>
      )}
      {m && <details><summary>Technical details</summary><div className="text"><Inline text={m[2].trim()} /></div></details>}
    </div>
  );
}

const KIND_WORDS: Record<string, string> = {
  change: "new behaviour: a test shows it is missing today and works after the change",
  guard: "already works today: a test pins it so it keeps working",
  review: "no test can check this: the code review confirms it",
};

/** How the plan proves each criterion; shown only when something else than "new behaviour" is planned, because that is what a person must agree to. */
export function ProofKinds({ kinds }: { kinds: unknown }) {
  const entries = kinds && typeof kinds === "object" ? Object.entries(kinds as Record<string, string>) : [];
  if (!entries.some(([, k]) => k !== "change")) return null;
  return (
    <div className="infobox" data-testid="proof-kinds">
      <strong>How each criterion is proven.</strong> Approving the plan also agrees to this. If one is wrong, ask for changes.
      <ul className="crit">{entries.map(([c, k]) => <li key={c}><b>{c}</b>: {KIND_WORDS[k] ?? k}</li>)}</ul>
    </div>
  );
}
