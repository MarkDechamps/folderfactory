import { ReactNode, useEffect, useState } from "react";
import { getManual } from "../api";

// Inline markdown: `code`, **bold**, *italic* and [text](url). Everything else stays plain text.
function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|\[([^\]]+)\]\(([^)\s]+)\)/g;
  let last = 0;
  for (let m; (m = re.exec(text)); last = re.lastIndex) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const k = out.length;
    if (m[1] !== undefined) out.push(<code key={k}>{m[1]}</code>);
    else if (m[2] !== undefined) out.push(<b key={k}>{inline(m[2])}</b>);
    else if (m[3] !== undefined) out.push(<i key={k}>{inline(m[3])}</i>);
    else {
      const href = m[5];
      const safe = /^(https?:|#|\/)/.test(href);  // a relative file link means nothing in the browser: keep the text only
      out.push(safe ? <a key={k} href={href} target={href.startsWith("http") ? "_blank" : undefined} rel="noreferrer">{inline(m[4])}</a> : <span key={k}>{inline(m[4])}</span>);
    }
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// A table row's cells. A "|" inside `code` or escaped as "\\|" stays in its cell.
function cells(row: string): string[] {
  const out = [""];
  let code = false;
  const r = row.trim().replace(/^\||\|$/g, "");
  for (let i = 0; i < r.length; i++) {
    if (r[i] === "\\" && r[i + 1] === "|") { out[out.length - 1] += "|"; i++; }
    else if (r[i] === "`") { code = !code; out[out.length - 1] += "`"; }
    else if (r[i] === "|" && !code) out.push("");
    else out[out.length - 1] += r[i];
  }
  return out.map((c) => c.trim());
}
const isTableRule = (l: string) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(l);
const bullet = /^\s*(?:[-*]|\d+\.)\s+/;

/** Block markdown: headings, paragraphs, lists, tables, fenced and indented code. Enough for the README. */
export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    const k = blocks.length;
    if (!l.trim()) { i++; continue; }
    const fence = /^\s*```/.exec(l);
    if (fence) {
      const body: string[] = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) body.push(lines[i]);
      i++;
      blocks.push(<pre key={k}><code>{body.join("\n")}</code></pre>);
      continue;
    }
    if (/^( {4}|\t)/.test(l)) {
      const body: string[] = [];
      for (; i < lines.length && (/^( {4}|\t)/.test(lines[i]) || (!lines[i].trim() && /^( {4}|\t)/.test(lines[i + 1] ?? ""))); i++) body.push(lines[i].replace(/^( {4}|\t)/, ""));
      blocks.push(<pre key={k}><code>{body.join("\n")}</code></pre>);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(l);
    if (h) {
      const Tag = `h${Math.min(h[1].length + 1, 6)}` as "h2";  // the page title is the app's: the README's "#" becomes h2
      blocks.push(<Tag key={k}>{inline(h[2])}</Tag>);
      i++;
      continue;
    }
    if (l.trim().startsWith("|") && isTableRule(lines[i + 1] ?? "")) {
      const head = cells(l);
      const rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(cells(lines[i]));
      blocks.push(<table key={k}><thead><tr>{head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
        <tbody>{rows.map((r, j) => <tr key={j}>{r.map((c, n) => <td key={n}>{inline(c)}</td>)}</tr>)}</tbody></table>);
      continue;
    }
    if (bullet.test(l)) {
      const ordered = /^\s*\d+\./.test(l);
      const items: string[] = [];
      for (; i < lines.length && lines[i].trim(); i++) {
        if (bullet.test(lines[i])) items.push(lines[i].replace(bullet, ""));
        else items[items.length - 1] += " " + lines[i].trim();  // a wrapped item
      }
      const List = ordered ? "ol" : "ul";
      blocks.push(<List key={k}>{items.map((t, j) => <li key={j}>{inline(t)}</li>)}</List>);
      continue;
    }
    const para: string[] = [];
    for (; i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*```|\s*\|)/.test(lines[i]) && !bullet.test(lines[i]); i++) para.push(lines[i].trim());
    blocks.push(<p key={k}>{inline(para.join(" "))}</p>);
  }
  return <>{blocks}</>;
}

/** The "?" page: the factory's README, read fresh each time the page opens. */
export function Manual() {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getManual().then(setText, (e: Error) => setError(e.message)); }, []);
  if (error) return <p className="error">Cannot load the manual: {error}</p>;
  if (text === null) return <p className="muted">Loading…</p>;
  if (!text.trim()) return <p className="muted">There is no manual yet: the README is missing.</p>;
  return <article className="manual" data-testid="manual"><Markdown text={text} /></article>;
}
