import { get } from "../lib/api";
import { can, has, inCloud } from "../lib/features";
import { ago, duration, n1, PRINT_STATUS, PRINTER_STATE, stateLabel, unitOf } from "../lib/format";
import { go, useIntent } from "../lib/router";
import { useLoad, useStore } from "../lib/store";
import { useState } from "react";
import { SendPrintModal } from "./Send";
import { QueuePreview } from "./QueueActions";
import { PlanPreview } from "./PlanPreview";
import { RunCard, StartModal } from "./TimerControls";
import { Badge, BarChart, Card, Empty, ErrorBox, Loading, Progress, Stat } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr, trn, locale } from "../lib/i18n";

export default function Dashboard() {
  const { data, error, loading } = useLoad(() => get("/dashboard"));
  const [sending, setSending] = useState(false);
  useIntent("print.send", () => setSending(true));
  const [pp, setPp] = useState<any>(null);
  const live = useStore((s) => s.printers);
  const jobs = useStore((s) => s.jobs);
  if (loading && !data) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const st = data.stats;
  const runningJobs = Object.values(jobs).filter((j: any) => j.status === "running" || j.status === "queued");
  const total = Object.values(st.by_status as Record<string, number>).reduce((a, b) => a + b, 0);
  const days = buildDays(st.daily, 30);
  const alertCount = data.alerts.length + data.low_stock.length + data.maintenance.length;

  if (data.printers.length === 0 && st.totals.materials === 0 && st.totals.models === 0) {
    return (
      <div className="stack" style={{ maxWidth: 760, margin: "40px auto" }}>
        <h1>{tr("Bienvenue dans PRINT OS")}</h1>
        <p className="muted">{tr("L'atelier est vide : aucune donnée de démonstration n'est créée. Commencez par :")}</p>
        <div className={`grid ${has("library") ? "cols-3" : "cols-2"}`}>
          {inCloud() && can("devices.manage")
            ? <Card><div className="stack"><Icon name="link" size={22} /><strong>{tr("Associer un Bridge")}</strong><span className="muted small">{tr("Un ordinateur de l'atelier où PRINT OS est ouvert : il suit vos imprimantes et transmet leur état ici.")}</span><button className="btn primary" onClick={() => go("bridges")}>{tr("Associer")}</button></div></Card>
            : <Card><div className="stack"><Icon name="printer" size={22} /><strong>{tr("Ajouter une imprimante")}</strong><span className="muted small">{tr("Depuis le catalogue (ex. Elegoo Saturn 4 Ultra 12K) ou manuellement.")}</span>{can("printers.manage") && <button className="btn primary" onClick={() => go("printers?new=1")}>{tr("Ajouter")}</button>}</div></Card>}
          <Card><div className="stack"><Icon name="flask" size={22} /><strong>{tr("Saisir vos matériaux")}</strong><span className="muted small">{tr("Résines et filaments, prix, stocks et seuils d'alerte.")}</span><button className="btn" onClick={() => go("inventory/materials")}>{tr("Inventaire")}</button></div></Card>
          {has("library") && (has("analysis")
            ? <Card><div className="stack"><Icon name="cube" size={22} /><strong>{tr("Analyser un modèle")}</strong><span className="muted small">{tr("STL, OBJ ou 3MF : dimensions, volume, défauts.")}</span><button className="btn" onClick={() => go("studio")}>{tr("3D Studio")}</button></div></Card>
            : <Card><div className="stack"><Icon name="library" size={22} /><strong>{tr("Ranger vos modèles")}</strong><span className="muted small">{tr("STL, OBJ ou 3MF : retrouvez-les et regardez-les en 3D depuis n'importe quel navigateur.")}</span><button className="btn" onClick={() => go("library")}>{tr("Bibliothèque")}</button></div></Card>)}
        </div>
        {has("assistant") && can("workspace.manage") && <div className="callout">{tr("Configurez un fournisseur d'IA dans")} <a href="#/settings/ai">{tr("Paramètres › IA")}</a> {tr("pour activer l'assistant.")}</div>}
      </div>
    );
  }

  const postprocess = (
    <Card title={tr("Post-traitement")} actions={<a href="#/postprocess" className="small">{tr("Tout voir")}</a>} pad={data.timers.length > 0}>
      {data.timers.length > 0 ? <div className="stack">{groupRuns(data.timers).map((g) => <RunCard key={g[0].group_id} steps={g} onChange={() => undefined} compact />)}</div>
        : data.postprocess_todo.length === 0 ? <Empty icon="timer" title={tr("Aucun minuteur en cours")} text={tr("Lavage et polymérisation des impressions résine.")} /> : null}
      {data.postprocess_todo.length > 0 && <>
        <div className="faint small" style={{ padding: data.timers.length ? "12px 0 4px" : "12px 16px 4px" }}>{tr("À post-traiter")}</div>
        {data.postprocess_todo.slice(0, 4).map((p: any) => (
          <div key={p.id} className="list-item"><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{p.printer_name} · {ago(p.ended_at)}</div></div>
            {can("workshop.write") && <button className="btn sm" onClick={() => setPp(p)}>{tr("Démarrer")}</button>}</div>
        ))}
      </>}
    </Card>
  );

  return (
    <>
      <div className="page-head"><h1>{tr("Tableau de bord")}</h1><span className="spacer" /><span className="faint small">{tr("30 derniers jours")}</span>
        {has("files") && <button className="btn primary" onClick={() => setSending(true)}><Icon name="upload" />{tr("Envoyer une impression")}</button>}</div>
      {sending && has("files") && <SendPrintModal onClose={() => setSending(false)} />}
      <div className="grid cols-4" style={{ marginBottom: 16 }}>
        <Stat label={tr("Impressions")} value={total} sub={tr("{0} en cours", { 0: st.by_status.printing || 0 })} />
        <Stat label={tr("Taux de réussite")} value={st.success_rate == null ? "—" : `${Math.round(st.success_rate * 100)} %`} sub={tr("{0} réussies · {1} échecs", { 0: st.by_status.success || 0, 1: (st.by_status.failed || 0) + (st.by_status.cancelled || 0) })} />
        <Stat label={tr("Heures d'impression")} value={n1(st.print_hours)} sub={tr("impressions terminées")} />
        <Stat label={tr("Consommation")} value={st.material_used.length ? st.material_used.map((m: any) => `${n1(m.qty)} ${unitOf(m.kind === "resin" ? "resin" : "filament")}`).join(" · ") : "—"} sub={tr("matériau déclaré")} />
      </div>
      <div className="grid cols-3" style={{ alignItems: "start" }}>
        <Card title={tr("Imprimantes")} actions={<a href="#/printers" className="small">{tr("Tout voir")}</a>} pad={false} className="span-2">
          {data.printers.length === 0 ? <Empty icon="printer" title={tr("Aucune imprimante")} action={can("printers.manage") && <button className="btn" onClick={() => go(inCloud() ? "bridges" : "printers?new=1")}>{tr("Ajouter")}</button>} /> :
            data.printers.map((p: any) => {
              const s = live[p.id] || p.live;
              const meta = PRINTER_STATE[s.state] || PRINTER_STATE.unknown;
              return (
                <div key={p.id} className="list-item" style={{ cursor: "pointer" }} onClick={() => go(`printers/${p.id}`)}>
                  <Icon name="printer" />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="row"><strong className="truncate">{p.name}</strong><span className="faint small">{p.kind === "resin" ? tr("Résine") : "FDM"}</span></div>
                    {s.state === "printing" || s.state === "paused" ? (
                      <div className="stack" style={{ gap: 4, marginTop: 4 }}>
                        <div className="small muted truncate">{s.filename} {s.layer_total ? tr("· couche {0}/{1}", { 0: s.layer_current, 1: s.layer_total }) : ""} {s.remaining_s ? tr("· reste {0}{1}", { 0: duration(s.remaining_s), 1: s.remaining_is_estimate ? " (estim.)" : "" }) : ""}</div>
                        <Progress value={s.progress} />
                      </div>
                    ) : s.error ? <div className="small" style={{ color: "var(--err)" }}>{s.error}</div> : null}
                  </div>
                  <Badge tone={meta.tone} dot>{stateLabel(s)}</Badge>
                </div>
              );
            })}
        </Card>
        <Card title={tr("Alertes")} actions={<a href="#/notifications" className="small">{tr("Tout voir")}</a>} pad={false}>
          {alertCount === 0 ? <Empty icon="check" title={tr("Aucune alerte")} /> : <>
            {data.maintenance.slice(0, ALERTS).map((t: any) => (
              <a key={`m-${t.id}`} href={`#/printers/${t.printer_id}`} className="list-item" style={{ color: "inherit", textDecoration: "none" }}><span className={`dot ${t.state === "due" ? "err" : "warn"}`} /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{tr("Entretien {0} : {1}", { 0: t.state === "due" ? tr("à faire") : tr("bientôt"), 1: t.name })}</div><div className="faint small">{data.printers.find((p: any) => p.id === t.printer_id)?.name} · {n1(t.used)} / {n1(t.interval)} {t.unit}</div></div></a>
            ))}
            {data.low_stock.slice(0, Math.max(0, ALERTS - data.maintenance.length)).map((i: any) => (
              <div key={`${i.entity}-${i.id}`} className="list-item"><span className="dot warn" /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{i.brand ? `${i.brand} ` : ""}{i.name}</div><div className="faint small">{tr("Stock {0} {1} ≤ seuil {2}", { 0: n1(i.quantity), 1: i.entity === "material" ? unitOf(i.kind) : i.unit, 2: n1(i.low_stock_threshold) })}</div></div></div>
            ))}
            {data.alerts.slice(0, Math.max(0, ALERTS - data.maintenance.length - data.low_stock.length)).map((n: any) => (
              <div key={n.id} className="list-item"><span className={`dot ${n.level === "error" ? "err" : "warn"}`} /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{n.title}</div><div className="faint small truncate">{n.body} · {ago(n.ts)}</div></div></div>
            ))}
            {alertCount > ALERTS && <a href="#/notifications" className="list-item small" style={{ justifyContent: "center" }}>{trn("+ {0} autre alerte", "+ {0} autres alertes", alertCount - ALERTS)}</a>}
          </>}
        </Card>
      </div>
      {has("queue") && <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card title={tr("File d'attente{0}", { 0: data.queue_total ? ` (${data.queue_total})` : "" })} actions={<a href="#/queue" className="small">{tr("Tout voir")}</a>} pad={false}>
          <QueuePreview limit={5} />
        </Card>
        <Card title={tr("Prochaines interventions")} actions={<a href="#/plan" className="small">{tr("Tout voir")}</a>} pad={false}>
          <PlanPreview />
        </Card>
        {postprocess}
      </div>}
      {pp && <StartModal print={pp} onClose={() => setPp(null)} />}
      <div className={`grid ${runningJobs.length > 0 === has("queue") ? "cols-3" : "cols-2"}`} style={{ marginTop: 16 }}>
        {!has("queue") && postprocess}
        <Card title={tr("Activité (30 j)")}><BarChart data={days} /><div className="row small faint" style={{ gap: 14 }}><span className="legend"><i style={{ background: "var(--ok)" }} />{tr("Réussies")}</span><span className="legend"><i style={{ background: "var(--err)" }} />{tr("Échecs / annulées")}</span></div></Card>
        <Card title={tr("Impressions récentes")} actions={<a href="#/prints" className="small">{tr("Tout voir")}</a>} pad={false}>
          {data.recent_prints.length === 0 ? <Empty icon="history" title={tr("Aucune impression enregistrée")} /> :
            data.recent_prints.map((p: any) => (
              <div key={p.id} className="list-item" style={{ cursor: "pointer" }} onClick={() => go(`prints/${p.id}`)}>
                <div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{ago(p.started_at || p.created_at)}{p.duration_s ? ` · ${duration(p.duration_s)}` : ""}</div></div>
                <Badge tone={PRINT_STATUS[p.status]?.tone}>{PRINT_STATUS[p.status]?.label}</Badge>
              </div>
            ))}
        </Card>
        {runningJobs.length > 0 && <Card title={tr("Tâches en arrière-plan")} pad={false}>
          {runningJobs.map((j: any) => (
            <div key={j.id} className="list-item"><span className="spinner" /><div style={{ flex: 1 }}><div>{j.label}</div><div className="faint small">{j.message}</div><Progress value={j.progress} /></div></div>
          ))}
        </Card>}
      </div>
    </>
  );
}

/** Alerts shown on the dashboard; the rest are one click away. */
const ALERTS = 6;

function groupRuns(timers: any[]) {
  const m = new Map<string, any[]>();
  for (const t of timers) m.set(t.group_id, [...(m.get(t.group_id) || []), t]);
  return [...m.values()].map((g) => g.sort((a, b) => a.seq - b.seq));
}

function buildDays(daily: { day: string; ok: number; ko: number }[], n: number) {
  const map = new Map(daily.map((d) => [d.day, d]));
  const out = [];
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const v = map.get(key);
    out.push({ label: d.toLocaleDateString(locale), ok: v?.ok || 0, ko: v?.ko || 0 });
  }
  return out;
}
