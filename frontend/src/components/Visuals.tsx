export function BrandMark() {
  return <span className="brand-mark" aria-hidden="true">
    <svg viewBox="0 0 40 40" focusable="false">
      <g transform="rotate(-8 20 20)">
        <circle cx={20} cy={20} r={9} />
        <path d="M20 6v28" />
      </g>
    </svg>
  </span>;
}

export function SearchIcon() {
  return <svg className="search-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
    <circle cx={10} cy={10} r={6} /><path d="m15 15 5 5" />
  </svg>;
}

export function Thumbnail({ seed, label }: { seed: string; label?: string }) {
  const initial = label?.trim().charAt(0).toLocaleUpperCase("fr-FR");
  const variant = Array.from(seed).reduce((sum, char) => sum + char.charCodeAt(0), 0) % 3;
  return <svg className="thumbnail" viewBox="0 0 320 200" aria-hidden="true" focusable="false">
    <circle className="thumbnail-halo" cx={160} cy={97} r={67} />
    {initial && /\p{L}/u.test(initial) ? <text className="thumbnail-initial" x={160} y={116} textAnchor="middle">{initial}</text>
    : <g className="thumbnail-drawing">
      {variant === 0 && <path d="m110 77 50-25 50 25v54l-50 26-50-26Zm0 0 50 27 50-27m-50 27v53m-25-67 50-27" />}
      {variant === 1 && <path d="M147 57h26v27l24 33c11 16 1 36-17 36h-40c-18 0-28-20-17-36l24-33Zm-5 0h36m-54 62c28 17 45-9 72 0" />}
      {variant === 2 && <path d="M136 74h48l13 69h-74Zm12 0V64a12 12 0 0 1 24 0v10m-44 51h64m-48-28h32" />}
    </g>}
  </svg>;
}
