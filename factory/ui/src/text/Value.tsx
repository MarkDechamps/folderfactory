import { Inline } from "./Inline";

export const ID_RE = /^([A-Z]{1,6}-\d+)[:.]\s+([\s\S]*)$/;
const isScalar = (v: unknown) => v === null || typeof v !== "object";
export const isUrl = (v: string) => /^https?:\/\/\S+$/.test(v);
const isPath = (v: string) => /^(\/|~\/|\.\/)[^\s]*$/.test(v);

export function digest(v: unknown): string {
  if (Array.isArray(v)) return `${v.length} ${v.length === 1 ? "item" : "items"}`;
  if (v && typeof v === "object") return Object.keys(v).join(", ");
  if (typeof v === "string") return v.length > 60 ? v.slice(0, 57) + "…" : v;
  return String(v);
}

export function Value({ v }: { v: unknown }) {
  if (v === null || v === undefined) return <span className="muted">—</span>;
  if (typeof v === "boolean" || typeof v === "number") return <code>{String(v)}</code>;
  if (typeof v === "string") {
    if (isUrl(v)) return <a href={v} target="_blank" rel="noopener noreferrer">{v} ↗</a>;
    if (isPath(v)) return <code className="path">{v}</code>;
    const m = ID_RE.exec(v);
    if (m) return <div className="idrow"><span className="chip">{m[1]}</span><span className="idtext"><Inline text={m[2]} /></span></div>;
    return v.includes("\n") || v.length > 120 ? <div className="text"><Inline text={v} /></div> : <Inline text={v} />;
  }
  if (Array.isArray(v)) {
    if (v.length === 0) return <span className="muted">none</span>;
    if (v.every((x) => typeof x === "string" && ID_RE.test(x))) return <div className="idlist">{v.map((x, i) => <Value key={i} v={x} />)}</div>;
    return <ul className="vlist">{v.map((x, i) => <li key={i}><Value v={x} /></li>)}</ul>;
  }
  const entries = Object.entries(v as Record<string, unknown>);
  if (entries.length === 0) return <span className="muted">empty</span>;
  return (
    <div className="vobj">
      {entries.map(([k, x]) => isScalar(x)
        ? <div key={k} className="row"><span className="key">{k}</span><span className="val"><Value v={x} /></span></div>
        : <div key={k} className="block"><span className="key">{k}</span><div className="nest"><Value v={x} /></div></div>)}
    </div>
  );
}
