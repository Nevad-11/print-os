import { get } from "../lib/api";
import { ago, duration, n1, PRINT_STATUS, PRINTER_STATE, unitOf } from "../lib/format";
import { go } from "../lib/router";
import { useLoad, useStore } from "../lib/store";
import { useState } from "react";
import { SendPrintModal } from "./Send";
import { QueuePreview } from "./Queue";
import { PlanPreview } from "./Plan";
import { RunCard, StartModal } from "./PostProcess";
import { Badge, BarChart, Card, Empty, ErrorBox, Loading, Progress, Stat } from "../ui/kit";
import { Icon } from "../ui/Icon";

export default function Dashboard() {
  const { data, error, loading } = useLoad(() => get("/dashboard"));
  const [sending, setSending] = useState(false);
  const [pp, setPp] = useState<any>(null);
  const live = useStore((s) => s.printers);
  const jobs = useStore((s) => s.jobs);
  if (loading && !data) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const st = data.stats;
  const runningJobs = Object.values(jobs).filter((j: any) => j.status === "running" || j.status === "queued");
  const total = Object.values(st.by_status as Record<string, number>).reduce((a, b) => a + b, 0);
  const days = buildDays(st.daily, 30);

  if (data.printers.length === 0 && st.totals.materials === 0 && st.totals.models === 0) {
    return (
      <div className="stack" style={{ maxWidth: 760, margin: "40px auto" }}>
        <h1>Bienvenue dans PRINT OS</h1>
        <p className="muted">L'atelier est vide : aucune donnée de démonstration n'est créée. Commencez par :</p>
        <div className="grid cols-3">
          <Card><div className="stack"><Icon name="printer" size={22} /><strong>Ajouter une imprimante</strong><span className="muted small">Depuis le catalogue (ex. Elegoo Saturn 4 Ultra 12K) ou manuellement.</span><button className="btn primary" onClick={() => go("printers?new=1")}>Ajouter</button></div></Card>
          <Card><div className="stack"><Icon name="flask" size={22} /><strong>Saisir vos matériaux</strong><span className="muted small">Résines et filaments, prix, stocks et seuils d'alerte.</span><button className="btn" onClick={() => go("inventory/materials")}>Inventaire</button></div></Card>
          <Card><div className="stack"><Icon name="cube" size={22} /><strong>Analyser un modèle</strong><span className="muted small">STL, OBJ ou 3MF : dimensions, volume, défauts.</span><button className="btn" onClick={() => go("studio")}>3D Studio</button></div></Card>
        </div>
        <div className="callout">Configurez un fournisseur d'IA dans <a href="#/settings/ai">Paramètres › IA</a> pour activer l'assistant.</div>
      </div>
    );
  }

  return (
    <>
      <div className="page-head"><h1>Tableau de bord</h1><span className="spacer" /><span className="faint small">30 derniers jours</span>
        <button className="btn primary" onClick={() => setSending(true)}><Icon name="upload" />Envoyer une impression</button></div>
      {sending && <SendPrintModal onClose={() => setSending(false)} />}
      <div className="grid cols-4" style={{ marginBottom: 16 }}>
        <Stat label="Impressions" value={total} sub={`${st.by_status.printing || 0} en cours`} />
        <Stat label="Taux de réussite" value={st.success_rate == null ? "—" : `${Math.round(st.success_rate * 100)} %`} sub={`${st.by_status.success || 0} réussies · ${(st.by_status.failed || 0) + (st.by_status.cancelled || 0)} échecs`} />
        <Stat label="Heures d'impression" value={n1(st.print_hours)} sub="impressions terminées" />
        <Stat label="Consommation" value={st.material_used.length ? st.material_used.map((m: any) => `${n1(m.qty)} ${unitOf(m.kind === "resin" ? "resin" : "filament")}`).join(" · ") : "—"} sub="matériau déclaré" />
      </div>
      <div className="grid cols-3">
        <Card title="Imprimantes" actions={<a href="#/printers" className="small">Tout voir</a>} pad={false} className="span-2">
          {data.printers.length === 0 ? <Empty icon="printer" title="Aucune imprimante" action={<button className="btn" onClick={() => go("printers?new=1")}>Ajouter</button>} /> :
            data.printers.map((p: any) => {
              const s = live[p.id] || p.live;
              const meta = PRINTER_STATE[s.state] || PRINTER_STATE.unknown;
              return (
                <div key={p.id} className="list-item" style={{ cursor: "pointer" }} onClick={() => go(`printers/${p.id}`)}>
                  <Icon name="printer" />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="row"><strong className="truncate">{p.name}</strong><span className="faint small">{p.kind === "resin" ? "Résine" : "FDM"}</span></div>
                    {s.state === "printing" || s.state === "paused" ? (
                      <div className="stack" style={{ gap: 4, marginTop: 4 }}>
                        <div className="small muted truncate">{s.filename} {s.layer_total ? `· couche ${s.layer_current}/${s.layer_total}` : ""} {s.remaining_s ? `· reste ${duration(s.remaining_s)}${s.remaining_is_estimate ? " (estim.)" : ""}` : ""}</div>
                        <Progress value={s.progress} />
                      </div>
                    ) : s.error ? <div className="small" style={{ color: "var(--err)" }}>{s.error}</div> : null}
                  </div>
                  <Badge tone={meta.tone} dot>{s.state_label && s.state !== "unmonitored" ? s.state_label : meta.label}</Badge>
                </div>
              );
            })}
        </Card>
        <Card title="Alertes" actions={<a href="#/notifications" className="small">Centre</a>} pad={false}>
          {data.alerts.length === 0 && data.low_stock.length === 0 && data.maintenance.length === 0 ? <Empty icon="check" title="Aucune alerte" /> : <>
            {data.maintenance.map((t: any) => (
              <a key={`m-${t.id}`} href={`#/printers/${t.printer_id}`} className="list-item" style={{ color: "inherit", textDecoration: "none" }}><span className={`dot ${t.state === "due" ? "err" : "warn"}`} /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">Entretien {t.state === "due" ? "à faire" : "bientôt"} : {t.name}</div><div className="faint small">{data.printers.find((p: any) => p.id === t.printer_id)?.name} · {n1(t.used)} / {n1(t.interval)} {t.unit}</div></div></a>
            ))}
            {data.low_stock.map((i: any) => (
              <div key={`${i.entity}-${i.id}`} className="list-item"><span className="dot warn" /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{i.brand ? `${i.brand} ` : ""}{i.name}</div><div className="faint small">Stock {n1(i.quantity)} {i.entity === "material" ? unitOf(i.kind) : i.unit} ≤ seuil {n1(i.low_stock_threshold)}</div></div></div>
            ))}
            {data.alerts.map((n: any) => (
              <div key={n.id} className="list-item"><span className={`dot ${n.level === "error" ? "err" : "warn"}`} /><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{n.title}</div><div className="faint small truncate">{n.body} · {ago(n.ts)}</div></div></div>
            ))}
          </>}
        </Card>
      </div>
      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card title={`File d'attente${data.queue_total ? ` (${data.queue_total})` : ""}`} actions={<a href="#/queue" className="small">Gérer</a>} pad={false}>
          <QueuePreview limit={5} />
        </Card>
        <Card title="Prochaines interventions" actions={<a href="#/plan" className="small">Plan</a>} pad={false}>
          <PlanPreview />
        </Card>
        <Card title="Post-traitement" actions={<a href="#/postprocess" className="small">Ouvrir</a>} pad={data.timers.length > 0}>
          {data.timers.length > 0 ? <div className="stack">{groupRuns(data.timers).map((g) => <RunCard key={g[0].group_id} steps={g} onChange={() => undefined} compact />)}</div>
            : data.postprocess_todo.length === 0 ? <Empty icon="timer" title="Aucun minuteur en cours" text="Lavage et polymérisation des impressions résine." /> : null}
          {data.postprocess_todo.length > 0 && <>
            <div className="faint small" style={{ padding: data.timers.length ? "12px 0 4px" : "12px 16px 4px" }}>À post-traiter</div>
            {data.postprocess_todo.slice(0, 4).map((p: any) => (
              <div key={p.id} className="list-item"><div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{p.printer_name} · {ago(p.ended_at)}</div></div>
                <button className="btn sm" onClick={() => setPp(p)}>Démarrer</button></div>
            ))}
          </>}
        </Card>
      </div>
      {pp && <StartModal print={pp} onClose={() => setPp(null)} />}
      <div className="grid cols-3" style={{ marginTop: 16 }}>
        <Card title="Activité (30 j)"><BarChart data={days} /><div className="row small faint" style={{ gap: 14 }}><span className="legend"><i style={{ background: "var(--ok)" }} />Réussies</span><span className="legend"><i style={{ background: "var(--err)" }} />Échecs / annulées</span></div></Card>
        <Card title="Impressions récentes" actions={<a href="#/prints" className="small">Historique</a>} pad={false}>
          {data.recent_prints.length === 0 ? <Empty icon="history" title="Aucune impression enregistrée" /> :
            data.recent_prints.map((p: any) => (
              <div key={p.id} className="list-item" style={{ cursor: "pointer" }} onClick={() => go(`prints/${p.id}`)}>
                <div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{ago(p.started_at || p.created_at)}{p.duration_s ? ` · ${duration(p.duration_s)}` : ""}</div></div>
                <Badge tone={PRINT_STATUS[p.status]?.tone}>{PRINT_STATUS[p.status]?.label}</Badge>
              </div>
            ))}
        </Card>
        <Card title="Tâches en arrière-plan" pad={false}>
          {runningJobs.length === 0 ? <Empty icon="activity" title="Aucune tâche en cours" text="Analyses 3D, simulations et sauvegardes apparaissent ici." /> :
            runningJobs.map((j: any) => (
              <div key={j.id} className="list-item"><span className="spinner" /><div style={{ flex: 1 }}><div>{j.label}</div><div className="faint small">{j.message}</div><Progress value={j.progress} /></div></div>
            ))}
        </Card>
      </div>
    </>
  );
}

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
    out.push({ label: d.toLocaleDateString("fr-FR"), ok: v?.ok || 0, ko: v?.ko || 0 });
  }
  return out;
}
