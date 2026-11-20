const nf = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });
const nf1 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

export const num = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : new Intl.NumberFormat("fr-FR", { maximumFractionDigits: digits }).format(v);
export const n2 = (v?: number | null) => (v == null ? "—" : nf.format(v));
export const n1 = (v?: number | null) => (v == null ? "—" : nf1.format(v));

export function money(v: number | null | undefined, currency = "EUR") {
  if (v == null) return "—";
  try {
    return new Intl.NumberFormat("fr-FR", { style: "currency", currency }).format(v);
  } catch {
    return `${nf.format(v)} ${currency}`;
  }
}

export function dateTime(ts?: number | null) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function date(ts?: number | null) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleDateString("fr-FR");
}

export function ago(ts?: number | null) {
  if (!ts) return "—";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "à l'instant";
  if (s < 3600) return `il y a ${Math.floor(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.floor(s / 3600)} h`;
  if (s < 86400 * 7) return `il y a ${Math.floor(s / 86400)} j`;
  return date(ts);
}

export function duration(s?: number | null) {
  if (s == null) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.round((s % 3600) / 60);
  if (h === 0) return `${m} min`;
  return `${h} h ${String(m).padStart(2, "0")}`;
}

export function bytes(n?: number | null) {
  if (n == null) return "—";
  if (n < 1024) return `${n} o`;
  if (n < 1024 ** 2) return `${nf1.format(n / 1024)} Ko`;
  if (n < 1024 ** 3) return `${nf1.format(n / 1024 ** 2)} Mo`;
  return `${nf1.format(n / 1024 ** 3)} Go`;
}

export const unitOf = (kind: string) => (kind === "resin" ? "ml" : "g");

export const PRINT_STATUS: Record<string, { label: string; tone: string }> = {
  planned: { label: "Planifiée", tone: "" },
  printing: { label: "En cours", tone: "info" },
  success: { label: "Réussie", tone: "ok" },
  failed: { label: "Échouée", tone: "err" },
  cancelled: { label: "Annulée", tone: "warn" },
};

export const PRINTER_STATE: Record<string, { label: string; tone: string }> = {
  printing: { label: "Impression", tone: "info" },
  paused: { label: "En pause", tone: "warn" },
  finished: { label: "Terminée", tone: "ok" },
  idle: { label: "Disponible", tone: "ok" },
  busy: { label: "Occupée", tone: "info" },
  error: { label: "Erreur", tone: "err" },
  offline: { label: "Hors ligne", tone: "err" },
  connecting: { label: "Connexion…", tone: "" },
  unmonitored: { label: "Non connectée", tone: "" },
  unknown: { label: "Inconnu", tone: "" },
};
