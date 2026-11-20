import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { dateTime } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, Field, Loading, Modal, NumInput, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const ACTION_LABEL: Record<string, string> = { notify: "Notification", backup: "Sauvegarde", report: "Rapport", stock_check: "Vérification du stock", webhook: "Webhook HTTP" };
const OP_LABEL: Record<string, string> = { eq: "=", ne: "≠", gt: ">", gte: "≥", lt: "<", lte: "≤", contains: "contient" };
const DAYS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

function triggerText(t: any, events: Record<string, string>) {
  if (t.type === "event") return `Quand : ${events[t.event] || t.event}${t.cooldown_minutes ? ` (au plus 1×/${t.cooldown_minutes} min)` : ""}`;
  if (t.every_minutes) return `Toutes les ${t.every_minutes} min`;
  return `Chaque jour à ${t.daily_at}${t.weekdays?.length ? ` (${t.weekdays.map((d: number) => DAYS[d]).join(", ")})` : ""}`;
}

export default function Automations() {
  const { data, loading, reload } = useLoad(() => get("/automations"));
  const [edit, setEdit] = useState<any>(null);
  const [runs, setRuns] = useState<any>(null);
  const { run } = useAsync();
  if (loading && !data) return <Loading />;
  const ev = data?.event_types || {};
  return (
    <>
      <div className="page-head"><h1>Automatisations</h1><span className="spacer" /><button className="btn primary" onClick={() => setEdit({ name: "", enabled: true, trigger: { type: "event", event: "print.finished" }, conditions: [], actions: [{ type: "notify", level: "info", title: "", body: "" }] })}><Icon name="plus" />Nouveau scénario</button></div>
      <div className="callout small" style={{ marginBottom: 14 }}>Les scénarios s'exécutent en arrière-plan tant que PRINT OS est ouvert. Les modèles de texte acceptent des variables de l'événement, ex. <code>{"{name}"}</code>, <code>{"{printer_name}"}</code>, <code>{"{quantity}"}</code>.</div>
      <Card pad={false}>
        {data?.items.length === 0 ? <Empty icon="zap" title="Aucun scénario" /> : data?.items.map((a: any) => (
          <div key={a.id} className="list-item">
            <input type="checkbox" checked={!!a.enabled} aria-label="Activer" onChange={(e) => run(async () => { await patch(`/automations/${a.id}`, { enabled: e.target.checked }); reload(); })} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="row"><strong className="truncate">{a.name}</strong>{a.last_status && <Badge tone={a.last_status === "ok" ? "ok" : "err"}>{a.last_status === "ok" ? "OK" : "Erreur"}</Badge>}</div>
              <div className="faint small truncate">{triggerText(a.trigger, ev)}{a.conditions.length ? ` · ${a.conditions.length} condition(s)` : ""} → {a.actions.map((x: any) => ACTION_LABEL[x.type]).join(", ")}</div>
              {a.last_run_at && <div className="faint small">Dernière exécution : {dateTime(a.last_run_at)}</div>}
            </div>
            <button className="btn sm" onClick={() => run(async () => { await post(`/automations/${a.id}/run`); reload(); }, "Scénario exécuté")}><Icon name="play" size={14} />Tester</button>
            <button className="btn sm" onClick={async () => setRuns({ a, items: await get(`/automations/${a.id}/runs`) })}>Historique</button>
            <button className="btn ghost sm" onClick={() => setEdit(a)}><Icon name="edit" size={15} /></button>
          </div>
        ))}
      </Card>
      {edit && <AutomationForm a={edit} meta={data} onClose={() => { setEdit(null); reload(); }} />}
      {runs && <Modal title={`Historique — ${runs.a.name}`} onClose={() => setRuns(null)}>
        {runs.items.length === 0 ? <Empty title="Jamais exécuté" /> : runs.items.map((r: any) => <div key={r.id} className="list-item small"><Badge tone={r.status === "ok" ? "ok" : "err"}>{r.status}</Badge><span className="faint nowrap">{dateTime(r.ts)}</span><span className="truncate">{r.message}</span></div>)}
      </Modal>}
    </>
  );
}

