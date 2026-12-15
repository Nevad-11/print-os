/** Compact illustrations for machines with no local photo. */
export function PrinterArt({ resin }: { resin: boolean }) {
  return (
    <svg viewBox="0 0 180 140" width="172" height="136" aria-hidden="true">
      <ellipse cx="92" cy="127" rx="60" ry="7" fill="var(--text)" opacity=".09" />
      <g strokeLinejoin="round" strokeLinecap="round" strokeWidth="1.5" stroke="var(--text-2)">
        {resin ? (
          <>
            <path d="M56 96V27L83 15 128 23V92L99 104Z" fill="var(--surface)" />
            <path d="M89 88V29L96 26V89Z" fill="var(--text-3)" />
            <path d="M71 48L90 39 111 42 93 52Z M71 48V53L93 57 111 47V42" fill="var(--surface-3)" />
            <path d="M57 83L83 72 125 79 99 91Z" fill="var(--accent-soft)" />
            <path
              d="M53 97V26L82 13 131 21V93L101 107Z"
              fill="var(--accent)"
              fillOpacity=".29"
              stroke="var(--accent)"
            />
            <path d="M53 26L101 34 131 21 M101 34V104" fill="none" stroke="var(--accent)" />
            <path d="M53 95L101 103 131 89V112L101 126 53 118Z" fill="var(--text-2)" />
            <path d="M101 103V126L131 112V89Z" fill="var(--text)" />
            <path d="M65 103L90 107V118L65 114Z" fill="var(--accent-soft)" />
          </>
        ) : (
          <>
            <path d="M43 103L84 84 139 95V106L97 126 43 114Z" fill="var(--text-2)" />
            <path d="M43 103L84 84 139 95 97 115Z" fill="var(--surface-3)" />
            <path d="M54 96V18L120 29V96H114V35L60 26V97Z" fill="var(--text-2)" />
            <path d="M55 91L88 76 129 84 96 100Z" fill="var(--surface)" />
            <path d="M73 87V73L87 66 103 69V83L89 90Z" fill="var(--accent)" stroke="var(--accent)" />
            <path d="M73 73L89 76 103 69 87 66Z M89 76V90" fill="var(--accent-soft)" stroke="var(--accent-soft)" />
            <path d="M54 46L120 57V63L54 52Z" fill="var(--surface-3)" />
            <path d="M82 61L86 67 90 61" fill="var(--accent)" />
            <path d="M77 42L94 45V62L77 59Z" fill="var(--text-2)" />
            <circle cx="85" cy="52" r="4" fill="var(--accent-soft)" />
            <path d="M85 43Q71 0 118 16L128 38" fill="none" />
            <path d="M55 108L73 112" stroke="var(--accent-soft)" strokeWidth="3" />
          </>
        )}
      </g>
    </svg>
  );
}
