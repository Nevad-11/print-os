/**
 * Interface translations.
 *
 * The French text written in the code is the key: tr("Enregistrer") returns it as is in
 * French and looks it up in the English / Spanish dictionaries otherwise (falling back to
 * the French text when a translation is missing, so nothing is ever blank).
 * Placeholders: tr("{0} impressions", { 0: n }) or tr("Fin vers {h}", { h }).
 *
 * The language is read once at start-up (changing it reloads the page), so module-level
 * constants built with tr() are translated too. Only the dictionary of that language is
 * downloaded (main.tsx awaits loadDictionary() before importing the app).
 */
export type Lang = "fr" | "en" | "es";
export const LANGS: { id: Lang; label: string; locale: string }[] = [
  { id: "en", label: "English", locale: "en-GB" },
  { id: "fr", label: "Français", locale: "fr-FR" },
  { id: "es", label: "Español", locale: "es-ES" },
];
const DICTS: Record<Lang, Record<string, string>> = { fr: {}, en: {}, es: {} };
const KEY = "printos.lang";
/** Name of the product: the service may give its own (PRINTOS_CLOUD_BRAND), in the page itself. The texts say "PRINT OS". */
export const brand: string = (typeof document !== "undefined" && document.documentElement.dataset.brand) || "PRINT OS";

function detect(): Lang {
  try {
    const saved = localStorage.getItem(KEY);
    if (saved === "fr" || saved === "en" || saved === "es") return saved;
  } catch { /* storage unavailable */ }
  const nav = (typeof navigator !== "undefined" ? navigator.language : "en").slice(0, 2).toLowerCase();
  return nav === "fr" ? "fr" : nav === "es" ? "es" : "en";
}

export const lang: Lang = detect();
export const locale: string = LANGS.find((l) => l.id === lang)!.locale;
if (typeof document !== "undefined") document.documentElement.lang = lang;

export async function loadDictionary(): Promise<void> {
  if (lang === "en") DICTS.en = (await import("../i18n/en.json")).default;
  else if (lang === "es") DICTS.es = (await import("../i18n/es.json")).default;
}

/**
 * Text with a count: trn("{0} pièce", "{0} pièces", n). French uses the singular for 0 and 1,
 * English and Spanish for 1 only. Both forms are translation keys.
 */
export function trn(one: string, many: string, n: number, vars?: Record<string | number, unknown>): string {
  const single = lang === "fr" ? Math.abs(n) < 2 : n === 1;
  return tr(single ? one : many, { 0: n, ...vars });
}

export function tr(text: string, vars?: Record<string | number, unknown>): string {
  let s = DICTS[lang][text] || text;
  if (brand !== "PRINT OS") s = s.replaceAll("PRINT OS", brand);
  if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k] ?? "") : m));
  return s;
}

/** Saves the language and reloads the interface in it. */
export function setLang(l: Lang) {
  try { localStorage.setItem(KEY, l); } catch { /* ignore */ }
  window.location.reload();
}
