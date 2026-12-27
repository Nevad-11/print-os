import { get } from "../lib/api";
import { can, workshopZone } from "../lib/features";
import { useLoad } from "../lib/store";
import { Empty, useNow } from "../ui/kit";
import { lang, locale, tr } from "../lib/i18n";

// The plan is written in the time of the workshop, like the sentences of the engine and the hours of presence.
const at = (ts: number, what: Intl.DateTimeFormatOptions, l = locale) => new Date(ts * 1000).toLocaleString(l, { ...what, timeZone: workshopZone() });
export const hm = (ts: number) => at(ts, { hour: "2-digit", minute: "2-digit" });
export const hourOf = (ts: number) => Number(at(ts, { hour: "2-digit", hourCycle: "h23" }, "en-GB"));
export const dayName = (ts: number, what: Intl.DateTimeFormatOptions) => at(ts, what);
const dayNumber = (ts: number) => Date.parse(at(ts, { year: "numeric", month: "2-digit", day: "2-digit" }, "en-CA")) / 86400000;      // 2026-12-27
export function dayLabel(ts: number) {
  const k = dayNumber(ts) - dayNumber(Date.now() / 1000);
  if (k === 0) return tr("Aujourd'hui");
  if (k === 1) return tr("Demain");
  return dayName(ts, { weekday: "long", day: "numeric", month: "long" });
}
export const when = (ts: number) => { const d = dayLabel(ts); return `${d === tr("Aujourd'hui") ? "" : (lang === "en" ? d : d.toLowerCase()) + " "}${hm(ts)}`; };

export function PlanPreview({ limit = 4 }: { limit?: number }) {
  const { data: plan } = useLoad(() => get("/planner/plan"));
  const now = useNow(60000);
  if (!plan) return null;
  if (!plan.configured) return <div className="list-item small"><span className="muted" style={{ flex: 1 }}>{tr("Indiquez vos horaires pour savoir quand lancer chaque impression.")}</span>{can("workshop.write") && <a href="#/plan">{tr("Configurer")}</a>}</div>;
  const acts = plan.actions.filter((a: any) => (a.until ?? a.at) >= now - 1800).slice(0, limit);
  if (!acts.length) return <Empty icon="check" title={tr("Aucune intervention prévue")} />;
  return <>{acts.map((a: any, k: number) => (
    <div key={k} className="list-item small">
      <span className="nowrap" style={{ fontWeight: 600, minWidth: 92 }}>{a.at <= now + 900 ? tr("Maintenant") : when(a.at)}</span>
      <span style={{ flex: 1, minWidth: 0 }} className="truncate" title={a.text}>{a.text}</span>
    </div>))}</>;
}
