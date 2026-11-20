import { useState } from "react";
import { del, fileUrl, get, post } from "../lib/api";
import { dateTime } from "../lib/format";
import { refreshUnread, useLoad } from "../lib/store";
import { Badge, Card, Empty, Loading, Seg, useAsync } from "../ui/kit";

const TONE: Record<string, string> = { info: "info", success: "ok", warning: "warn", error: "err" };

export default function Notifications() {
  const [filter, setFilter] = useState<"all" | "unread">("all");
  const { data, loading, reload } = useLoad(() => get(`/notifications?limit=300${filter === "unread" ? "&unread=true" : ""}`), [filter]);
  const { run } = useAsync();
  const after = async () => { reload(); await refreshUnread(); };
  return (
    <>
      <div className="page-head">
        <h1>Notifications</h1><span className="faint">{data?.unread ?? 0} non lue(s)</span><span className="spacer" />
        <Seg value={filter} onChange={setFilter} items={[["all", "Toutes"], ["unread", "Non lues"]]} />
        <button className="btn" onClick={() => run(async () => { await post("/notifications/read-all"); await after(); })}>Tout marquer comme lu</button>
        <button className="btn" onClick={() => run(async () => { await del("/notifications"); await after(); }, "Notifications lues supprimées")}>Vider les lues</button>
      </div>
      {loading && !data ? <Loading /> : <Card pad={false}>
        {data?.items.length === 0 ? <Empty icon="bell" title="Aucune notification" text="Les alertes de stock, fins d'impression, erreurs machines et rapports apparaissent ici." /> : data?.items.map((n: any) => (
          <div key={n.id} className="list-item" style={{ opacity: n.read ? 0.65 : 1 }}>
            <Badge tone={TONE[n.level]} dot>{n.level}</Badge>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div><strong>{n.title}</strong></div>
              {n.body && <div className="muted small">{n.body}</div>}
              {n.data?.report && <a className="small" href={fileUrl(`/reports/file/${n.data.report}`)} target="_blank" rel="noreferrer">Ouvrir le rapport</a>}
            </div>
            <span className="faint small nowrap">{dateTime(n.ts)}</span>
            {!n.read && <button className="btn ghost sm" onClick={() => run(async () => { await post(`/notifications/${n.id}/read`); await after(); })}>Lu</button>}
          </div>
        ))}
      </Card>}
    </>
  );
}
