import { get } from "../lib/api";
import { useLoad } from "../lib/store";
import { Empty, useNow } from "../ui/kit";
import { lang, locale, tr } from "../lib/i18n";

export function hm(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
}
export function dayLabel(ts: number) {
  const d = new Date(ts * 1000), t = new Date();
  const k = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() - new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime()) / 86400000);
  if (k === 0) return tr("Aujourd'hui");
  if (k === 1) return tr("Demain");
  return d.toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "long" });
}
export const when = (ts: number) => { const d = dayLabel(ts); return `${d === tr("Aujourd'hui") ? "" : (lang === "en" ? d : d.toLowerCase()) + " "}${hm(ts)}`; };

export function PlanPreview({ limit = 4 }: { limit?: number }) {
  const { data: plan } = useLoad(() => get("/planner/plan"));
  const now = useNow(60000);
  if (!plan) return null;
  if (!plan.configured) return <div className="list-item small"><span className="muted" style={{ flex: 1 }}>{tr("Indiquez vos horaires pour savoir quand lancer chaque impression.")}</span><a href="#/plan">{tr("Configurer")}</a></div>;
  const acts = plan.actions.filter((a: any) => (a.until ?? a.at) >= now - 1800).slice(0, limit);
  if (!acts.length) return <Empty icon="check" title={tr("Aucune intervention prévue")} />;
  return <>{acts.map((a: any, k: number) => (
    <div key={k} className="list-item small">
      <span className="nowrap" style={{ fontWeight: 600, minWidth: 92 }}>{a.at <= now + 900 ? tr("Maintenant") : when(a.at)}</span>
      <span style={{ flex: 1, minWidth: 0 }} className="truncate" title={a.text}>{a.text}</span>
    </div>))}</>;
}
