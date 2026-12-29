/** Distinctive IncidentIQ mark: focus aperture + signal pulse + evidence node. */
export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 36 36" fill="none" aria-hidden="true" className="shrink-0">
      <defs>
        <linearGradient id="iq-brand-bg" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
          <stop stopColor="#2563EB" />
          <stop offset="1" stopColor="#7C3AED" />
        </linearGradient>
      </defs>
      <rect width="36" height="36" rx="10" fill="url(#iq-brand-bg)" />
      <circle cx="17" cy="17" r="8.5" stroke="white" strokeWidth="2.2" opacity="0.92" />
      <path
        d="M11.5 17h3l2-4 2.5 8 2-4h3"
        stroke="white"
        strokeWidth="1.9"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M23.5 23.5L28 28" stroke="white" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="27.5" cy="9.5" r="2.2" fill="#E0E7FF" />
    </svg>
  );
}
