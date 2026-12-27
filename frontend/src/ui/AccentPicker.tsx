import { ACCENTS, type Accent } from "../lib/appearance";
import { tr } from "../lib/i18n";

const ACCENT_NAME: Record<Accent, string> = {
  blue: tr("Bleu"), violet: tr("Violet"), pink: tr("Rose"), red: tr("Rouge"), orange: tr("Orange"), green: tr("Vert"), teal: tr("Turquoise"),
};
/** Swatch of each main colour: its gradient (same values as --pal-1 / --pal-2 in styles.css). */
const ACCENT_SWATCH: Record<Accent, string> = {
  blue: "linear-gradient(135deg, #7cc0ff, #3b3dff)", violet: "linear-gradient(135deg, #c9a2ff, #7b2ff2)",
  pink: "linear-gradient(135deg, #ffa3d1, #e3247f)", red: "linear-gradient(135deg, #ff9a8a, #e5243b)",
  orange: "linear-gradient(135deg, #ffc477, #f2620f)", green: "linear-gradient(135deg, #7ee0b0, #0f9d6b)",
  teal: "linear-gradient(135deg, #8ce6f0, #0b8fa8)",
};

export function AccentPicker({ value, onPick }: { value: Accent; onPick: (a: Accent) => void }) {
  return (
    <div className="swatches" role="radiogroup" aria-label={tr("Couleur principale")}>
      {ACCENTS.map((a) => (
        <button key={a} type="button" role="radio" aria-checked={value === a} title={ACCENT_NAME[a]} aria-label={ACCENT_NAME[a]}
          className={value === a ? "active" : ""} style={{ background: ACCENT_SWATCH[a] }}
          onClick={() => { onPick(a); window.dispatchEvent(new CustomEvent("printos:set-accent", { detail: a })); }} />))}
    </div>
  );
}
