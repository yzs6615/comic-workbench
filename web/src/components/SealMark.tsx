/** The geometric seal: a vermilion frame cut into manga panels (same drawing as server/brand.py). */
export function SealMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <rect x="1.6" y="1.6" width="16.8" height="16.8" fill="var(--bg-surface)" stroke="var(--accent-primary)" strokeWidth="1.6" />
      <path d="M1.6 8.6H18.4M9.6 8.6V18.4" stroke="var(--accent-primary)" strokeWidth="1.3" />
      <rect x="11.4" y="10.4" width="5.2" height="6.2" fill="var(--accent-primary)" />
      <ellipse cx="13.4" cy="5.2" rx="2.8" ry="1.8" stroke="var(--accent-primary)" strokeWidth="1.2" />
    </svg>
  );
}
