import { Inline } from "./Inline";

// An AI answer: paragraphs, "- " or "1. " bullets and **bold** lead-ins. Everything else stays plain text.
export function Prose({ text }: { text: string }) {
  const bold = (line: string) => line.split(/(\*\*[^*]+\*\*)/g).map((p, i) =>
    p.startsWith("**") && p.endsWith("**") && p.length > 4 ? <b key={i}><Inline text={p.slice(2, -2)} /></b> : <Inline key={i} text={p} />);
  const blocks = text.trim().split(/\n\s*\n/);
  return <>{blocks.map((b, i) => {
    const lines = b.split("\n").filter((l) => l.trim());
    const bullet = /^\s*(?:[-*]|\d+\.)\s+/;
    const lead = lines.findIndex((l) => bullet.test(l));
    if (lead === -1) return <p key={i}>{lines.map((l, j) => <span key={j}>{j > 0 && <br />}{bold(l)}</span>)}</p>;
    return <div key={i}>{lead > 0 && <p>{bold(lines.slice(0, lead).join(" "))}</p>}
      <ul>{lines.slice(lead).map((l, j) => <li key={j}>{bold(l.replace(bullet, ""))}</li>)}</ul></div>;
  })}</>;
}

// First two sentences, the rest behind "Read more".
export function Clamp({ text }: { text: string }) {
  const m = /^((?:[^.!?]+[.!?]+\s+){2})([\s\S]+)$/.exec(text);
  return m ? <><Inline text={m[1].trim()} /><details><summary>Read more</summary><Inline text={m[2]} /></details></> : <Inline text={text} />;
}
