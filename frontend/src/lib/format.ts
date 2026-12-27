import { inCloud } from "./features";
import { lang, locale, tr } from "./i18n";
const nf = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 });
const nf1 = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });

export const num = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(v);
export const n2 = (v?: number | null) => (v == null ? "—" : nf.format(v));
export const n1 = (v?: number | null) => (v == null ? "—" : nf1.format(v));

let workshopCurrency = "EUR";
/** Currency of the workshop (Settings › Costs), used when a value carries none of its own. */
export function setCurrency(c: string | null | undefined) { if (c && /^[A-Za-z]{3}$/.test(c)) workshopCurrency = c.toUpperCase(); }

export function money(v: number | null | undefined, currency = workshopCurrency) {
  if (v == null) return "—";
  try {
    return new Intl.NumberFormat(locale, { style: "currency", currency }).format(v);
  } catch {
    return `${nf.format(v)} ${currency}`;
  }
}

export function dateTime(ts?: number | null) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString(locale, { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function date(ts?: number | null) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleDateString(locale);
}

export function ago(ts?: number | null) {
  if (!ts) return "—";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return tr("à l'instant");
  if (s < 3600) return tr("il y a {0} min", { 0: Math.floor(s / 60) });
  if (s < 86400) return tr("il y a {0} h", { 0: Math.floor(s / 3600) });
  if (s < 86400 * 7) return tr("il y a {0} j", { 0: Math.floor(s / 86400) });
  return date(ts);
}

export function duration(s?: number | null) {
  if (s == null) return "—";
  const all = Math.round(s / 60);         // rounded once: 1 h 59 min 40 s is 2 h 00, not "1 h 60"
  const h = Math.floor(all / 60), m = all % 60;
  if (h === 0) return `${m} min`;
  return `${h} h ${String(m).padStart(2, "0")}`;
}

export function bytes(n?: number | null) {
  if (n == null) return "—";
  // French uses "octet": o, Ko, Mo, Go
  const u = lang === "fr" ? ["o", "Ko", "Mo", "Go"] : ["B", "KB", "MB", "GB"];
  if (n < 1024) return `${n} ${u[0]}`;
  if (n < 1024 ** 2) return `${nf1.format(n / 1024)} ${u[1]}`;
  if (n < 1024 ** 3) return `${nf1.format(n / 1024 ** 2)} ${u[2]}`;
  return `${nf1.format(n / 1024 ** 3)} ${u[3]}`;
}

export const unitOf = (kind: string) => (kind === "resin" ? "ml" : "g");

export const PRINT_STATUS: Record<string, { label: string; tone: string }> = {
  planned: { label: tr("Planifiée"), tone: "" },
  printing: { label: tr("En cours"), tone: "info" },
  success: { label: tr("Réussie"), tone: "ok" },
  failed: { label: tr("Échouée"), tone: "err" },
  cancelled: { label: tr("Annulée"), tone: "warn" },
};

export const PRINTER_STATE: Record<string, { label: string; tone: string }> = {
  printing: { label: tr("Impression"), tone: "info" },
  paused: { label: tr("En pause"), tone: "warn" },
  finished: { label: tr("Terminée"), tone: "ok" },
  idle: { label: tr("Disponible"), tone: "ok" },
  busy: { label: tr("Occupée"), tone: "info" },
  error: { label: tr("Erreur"), tone: "err" },
  offline: { label: tr("Hors ligne"), tone: "err" },
  connecting: { label: tr("Connexion…"), tone: "" },
  unmonitored: { label: tr("Non connectée"), tone: "" },
  bridge_offline: { label: tr("Bridge hors ligne"), tone: "warn" },
  unknown: { label: tr("Inconnu"), tone: "" },
};

/** Words some firmwares send as they are ("printing", "standby"): the translated state says it better. */
const RAW_STATE = /^(printing|paused|standby|complete|cancelled|error|ready|operational)$/i;

/** The state of a printer in words: the machine's own detail ("Homing", "Exposure") when it gives one. In the
 *  cloud that detail comes in the language of the Bridge, so the state itself is shown. */
export function stateLabel(s: any): string {
  const known = (PRINTER_STATE[s.state] || PRINTER_STATE.unknown).label;
  return inCloud() || !s.state_label || s.state === "unmonitored" || RAW_STATE.test(s.state_label) ? known : s.state_label;
}