function AutomationForm({ a, meta, onClose }: { a: any; meta: any; onClose: () => void }) {
  const isNew = !a.id;
  const [f, setF] = useState<any>(JSON.parse(JSON.stringify(a)));
  const [d, setD] = useState(false);
  const { busy, run } = useAsync();
  const t = f.trigger;
  const setT = (patch_: any) => setF((o: any) => ({ ...o, trigger: { ...o.trigger, ...patch_ } }));
  const setAct = (i: number, p: any) => setF((o: any) => ({ ...o, actions: o.actions.map((x: any, j: number) => (j === i ? { ...x, ...p } : x)) }));
  const setCond = (i: number, p: any) => setF((o: any) => ({ ...o, conditions: o.conditions.map((x: any, j: number) => (j === i ? { ...x, ...p } : x)) }));
  const save = () => run(async () => {
    const body = { name: f.name, enabled: !!f.enabled, trigger: f.trigger, conditions: f.conditions, actions: f.actions };
    if (isNew) await post("/automations", body); else await patch(`/automations/${a.id}`, body);
    onClose();
  }, "Scénario enregistré");
  const schedMode = t.every_minutes ? "every" : "daily";
  return (
    <Modal title={isNew ? "Nouveau scénario" : f.name} onClose={onClose} wide footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>Annuler</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Enregistrer</button></>}>
      <div className="stack" style={{ gap: 16 }}>
        <Field label="Nom"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div>
          <h3 style={{ marginBottom: 8 }}>Déclencheur</h3>
          <div className="form-grid">
            <Field label="Type"><select value={t.type} onChange={(e) => setF({ ...f, trigger: e.target.value === "event" ? { type: "event", event: "print.finished" } : { type: "schedule", daily_at: "02:00" } })}><option value="event">Événement</option><option value="schedule">Planification</option></select></Field>
            {t.type === "event" ? <>
              <Field label="Événement"><select value={t.event} onChange={(e) => setT({ event: e.target.value })}>{Object.entries(meta.event_types).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></Field>
              <Field label="Délai minimal entre deux exécutions (min)" hint="Évite les répétitions (par élément concerné)"><NumInput value={t.cooldown_minutes} onChange={(v) => setT({ cooldown_minutes: v })} /></Field>
            </> : <>
              <Field label="Fréquence"><select value={schedMode} onChange={(e) => setF({ ...f, trigger: e.target.value === "every" ? { type: "schedule", every_minutes: 60 } : { type: "schedule", daily_at: "02:00" } })}><option value="daily">Quotidienne</option><option value="every">Intervalle</option></select></Field>
              {schedMode === "every" ? <Field label="Toutes les (min)"><NumInput value={t.every_minutes} onChange={(v) => setT({ every_minutes: v })} /></Field> : <>
                <Field label="Heure"><input type="time" value={t.daily_at} onChange={(e) => setT({ daily_at: e.target.value })} /></Field>
                <Field label="Jours (vide = tous)" full><div className="row wrap">{DAYS.map((dn, i) => <label key={dn} className="check small"><input type="checkbox" checked={(t.weekdays || []).includes(i)} onChange={(e) => setT({ weekdays: e.target.checked ? [...(t.weekdays || []), i].sort() : (t.weekdays || []).filter((x: number) => x !== i) })} />{dn}</label>)}</div></Field>
              </>}
            </>}
          </div>
        </div>
        {t.type === "event" && <div>
          <div className="row between"><h3>Conditions</h3><button className="btn sm" onClick={() => setF({ ...f, conditions: [...f.conditions, { field: "printer_id", op: "eq", value: "" }] })}><Icon name="plus" size={14} />Condition</button></div>
          {f.conditions.length === 0 && <div className="faint small">Aucune : le scénario s'applique à chaque événement.</div>}
          {f.conditions.map((c: any, i: number) => (
            <div key={i} className="row" style={{ marginTop: 6 }}>
              <input value={c.field} onChange={(e) => setCond(i, { field: e.target.value })} placeholder="champ (ex. printer_id, kind)" />
              <select value={c.op} onChange={(e) => setCond(i, { op: e.target.value })} style={{ maxWidth: 120 }}>{meta.operators.map((o: string) => <option key={o} value={o}>{OP_LABEL[o] || o}</option>)}</select>
              <input value={c.value} onChange={(e) => { const v = e.target.value; setCond(i, { value: v !== "" && !isNaN(Number(v)) ? Number(v) : v }); }} placeholder="valeur" />
              <button className="btn ghost icon sm" onClick={() => setF({ ...f, conditions: f.conditions.filter((_: any, j: number) => j !== i) })}><Icon name="x" size={14} /></button>
            </div>
          ))}
        </div>}
        <div>
          <div className="row between"><h3>Actions</h3><select style={{ maxWidth: 200 }} value="" onChange={(e) => { if (e.target.value) setF({ ...f, actions: [...f.actions, { type: e.target.value, ...(e.target.value === "notify" ? { level: "info", title: "", body: "" } : e.target.value === "report" ? { report: "stock" } : {}) }] }); }}>
            <option value="">+ Ajouter une action</option>{meta.action_types.map((x: string) => <option key={x} value={x}>{ACTION_LABEL[x]}</option>)}</select></div>
          {f.actions.map((act: any, i: number) => (
            <div key={i} className="card" style={{ marginTop: 8 }}><div className="card-body stack">
              <div className="row between"><strong>{ACTION_LABEL[act.type]}</strong><button className="btn ghost icon sm" onClick={() => setF({ ...f, actions: f.actions.filter((_: any, j: number) => j !== i) })}><Icon name="x" size={14} /></button></div>
              {act.type === "notify" && <div className="form-grid">
                <Field label="Titre"><input value={act.title} onChange={(e) => setAct(i, { title: e.target.value })} /></Field>
                <Field label="Niveau"><select value={act.level} onChange={(e) => setAct(i, { level: e.target.value })}><option value="info">Info</option><option value="success">Succès</option><option value="warning">Avertissement</option><option value="error">Erreur</option></select></Field>
                <Field label="Message" full><input value={act.body} onChange={(e) => setAct(i, { body: e.target.value })} /></Field>
              </div>}
              {act.type === "report" && <div className="form-grid">
                <Field label="Rapport"><select value={act.report} onChange={(e) => setAct(i, { report: e.target.value })}><option value="stock">Stock</option><option value="activity">Activité</option></select></Field>
                {act.report === "activity" && <Field label="Période (jours)"><NumInput value={act.days || 7} onChange={(v) => setAct(i, { days: v || 7 })} /></Field>}
              </div>}
              {act.type === "webhook" && <Field label="URL (POST JSON)" hint="Les données de l'événement sont envoyées à ce service externe."><input value={act.url || ""} onChange={(e) => setAct(i, { url: e.target.value })} placeholder="https://…" /></Field>}
              {act.type === "backup" && <div className="faint small">Crée une sauvegarde complète (rotation selon Paramètres › Sauvegardes).</div>}
              {act.type === "stock_check" && <div className="faint small">Notifie la liste des articles sous leur seuil.</div>}
            </div></div>
          ))}
        </div>
      </div>
      {d && <Confirm title="Supprimer le scénario" danger text="Supprimer ce scénario ?" onConfirm={async () => { await del(`/automations/${a.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}
