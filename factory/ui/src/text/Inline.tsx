import { useEffect, useState } from "react";
import { getGlossary, GlossaryEntry } from "../api";

// Glossary terms found in running text become links with a tooltip. The list is loaded once per page.
let glossaryRe: RegExp | null = null;
const glossaryBySurface = new Map<string, GlossaryEntry>();
const glossaryLoaded = getGlossary().then((entries) => {
  const surfaces = entries.map((e) => e.term).sort((a, b) => b.length - a.length);
  for (const e of entries) glossaryBySurface.set(e.term.toLowerCase(), e);
  const esc = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  glossaryRe = surfaces.length ? new RegExp(`\\b(${surfaces.map(esc).join("|")})(?:s|es)?\\b`, "gi") : null;
}).catch(() => undefined);

function useGlossaryReady() {
  const [, setN] = useState(0);
  useEffect(() => { void glossaryLoaded.then(() => setN((n) => n + 1)); }, []);
}

export const glossaryHref = (slug: string) => `/#/glossary/${slug}`;

function WithTerms({ text }: { text: string }) {
  if (!glossaryRe) return <>{text}</>;
  const out: React.ReactNode[] = [];
  const seen = new Set<string>();  // link each term once per text, to keep it readable
  let last = 0;
  for (const m of text.matchAll(glossaryRe)) {
    const e = glossaryBySurface.get(m[1].toLowerCase());
    if (!e || seen.has(e.slug)) continue;
    seen.add(e.slug);
    out.push(text.slice(last, m.index));
    out.push(
      <a key={out.length} className="term" href={glossaryHref(e.slug)} target="_blank" rel="noopener noreferrer" data-tip={e.definition}>{m[0]}</a>,
    );
    last = m.index! + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

export function Inline({ text }: { text: string }) {
  useGlossaryReady();
  return <>{text.split(/(`[^`]+`)/g).map((p, i) => (p.startsWith("`") && p.endsWith("`") && p.length > 2 ? <code key={i}>{p.slice(1, -1)}</code> : <span key={i}><WithTerms text={p} /></span>))}</>;
}
