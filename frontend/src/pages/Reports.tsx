// Reports written by PRINT OS: asked for here, or made by a scenario, an analysis or a simulation.
import { del, fileUrl, get, post } from "../lib/api";
import { can, inCloud } from "../lib/features";
import { bytes, dateTime } from "../lib/format";
import { tr } from "../lib/i18n";
import { useLoad } from "../lib/store";
import { Icon } from "../ui/Icon";
import { Empty, Loading, May, Modal, useAsync } from "../ui/kit";

const KIND: Record<string, string> = { stock: tr("Stock"), activite: tr("Activité"), analyse: tr("Analyse 3D"), simulation: tr("Simulation") };

export function ReportsModal({ onClose }: { onClose: () => void }) {
  const { data, loading, reload } = useLoad(() => get<any[]>("/reports"));
  const { busy, run } = useAsync();
  const make = (path: string) => run(async () => { await post(path); reload(); });
  return (
    <Modal title={tr("Rapports")} onClose={onClose}>
      <div className="stack">
        <May do="workshop.write"><div className="row wrap">
          <button className="btn sm" disabled={busy} onClick={() => make("/reports/stock")}><Icon name="plus" size={14} />{tr("Stock")}</button>
          <button className="btn sm" disabled={busy} onClick={() => make("/reports/activity?days=7")}><Icon name="plus" size={14} />{tr("Activité, 7 jours")}</button>
          <button className="btn sm" disabled={busy} onClick={() => make("/reports/activity?days=30")}><Icon name="plus" size={14} />{tr("Activité, 30 jours")}</button>
        </div></May>
        {inCloud() && <div className="faint small">{tr("Les rapports sont gardés 90 jours.")}</div>}
        {loading && !data ? <Loading /> : !data?.length ? <Empty icon="report" title={tr("Aucun rapport")} /> : <div>
          {data.map((r) => (
            <div key={r.name} className="list-item">
              <a style={{ flex: 1, minWidth: 0 }} href={fileUrl(`/reports/file/${r.name}`)} target="_blank" rel="noreferrer">
                {KIND[r.name.split("-")[0]] || r.name}<span className="faint small"> · {dateTime(r.created_at)} · {bytes(r.size)}</span></a>
              {can("workshop.write") && <button className="btn ghost icon sm" aria-label={tr("Supprimer le rapport du {0}", { 0: dateTime(r.created_at) })} disabled={busy}
                onClick={() => run(async () => { await del(`/reports/file/${r.name}`); reload(); })}><Icon name="trash" size={14} /></button>}
            </div>))}
        </div>}
      </div>
    </Modal>
  );
}
