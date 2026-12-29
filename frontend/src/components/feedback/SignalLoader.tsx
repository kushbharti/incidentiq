import { cn } from "../../lib/utils";

/** Minimal circular signal loader communicating intelligent analysis. */
export function SignalLoader({
  size = 36,
  label,
  sublabel,
  className,
}: {
  size?: number;
  label?: string;
  sublabel?: string;
  className?: string;
}) {
  return (
    <div className={cn("inline-flex flex-col items-center gap-3", className)} role="status" aria-live="polite">
      <svg
        width={size}
        height={size}
        viewBox="0 0 48 48"
        fill="none"
        className="shrink-0"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id="iq-loader-grad" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">
            <stop stopColor="#2563EB" />
            <stop offset="1" stopColor="#7C3AED" />
          </linearGradient>
        </defs>
        <circle cx="24" cy="24" r="20" stroke="#E2E8F0" strokeWidth="3" />
        <g className="iq-loader-spin" style={{ transformOrigin: "24px 24px" }}>
          <path
            d="M24 4a20 20 0 0 1 17.32 10"
            stroke="url(#iq-loader-grad)"
            strokeWidth="3"
            strokeLinecap="round"
          />
          <path
            d="M24 44a20 20 0 0 1-17.32-10"
            stroke="#7C3AED"
            strokeWidth="3"
            strokeLinecap="round"
            opacity="0.55"
          />
        </g>
        <circle cx="24" cy="24" r="5" fill="url(#iq-loader-grad)" className="iq-loader-pulse" />
      </svg>
      {(label || sublabel) && (
        <div className="text-center">
          {label && <p className="text-sm font-medium text-[#0F172A]">{label}</p>}
          {sublabel && <p className="text-xs text-[#64748B] mt-0.5">{sublabel}</p>}
        </div>
      )}
    </div>
  );
}
