import { useEffect, useState } from "react";
import { glossaryPoller, usePolled } from "../poll";

export function Glossary({ focus }: { focus: string | null }) {
  const [entries, error] = usePolled(glossaryPoller, 30000);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    if (focus && entries) document.getElementById(`term-${focus}`)?.scrollIntoView({ block: "center" });
  }, [focus, entries]);
  if (error) return <p className="error">Cannot load the glossary: {error}</p>;
  if (!entries) return <p className="muted">Loading…</p>;
  const q = filter.trim().toLowerCase();
  const sorted = [...entries].sort((a, b) => a.term.localeCompare(b.term, undefined, { sensitivity: "base" }) || a.context.localeCompare(b.context));
  const shown = sorted.filter((e) => !q || [e.term, e.definition, e.context, ...e.avoid].some((t) => t.toLowerCase().includes(q)));
  return (
    <>
      <input className="filter" type="search" placeholder={`Filter ${entries.length} words`} value={filter} data-testid="glossary-filter"
        onChange={(e) => setFilter(e.target.value)} />
      {shown.length === 0 && <p className="muted">No word matches “{filter}”.</p>}
      <dl className="glossary">
        {shown.map((e) => (
          <div key={e.slug} id={`term-${e.slug}`} className={`entry ${e.slug === focus ? "focus" : ""}`} data-testid="glossary-entry">
            <dt><a href={`#/glossary/${e.slug}`}>{e.term}</a>{e.context && <small className="ctx">{e.context}</small>}</dt>
            <dd>{e.definition}{e.avoid.length > 0 && <span className="muted"> Do not say: {e.avoid.join(", ")}.</span>}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}
