import { useState } from "react";
import { del, fileUrl, get, post } from "../lib/api";
import { dateTime } from "../lib/format";
import { refreshUnread, useLoad } from "../lib/store";
import { Badge, Card, Empty, Loading, Menu, Seg, useAsync, May } from "../ui/kit";
import { tr, trn } from "../lib/i18n";

const TONE: Record<string, string> = { info: "info", success: "ok", warning: "warn", error: "err" };

/** `extra`: what only one of the two applications has to say about them (cloud/Push.tsx). */
export default function Notifications({ extra }: { extra?: React.ReactNode }) {
  const [filter, setFilter] = useState<"all" | "unread">("all");
  const { data, loading, reload } = useLoad(() => get(`/notifications?limit=300${filter === "unread" ? "&unread=true" : ""}`), [filter]);
  const { run } = useAsync();
  const after = async () => { reload(); await refreshUnread(); };
  return (
    <>
      <div className="page-head">
        <h1>{tr("Notifications")}</h1><span className="faint">{trn("{0} non lue", "{0} non lues", data?.unread ?? 0)}</span><span className="spacer" />
        {extra}
        <Seg value={filter} onChange={setFilter} items={[["all", tr("Toutes")], ["unread", tr("Non lues")]]} />
        <May><button className="btn" disabled={!data?.unread} onClick={() => run(async () => { await post("/notifications/read-all"); await after(); })}>{tr("Tout marquer comme lu")}</button></May>
        <May><Menu className="btn icon" items={[{ label: tr("Vider les lues"), icon: "trash", danger: true, onClick: () => run(async () => { await del("/notifications"); await after(); }, tr("Notifications lues supprimées")) }]} /></May>
      </div>
      {loading && !data ? <Loading /> : <Card pad={false}>
        {data?.items.length === 0 ? <Empty icon="bell" title={tr("Aucune notification")} text={tr("Les alertes de stock, fins d'impression, erreurs machines et rapports apparaissent ici.")} /> : data?.items.map((n: any) => (
          <div key={n.id} className={`list-item notice${n.read ? " is-read" : " clickable"}`} title={n.read ? undefined : tr("Cliquer pour marquer comme lue")}
            onClick={() => { if (!n.read) run(async () => { await post(`/notifications/${n.id}/read`); await after(); }); }}>
            {!n.read && <span className="unread-dot" aria-label={tr("Non lue")} />}
            <Badge tone={TONE[n.level]} dot>{LEVEL()[n.level] || n.level}</Badge>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div><strong>{n.title}</strong></div>
              {n.body && <div className="muted small">{n.body}</div>}
              {n.data?.report && <a className="small" href={fileUrl(`/reports/file/${n.data.report}`)} target="_blank" rel="noreferrer">{tr("Ouvrir le rapport")}</a>}
              {targetOf(n.data) && <a className="small" href={`#/${targetOf(n.data)}`} onClick={(e) => { e.stopPropagation(); if (!n.read) post(`/notifications/${n.id}/read`).then(after).catch(() => undefined); }}>{tr("Ouvrir")} →</a>}
            </div>
            <span className="faint small nowrap">{dateTime(n.ts)}</span>
          </div>
        ))}
      </Card>}
    </>
  );
}

const LEVEL = (): Record<string, string> => ({ info: tr("Info"), success: tr("Succès"), warning: tr("Avertissement"), error: tr("Erreur") });

/** Page a notification is about, from the ids it carries (most specific first). */
export function targetOf(d: any): string | null {
  if (!d) return null;
  if (d.print_id) return `prints/${d.print_id}`;
  if (d.queue_item_id) return "queue";
  if (d.timer_id || d.next_timer_id) return "postprocess";
  if (d.task_id) return "maintenance";
  if (d.model_id) return `studio?model=${d.model_id}`;
  if (d.printer_id) return `printers/${d.printer_id}`;
  return null;
}
