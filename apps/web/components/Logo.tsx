import { useId } from "react";

export function Logo({ compact = false }: { compact?: boolean }) {
  const rawId = useId().replace(/[^a-zA-Z0-9]/g, "");
  const gradientId = `telvyn-mark-${rawId}`;
  return (
    <span className="group inline-flex items-center gap-2.5">
      <svg
        width="32"
        height="32"
        viewBox="0 0 32 32"
        role="img"
        aria-label="Telvyn"
        className="drop-shadow-[0_0_14px_rgba(61,214,207,0.45)] transition-transform duration-500 group-hover:rotate-[8deg]"
      >
        <defs>
          <linearGradient id={gradientId} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#3dd6cf" />
            <stop offset="55%" stopColor="#2dd4bf" />
            <stop offset="100%" stopColor="#826cff" />
          </linearGradient>
        </defs>
        <rect x="1" y="1" width="30" height="30" rx="9" fill={`url(#${gradientId})`} opacity="0.14" />
        <rect x="1" y="1" width="30" height="30" rx="9" fill="none" stroke={`url(#${gradientId})`} strokeWidth="1.3" />
        <path d="M9 10.5h14M16 10.5V23" stroke={`url(#${gradientId})`} strokeWidth="2.3" strokeLinecap="round" />
        <circle cx="23.5" cy="20.5" r="2.1" fill="#3dd6cf" />
      </svg>
      {!compact && (
        <span className="text-[15px] font-semibold tracking-[0.24em] text-white transition-colors group-hover:text-brand-300">
          TELVYN
        </span>
      )}
    </span>
  );
}
