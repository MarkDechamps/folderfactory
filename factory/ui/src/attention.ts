import { useEffect, useRef } from "react";
import { inboxPoller, usePolled } from "./poll";

// The browser tab shows how many Inbox items wait: "(3) Factory" in the title and a red dot with the number on the favicon.
// When more arrive while the person is on another tab, the title flashes until they come back. No sound, no notifications.
// It shares the Inbox poller with the Nav badge, so it asks the server nothing extra.

const FLASH_MS = 1500;
const SIZE = 64;

const baseTitle = document.title.replace(/^\(\d+\) /, "");
const iconLink = () => document.querySelector<HTMLLinkElement>('link[rel~="icon"]');
const plainHref = iconLink()?.href ?? null;

/** The number on the badge: "9+" above nine. */
export const badgeLabel = (n: number) => (n > 9 ? "9+" : String(n));

/** The title with the count in front; the plain title at 0. */
export const titleWith = (n: number) => (n > 0 ? `(${n}) ${baseTitle}` : baseTitle);

let plainImage: Promise<HTMLImageElement | null> | null = null;

/** The page's own favicon as a picture to draw on; null when there is none or it does not load. */
function loadPlain(): Promise<HTMLImageElement | null> {
  plainImage ??= new Promise((resolve) => {
    if (!plainHref) return resolve(null);
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = plainHref;
  });
  return plainImage;
}

/** The favicon with a red dot and the count; without a favicon of its own, a plain dark square under the dot. */
async function badgedIcon(n: number): Promise<string | null> {
  const img = await loadPlain();
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = SIZE;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  if (img) ctx.drawImage(img, 0, 0, SIZE, SIZE);
  else { ctx.fillStyle = "#333"; ctx.fillRect(0, 0, SIZE, SIZE); }
  const r = SIZE * 0.3;
  const x = SIZE - r, y = r;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, 2 * Math.PI);
  ctx.fillStyle = "#d93025";
  ctx.fill();
  ctx.lineWidth = SIZE * 0.04;
  ctx.strokeStyle = "#fff";
  ctx.stroke();
  const label = badgeLabel(n);
  ctx.fillStyle = "#fff";
  ctx.font = `bold ${label.length > 1 ? r * 1.0 : r * 1.3}px sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, x, y + 1);
  return canvas.toDataURL("image/png");
}

function setIcon(href: string): void {
  let link = iconLink();
  if (!link) {
    link = document.createElement("link");
    link.rel = "icon";
    document.head.appendChild(link);
  }
  link.href = href;
}

/** Show the Inbox count on the browser tab, and flash the title while new items arrive on a hidden tab. Used once, at the app root. */
export function useTabAttention(): void {
  const [inbox] = usePolled(inboxPoller, 3000);
  const count = inbox?.length ?? 0;
  const seen = useRef(count); // the count the person last saw with the tab visible
  const last = useRef(count); // the count before this change
  const flash = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopFlash = () => {
    if (flash.current) clearInterval(flash.current);
    flash.current = null;
  };

  // Title and favicon follow the count. A badge drawn late (the picture still loading) is dropped if the count moved on.
  useEffect(() => {
    if (!flash.current) document.title = titleWith(count);
    let stale = false;
    if (count === 0) { if (plainHref) setIcon(plainHref); }
    else badgedIcon(count).then((href) => { if (href && !stale) setIcon(href); });
    return () => { stale = true; };
  }, [count]);

  // More items while the tab is hidden: alternate the title until the person looks. It keeps flashing while the count changes
  // and stops when nothing new is left (items answered elsewhere).
  useEffect(() => {
    const prev = last.current;
    last.current = count;
    if (document.visibilityState !== "hidden") { seen.current = count; return; }
    const wasFlashing = flash.current !== null;
    stopFlash();
    const fresh = Math.max(count - seen.current, count - prev);
    if (fresh <= 0 || !(count > prev || wasFlashing)) { document.title = titleWith(count); return; }
    let alt = false;
    flash.current = setInterval(() => {
      alt = !alt;
      document.title = alt ? `● ${fresh} new in Inbox` : titleWith(count);
    }, FLASH_MS);
  }, [count]);

  // Back on the tab: stop flashing and count everything as seen.
  useEffect(() => {
    const on = () => {
      if (document.visibilityState === "hidden") return;
      stopFlash();
      seen.current = inboxPoller.get().data?.length ?? 0;
      document.title = titleWith(seen.current);
    };
    document.addEventListener("visibilitychange", on);
    return () => { document.removeEventListener("visibilitychange", on); stopFlash(); };
  }, []);
}
