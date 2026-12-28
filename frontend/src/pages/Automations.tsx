import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { can, has, inCloud } from "../lib/features";
import { dateTime } from "../lib/format";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, Field, Loading, May, Menu, Modal, NumInput, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr, trn } from "../lib/i18n";
import { ReportsModal } from "./Reports";

const ACTION_LABEL: Record<string, string> = { notify: tr("Notification"), email: tr("E-mail"), backup: tr("Sauvegarde"), report: tr("Rapport"), stock_check: tr("Vérification du stock"), webhook: tr("Webhook HTTP") };
const OP_LABEL: Record<string, string> = { eq: "=", ne: "≠", gt: ">", gte: "≥", lt: "<", lte: "≤", contains: tr("contient") };
const DAYS = [tr("Lun"), tr("Mar"), tr("Mer"), tr("Jeu"), tr("Ven"), tr("Sam"), tr("Dim")];

const NEW_ACTION: Record<string, object> = { notify: { level: "info", title: "", body: "" }, email: { title: "", body: "", to: [] }, report: { report: "stock" } };

function RunStatus({ value }: { value: string }) {
  if (value === "pending") return <Badge tone="info">{tr("Envoi en cours")}</Badge>;
  return <Badge tone={value === "ok" ? "ok" : "err"}>{value === "ok" ? "OK" : tr("Erreur")}</Badge>;
}

function triggerText(t: any, events: Record<string, string>) {
  if (t.type === "event") return tr("Quand : {0}{1}", { 0: events[t.event] || t.event, 1: t.cooldown_minutes ? tr(" (au plus 1×/{0} min)", { 0: t.cooldown_minutes }) : "" });
  if (t.every_minutes) return tr("Toutes les {0} min", { 0: t.every_minutes });
  return tr("Chaque jour à {0}{1}", { 0: t.daily_at, 1: t.weekdays?.length ? ` (${t.weekdays.map((d: number) => DAYS[d]).join(", ")})` : "" });
}

