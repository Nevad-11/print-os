import { Farm } from "../ui/Farm";
import { useSwitch } from "../lib/preferences";
import { useMemo, useState } from "react";
import { get, post } from "../lib/api";
import { duration, n2, PRINTER_STATE } from "../lib/format";
import { tr, trn } from "../lib/i18n";
import { CMD_ICON, cmdLabel, type Cmd } from "../lib/links";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Loading, Progress, Seg } from "../ui/kit";

import { Icon } from "../ui/Icon";

export const connLabel = (t?: string) => ({ sdcp: tr("SDCP (Wi-Fi)"), octoprint: "OctoPrint", moonraker: tr("Moonraker"), prusalink: "PrusaLink", bambu: "Bambu Lab", serial: "USB", none: tr("Sans connexion") } as Record<string, string>)[t || "none"] || t || "—";

const BULK: Cmd[] = ["pause", "resume", "stop"];
type Filter = "all" | "busy" | "free" | "problem";

const isBusy = (s: any) => s?.state === "printing" || s?.state === "paused";
const isFree = (s: any) => s?.online && s.state === "idle";
const isProblem = (s: any) => s?.state === "error" || s?.state === "offline";

/** Every printer at a glance, with the commands each one announces, alone or several at once. */
export function Fleet({ onAdd, onFind }: { onAdd: () => void; onFind: () => void }) {
  const { data: printers, error, loading } = useLoad(() => get("/printers"));
  const live = useStore((s) => s.printers);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [filter, setFilter] = useState<Filter>("all");
  const [confirm, setConfirm] = useState<{ cmd: Cmd; ids: number[] } | null>(null);
  const [farm,setFarm] = useSwitch("farm");
  const {data: insights} = useLoad(() => farm ? get("/insights") : Promise.resolve(null), [farm]);

  const rows: { p: any; s: any }[] = useMemo(() => (printers || []).map((p: any) => ({ p, s: live[p.id] || p.live || {} })), [printers, live]);
  if (loading && !printers) return <Loading />;
  const shown = rows.filter(({ s }) => filter === "all" || (filter === "busy" ? isBusy(s) : filter === "free" ? isFree(s) : isProblem(s)));
  const can = (id: number, c: Cmd) => !!(live[id] || rows.find((r) => r.p.id === id)?.s)?.commands?.includes(c);
  const selected = [...sel].filter((id) => rows.some((r) => r.p.id === id));
  const toggle = (id: number) => setSel((o) => { const n = new Set(o); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const nameOf = (id: number) => rows.find((r) => r.p.id === id)?.p.name || `#${id}`;
  const printing = rows.filter(({ s }) => s.state === "printing").map(({ p }) => p.id);

  const send = async (cmd: Cmd, ids: number[]) => {
    const out = await post("/printers/commands", { command: cmd, printer_ids: ids });
    if (out.failed) toast("warning", tr("{0} : {1} OK · {2} en échec", { 0: cmdLabel(cmd), 1: out.ok, 2: out.failed }),
      out.results.filter((r: any) => !r.ok).map((r: any) => `${r.name || r.printer_id} : ${r.error}`).join("\n"));
    else toast("success", trn("{0} : envoyée à {1} machine", "{0} : envoyée à {1} machines", out.ok, { 0: cmdLabel(cmd), 1: out.ok }));
  };

  const counts = { all: rows.length, busy: rows.filter((r) => isBusy(r.s)).length, free: rows.filter((r) => isFree(r.s)).length, problem: rows.filter((r) => isProblem(r.s)).length };
  return (
    <>
      <div className="page-head"><h1>{tr("Imprimantes")}</h1><span className="spacer" />
        <button className="btn" onClick={onFind}><Icon name="search" />{tr("Rechercher des imprimantes")}</button>
        <button className="btn primary" onClick={onAdd}><Icon name="plus" />{tr("Ajouter")}</button>
      </div>
      <ErrorBox error={error} />
      <div className="row between wrap" style={{ marginBottom: 12, gap: 10 }}>
        <Seg value={filter} onChange={setFilter} items={[["all", tr("Toutes ({0})", { 0: counts.all })], ["busy", tr("En cours ({0})", { 0: counts.busy })], ["free", tr("Libres ({0})", { 0: counts.free })], ["problem", tr("À vérifier ({0})", { 0: counts.problem })]]} />
        <div className="row wrap">
          <label className="check"><input type="checkbox" checked={farm} onChange={e=>setFarm(e.target.checked)}/>{tr("Mode ferme")}</label>
          {printing.length > 0 && <button className="btn danger sm" onClick={() => setConfirm({ cmd: "pause", ids: printing })}><Icon name="pause" />{tr("Tout mettre en pause ({0})", { 0: printing.length })}</button>}
        </div>
        {selected.length > 0 && <div className="row wrap" style={{ gap: 6 }}>
          <span className="small muted">{trn("{0} sélectionnée", "{0} sélectionnées", selected.length)}</span>
          {BULK.map((c) => { const ok = selected.filter((id) => can(id, c)); return (
            <button key={c} className={`btn sm ${c === "stop" ? "danger" : ""}`} disabled={!ok.length} onClick={() => setConfirm({ cmd: c, ids: ok })}
              title={ok.length < selected.length ? trn("{0} machine sur {1} accepte cette commande maintenant", "{0} machines sur {1} acceptent cette commande maintenant", ok.length, { 1: selected.length }) : undefined}>
              <Icon name={CMD_ICON[c]} size={14} />{cmdLabel(c)} ({ok.length})</button>); })}
          <button className="btn ghost sm" onClick={() => setSel(new Set())}>{tr("Désélectionner")}</button>
        </div>}
      </div>
      {rows.length === 0 ? <Card><Empty icon="printer" title={tr("Aucune imprimante")} text={tr("Ajoutez vos machines résine et FDM pour suivre leur état et leur historique.")} /></Card> :
        shown.length === 0 ? <Card><Empty icon="check" title={tr("Aucune machine dans ce filtre")} /></Card> :
          <div className="fleet">{shown.map(({ p, s }) => {
            const meta = PRINTER_STATE[s.state] || PRINTER_STATE.unknown;
            const cmds: Cmd[] = (s.commands || []).filter((c: string) => c in CMD_ICON);
            const temps = s.temperatures || {};
            return (
              <Card key={p.id} className={sel.has(p.id) ? "selected" : ""}>
                <div className="stack" style={{ gap: 8 }}>
                  <div className="row" style={{ gap: 8 }}>
                    <input type="checkbox" checked={sel.has(p.id)} onChange={() => toggle(p.id)} aria-label={tr("Sélectionner {0}", { 0: p.name })} />
                    <a href={`#/printers/${p.id}`} className="truncate" style={{ fontWeight: 600, flex: 1 }} title={tr("Vue d'ensemble")}>{p.name} <Icon name="right" size={12}/></a>
                    <Badge tone={meta.tone} dot>{s.state_label && s.state !== "unmonitored" ? s.state_label : meta.label}</Badge>
                  </div>
                  <div className="muted small">{[p.manufacturer, p.model, p.kind === "resin" ? tr("Résine") : "FDM", connLabel(p.connection?.type)].filter(Boolean).join(" · ")}</div>
                  <div className="faint small">{p.build_x ? tr("{0} × {1} × {2} mm", { 0: n2(p.build_x), 1: n2(p.build_y), 2: n2(p.build_z) }) : tr("Volume non renseigné")}</div>
                  {farm && <Farm id={p.id} resin={p.kind==="resin"} printing={s.state==="printing"} usage={insights?.usage.filter((m:any)=>m.printer_id===p.id) || []}/>}
                  {isBusy(s) ? <>
                    <div className="small truncate" title={s.filename}>{s.filename || tr("Impression en cours")}</div>
                    <Progress value={s.progress} />
                    {s.state==="printing" && s.remaining_s>0 && <div className="small">{tr("Fin estimée")} · {new Date(Date.now()+s.remaining_s*1000).toLocaleString()}</div>}
                    <div className="row between small muted">
                      <span>{s.progress != null ? `${Math.round(s.progress * 100)} %` : "—"}{s.layer_total ? ` · ${tr("couche {0}/{1}", { 0: s.layer_current, 1: s.layer_total })}` : ""}</span>
                      <span>{s.remaining_s ? tr("reste {0}", { 0: duration(s.remaining_s) }) : ""}</span>
                    </div>
                  </> : s.error ? <div className="small" style={{ color: "var(--err)" }}>{s.error}</div> : null}
                  {(temps.extruder != null || temps.heater_bed != null) && <div className="faint small">
                    {temps.extruder != null && <span>{tr("Buse")} {Math.round(temps.extruder)}°{temps.extruder_target ? ` / ${Math.round(temps.extruder_target)}°` : ""} </span>}
                    {temps.heater_bed != null && <span>· {tr("Plateau")} {Math.round(temps.heater_bed)}°{temps.heater_bed_target ? ` / ${Math.round(temps.heater_bed_target)}°` : ""}</span>}
                  </div>}
                  <div className="row wrap" style={{ gap: 6 }}>
                    {cmds.map((c) => <button key={c} className={`btn sm ${c === "stop" ? "danger" : ""}`} onClick={() => setConfirm({ cmd: c, ids: [p.id] })}><Icon name={CMD_ICON[c]} size={14} />{cmdLabel(c)}</button>)}
                    {p.connection?.type && p.connection.type !== "none" && s.online && <button className="btn sm" onClick={() => go(`printers/${p.id}?tab=machine`)}><Icon name="wrench" size={14} />{tr("Commandes machine")}</button>}
                  </div>
                </div>
              </Card>);
          })}</div>}
      {confirm && <Confirm title={cmdLabel(confirm.cmd)} danger={confirm.cmd === "stop"} confirmLabel={cmdLabel(confirm.cmd)}
        text={<div className="stack" style={{ gap: 6 }}>
          <span>{trn("Envoyer « {1} » à {0} machine ? Chaque imprimante exécute la commande elle-même ; tout est enregistré dans le journal d'audit.", "Envoyer « {1} » à {0} machines ? Chaque imprimante exécute la commande elle-même ; tout est enregistré dans le journal d'audit.", confirm.ids.length, { 1: cmdLabel(confirm.cmd) })}</span>
          <span className="small muted">{confirm.ids.map(nameOf).join(", ")}</span>
          {confirm.cmd === "stop" && <strong style={{ color: "var(--err)" }}>{tr("Une impression arrêtée ne peut pas être reprise.")}</strong>}
        </div>}
        onConfirm={() => send(confirm.cmd, confirm.ids)} onClose={() => setConfirm(null)} />}
    </>
  );
}
