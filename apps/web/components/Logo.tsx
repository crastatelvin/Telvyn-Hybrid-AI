export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg width="30" height="30" viewBox="0 0 32 32" role="img" aria-label="Telvyn">
        <defs>
          <linearGradient id="telvyn-mark" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#3dd6cf" />
            <stop offset="100%" stopColor="#826cff" />
          </linearGradient>
        </defs>
        <rect x="1" y="1" width="30" height="30" rx="9" fill="url(#telvyn-mark)" opacity="0.16" />
        <rect x="1" y="1" width="30" height="30" rx="9" fill="none" stroke="url(#telvyn-mark)" strokeWidth="1.3" />
        <path d="M9 10.5h14M16 10.5V23" stroke="url(#telvyn-mark)" strokeWidth="2.2" strokeLinecap="round" />
        <circle cx="23.5" cy="20.5" r="2" fill="#3dd6cf" />
      </svg>
      {!compact && (
        <span className="text-[15px] font-semibold tracking-[0.22em] text-white">
          TELVYN
        </span>
      )}
    </span>
  );
}