export default function Automations() {
  const { data, loading, reload } = useLoad(() => get("/automations"));
  const [edit, setEdit] = useState<any>(null);
  const [runs, setRuns] = useState<any>(null);
  const [reports, setReports] = useState(false);
  const { run } = useAsync();
  if (loading && !data) return <Loading />;
  const ev = data?.event_types || {};
  const manage = can("automations.manage");
  const history = (a: any) => run(async () => setRuns({ a, items: await get(`/automations/${a.id}/runs`) }));
  const test = (a: any) => run(async () => {
    const r = await post(`/automations/${a.id}/run`);
    if (r.status === "error") toast("error", tr("Le scénario a échoué"), r.message);
    else toast("success", r.status === "pending" ? tr("Scénario exécuté, envoi en cours") : tr("Scénario exécuté"));
    reload();
  });
  return (
    <>
      <div className="page-head"><h1>{tr("Automatisations")}</h1><span className="spacer" />{has("reports") && <button className="btn" onClick={() => setReports(true)}><Icon name="report" />{tr("Rapports")}</button>}<May do="automations.manage"><button className="btn primary" onClick={() => setEdit({ name: "", enabled: true, trigger: { type: "event", event: "print.finished" }, conditions: [], actions: [{ type: "notify", level: "info", title: "", body: "" }] })}><Icon name="plus" />{tr("Nouveau scénario")}</button></May></div>
      <div className="callout small" style={{ marginBottom: 14 }}>{inCloud() ? tr("Les scénarios s'exécutent même quand cette page est fermée, à l'heure de l'atelier. Les modèles de texte acceptent des variables de l'événement, ex.")
        : tr("Les scénarios s'exécutent en arrière-plan tant que PRINT OS est ouvert. Les modèles de texte acceptent des variables de l'événement, ex.")} <code>{"{name}"}</code>, <code>{"{printer_name}"}</code>, <code>{"{quantity}"}</code>.</div>
      <Card pad={false}>
        {data?.items.length === 0 ? <Empty icon="zap" title={tr("Aucun scénario")} /> : data?.items.map((a: any) => (
          <div key={a.id} className="list-item clickable" onClick={() => (manage ? setEdit(a) : history(a))} title={manage ? tr("Modifier") : tr("Historique")}>
            <input type="checkbox" checked={!!a.enabled} disabled={!manage} aria-label={tr("Activer")} onClick={(e) => e.stopPropagation()} onChange={(e) => run(async () => { await patch(`/automations/${a.id}`, { enabled: e.target.checked }); reload(); })} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="row"><strong className="truncate">{a.name}</strong>{a.last_status && <RunStatus value={a.last_status} />}</div>
              <div className="faint small truncate">{triggerText(a.trigger, ev)}{a.conditions.length ? trn(" · {0} condition", " · {0} conditions", a.conditions.length) : ""} → {a.actions.map((x: any) => ACTION_LABEL[x.type]).join(", ")}</div>
              {a.last_run_at && <div className="faint small">{tr("Dernière exécution : {0}", { 0: dateTime(a.last_run_at) })}</div>}
            </div>
            <Menu items={[
              { label: tr("Modifier"), icon: "edit", hidden: !manage, onClick: () => setEdit(a) },
              { label: tr("Tester maintenant"), icon: "play", hidden: !manage, onClick: () => test(a) },
              { label: tr("Historique"), icon: "history", onClick: () => history(a) },
            ]} />
          </div>
        ))}
      </Card>
      {reports && <ReportsModal onClose={() => setReports(false)} />}
      {edit && <AutomationForm a={edit} meta={data} onClose={() => { setEdit(null); reload(); }} />}
      {runs && <Modal title={tr("Historique — {0}", { 0: runs.a.name })} onClose={() => setRuns(null)}>
        {runs.items.length === 0 ? <Empty title={tr("Jamais exécuté")} /> : runs.items.map((r: any) => <div key={r.id} className="list-item small"><RunStatus value={r.status} /><span className="faint nowrap">{dateTime(r.ts)}</span><span style={{ minWidth: 0, overflowWrap: "anywhere" }}>{r.message}</span></div>)}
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
  }, tr("Scénario enregistré"));
  const schedMode = t.every_minutes ? "every" : "daily";
  return (
    <Modal title={isNew ? tr("Nouveau scénario") : f.name} onClose={onClose} wide footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="stack" style={{ gap: 16 }}>
        <Field label={tr("Nom")}><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div>
          <h3 style={{ marginBottom: 8 }}>{tr("Déclencheur")}</h3>
          <div className="form-grid">
            <Field label={tr("Type")}><select value={t.type} onChange={(e) => setF({ ...f, trigger: e.target.value === "event" ? { type: "event", event: "print.finished" } : { type: "schedule", daily_at: "02:00" } })}><option value="event">{tr("Événement")}</option><option value="schedule">{tr("Planification")}</option></select></Field>
            {t.type === "event" ? <>
              <Field label={tr("Événement")}><select value={t.event} onChange={(e) => setT({ event: e.target.value })}>{Object.entries(meta.event_types).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></Field>
              <Field label={tr("Délai minimal entre deux exécutions (min)")} hint={tr("Évite les répétitions (par élément concerné)")}><NumInput value={t.cooldown_minutes} onChange={(v) => setT({ cooldown_minutes: v })} /></Field>
            </> : <>
              <Field label={tr("Fréquence")}><select value={schedMode} onChange={(e) => setF({ ...f, trigger: e.target.value === "every" ? { type: "schedule", every_minutes: 60 } : { type: "schedule", daily_at: "02:00" } })}><option value="daily">{tr("Quotidienne")}</option><option value="every">{tr("Intervalle")}</option></select></Field>
              {schedMode === "every" ? <Field label={tr("Toutes les (min)")}><NumInput value={t.every_minutes} onChange={(v) => setT({ every_minutes: v })} /></Field> : <>
                <Field label={tr("Heure")}><input type="time" value={t.daily_at} onChange={(e) => setT({ daily_at: e.target.value })} /></Field>
                <Field label={tr("Jours (vide = tous)")} full><div className="row wrap">{DAYS.map((dn, i) => <label key={dn} className="check small"><input type="checkbox" checked={(t.weekdays || []).includes(i)} onChange={(e) => setT({ weekdays: e.target.checked ? [...(t.weekdays || []), i].sort() : (t.weekdays || []).filter((x: number) => x !== i) })} />{dn}</label>)}</div></Field>
              </>}
            </>}
          </div>
        </div>
        {t.type === "event" && <div>
          <div className="row between"><h3>{tr("Conditions")}</h3><button className="btn sm" onClick={() => setF({ ...f, conditions: [...f.conditions, { field: "printer_id", op: "eq", value: "" }] })}><Icon name="plus" size={14} />{tr("Condition")}</button></div>
          {f.conditions.length === 0 && <div className="faint small">{tr("Aucune : le scénario s'applique à chaque événement.")}</div>}
          {f.conditions.map((c: any, i: number) => (
            <div key={i} className="row" style={{ marginTop: 6 }}>
              <input value={c.field} onChange={(e) => setCond(i, { field: e.target.value })} placeholder={tr("champ (ex. printer_id, kind)")} />
              <select value={c.op} onChange={(e) => setCond(i, { op: e.target.value })} style={{ maxWidth: 120 }}>{meta.operators.map((o: string) => <option key={o} value={o}>{OP_LABEL[o] || o}</option>)}</select>
              <input value={c.value} onChange={(e) => { const v = e.target.value; setCond(i, { value: v !== "" && !isNaN(Number(v)) ? Number(v) : v }); }} placeholder="valeur" />
              <button className="btn ghost icon sm" onClick={() => setF({ ...f, conditions: f.conditions.filter((_: any, j: number) => j !== i) })}><Icon name="x" size={14} /></button>
            </div>
          ))}
        </div>}
        <div>
          <div className="row between"><h3>{tr("Actions")}</h3><select style={{ maxWidth: 200 }} value="" onChange={(e) => { if (e.target.value) setF({ ...f, actions: [...f.actions, { type: e.target.value, ...NEW_ACTION[e.target.value] }] }); }}>
            <option value="">{tr("+ Ajouter une action")}</option>{meta.action_types.map((x: string) => <option key={x} value={x}>{ACTION_LABEL[x]}</option>)}</select></div>
          {f.actions.map((act: any, i: number) => (
            <div key={i} className="card" style={{ marginTop: 8 }}><div className="card-body stack">
              <div className="row between"><strong>{ACTION_LABEL[act.type]}</strong><button className="btn ghost icon sm" onClick={() => setF({ ...f, actions: f.actions.filter((_: any, j: number) => j !== i) })}><Icon name="x" size={14} /></button></div>
              {act.type === "notify" && <div className="form-grid">
                <Field label={tr("Titre")}><input value={act.title} onChange={(e) => setAct(i, { title: e.target.value })} /></Field>
                <Field label={tr("Niveau")}><select value={act.level} onChange={(e) => setAct(i, { level: e.target.value })}><option value="info">{tr("Info")}</option><option value="success">{tr("Succès")}</option><option value="warning">{tr("Avertissement")}</option><option value="error">{tr("Erreur")}</option></select></Field>
                <Field label={tr("Message")} full><input value={act.body} onChange={(e) => setAct(i, { body: e.target.value })} /></Field>
              </div>}
              {act.type === "email" && <EmailAction act={act} set={(p) => setAct(i, p)} />}
              {act.type === "report" && <div className="form-grid">
                <Field label={tr("Rapport")}><select value={act.report} onChange={(e) => setAct(i, { report: e.target.value })}><option value="stock">{tr("Stock")}</option><option value="activity">{tr("Activité")}</option></select></Field>
                {act.report === "activity" && <Field label={tr("Période (jours)")}><NumInput value={act.days || 7} onChange={(v) => setAct(i, { days: v || 7 })} /></Field>}
              </div>}
              {act.type === "webhook" && <Field label={tr("URL (POST JSON)")} hint={tr("Les données de l'événement sont envoyées à ce service externe.")}><input value={act.url || ""} onChange={(e) => setAct(i, { url: e.target.value })} placeholder="https://…" /></Field>}
              {act.type === "backup" && <div className="faint small">{tr("Crée une sauvegarde complète (rotation selon Paramètres › Sauvegardes).")}</div>}
              {act.type === "stock_check" && <div className="faint small">{tr("Notifie la liste des articles sous leur seuil.")}</div>}
            </div></div>
          ))}
        </div>
      </div>
      {d && <Confirm title={tr("Supprimer le scénario")} danger text={tr("Supprimer ce scénario ?")} onConfirm={async () => { await del(`/automations/${a.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}

/** Cloud only: written to people of the workspace, never to an address typed here. */
function EmailAction({ act, set }: { act: any; set: (p: any) => void }) {
  const { data } = useLoad(() => get("/cloud/members"), [], false);
  const to: string[] = act.to || [];
  return (
    <div className="form-grid">
      <Field label={tr("Objet")} full><input value={act.title || ""} maxLength={200} onChange={(e) => set({ title: e.target.value })} /></Field>
      <Field label={tr("Message")} full hint={tr("Les rapports créés par ce scénario sont joints.")}><textarea rows={3} maxLength={2000} value={act.body || ""} onChange={(e) => set({ body: e.target.value })} /></Field>
      <div className="field full"><span>{tr("Destinataires (aucun coché = tous les membres)")}</span>
        <div className="stack" style={{ gap: 6 }}>{data?.members.map((m: any) => (
          <label key={m.id} className="check small"><input type="checkbox" checked={to.includes(m.id)} onChange={(e) => set({ to: e.target.checked ? [...to, m.id] : to.filter((x) => x !== m.id) })} />
            <span>{m.name}</span>{m.emails === false && <span className="faint">{tr("ne reçoit rien : adresse à confirmer ou e-mails refusés")}</span>}</label>))}</div></div>
    </div>
  );
}
