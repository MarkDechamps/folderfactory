/** A wrench: shown while a ticket is being fixed because a test, a check or a review sent it back.
 *  Icon: "wrench" from Lucide (https://lucide.dev), ISC licence, see THIRD-PARTY-NOTICES.md. */
export function Wrench({ title = "Being fixed: a test, a check or a review sent this ticket back" }: { title?: string }) {
  return (
    <svg className="wrench" data-testid="fixing" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" role="img" aria-label={title}>
      <title>{title}</title>
      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z" />
    </svg>
  );
}
