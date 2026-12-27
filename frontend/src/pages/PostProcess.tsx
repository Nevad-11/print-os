import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { ago } from "../lib/format";
import { useLoad } from "../lib/store";
import { Card, DurationInput, Empty, ErrorBox, Field, Loading, Modal, useAsync, May } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr } from "../lib/i18n";
import { useIntent } from "../lib/router";
import { STEP, STEP_ICON, minsec, groups, RunCard, StartModal } from "./TimerControls";

export default function PostProcess() {
  const { data: active, error, loading, reload } = useLoad(() => get("/postprocess/timers?active=true"));
  const { data: history } = useLoad(() => get("/postprocess/timers?active=false&limit=60"));
  const { data: todo } = useLoad(() => get("/postprocess/todo"));
  const [starting, setStarting] = useState<any>(null);
  useIntent("timer.new", () => setStarting({}));
  const { run } = useAsync();
  if (loading && !active) return <Loading />;
  // runs with at least one open step, including their finished steps
  const openGroups = new Set((active || []).map((t: any) => t.group_id));
  const runs = groups((history || []).filter((t: any) => openGroups.has(t.group_id)).concat((active || []).filter((t: any) => !(history || []).some((h: any) => h.id === t.id))));
  const past = groups((history || []).filter((t: any) => !openGroups.has(t.group_id))).slice(0, 15);
  return (
    <>
      <div className="page-head"><h1>{tr("Post-traitement")}</h1><span className="spacer" /><May><button className="btn primary" onClick={() => setStarting({})}><Icon name="timer" />{tr("Démarrer un minuteur")}</button></May></div>
      <ErrorBox error={error} />
      <div className="grid cols-3">
        <div className="span-2 stack" style={{ gap: 16 }}>
          {runs.length === 0 ? <Card><Empty icon="timer" title={tr("Aucun minuteur en cours")} text={tr("Lavage, séchage et polymérisation : lancez un minuteur depuis une impression terminée ou directement ici.")} /></Card> :
            runs.map((g) => <RunCard key={g[0].group_id} steps={g} onChange={reload} />)}
          <Card title={tr("Historique")} pad={false}>
            {past.length === 0 ? <Empty icon="history" title={tr("Aucun post-traitement terminé")} /> : past.map((g) => (
              <div key={g[0].group_id} className="list-item">
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="truncate">{g[0].print_id ? <a href={`#/prints/${g[0].print_id}`}>{g[0].label}</a> : g[0].label}</div>
                  <div className="steps" style={{ marginTop: 4 }}>{g.map((t) => <span key={t.id} className={`step-chip ${t.status}`}>{STEP[t.step]} {minsec(t.duration_s)}</span>)}</div>
                </div>
                <span className="faint small nowrap">{ago(g[g.length - 1].finished_at || g[0].created_at)}</span>
                <May><button className="btn ghost icon sm" aria-label={tr("Supprimer")} onClick={() => run(async () => { await del(`/postprocess/groups/${g[0].group_id}`); reload(); })}><Icon name="trash" size={13} /></button></May>
              </div>
            ))}
          </Card>
        </div>
        <div className="stack" style={{ gap: 16 }}>
          <Card title={tr("À post-traiter")} pad={false}>
            {!todo?.length ? <Empty icon="check" title={tr("Rien en attente")} text={tr("Les impressions résine réussies des 7 derniers jours sans post-traitement apparaissent ici.")} /> :
              todo.map((p: any) => (
                <div key={p.id} className="list-item">
                  <div style={{ flex: 1, minWidth: 0 }}><div className="truncate"><a href={`#/prints/${p.id}`}>{p.name}</a></div><div className="faint small">{tr("{0} · terminée {1}", { 0: p.printer_name || "—", 1: ago(p.ended_at) })}</div></div>
                  <May><button className="btn sm primary" onClick={() => setStarting({ print: p })}>{tr("Démarrer")}</button></May>
                  <May><button className="btn ghost icon sm" title={tr("Pas de post-traitement pour cette impression")} aria-label={tr("Ignorer")} onClick={() => run(async () => { await post(`/postprocess/todo/${p.id}/dismiss`); reload(); })}><Icon name="x" size={13} /></button></May>
                </div>
              ))}
          </Card>
          <Presets />
        </div>
      </div>
      {starting && <StartModal print={starting.print} onClose={() => { setStarting(null); reload(); }} />}
    </>
  );
}

function Presets() {
  const { data: presets, reload } = useLoad(() => get("/postprocess/presets"));
  const { data: materials } = useLoad(() => get("/materials?kind=resin"), [], false);
  const [editing, setEditing] = useState<any>(null);
  const mname = (id: number) => { const m = materials?.find((x: any) => x.id === id); return m ? `${m.brand || ""} ${m.name}`.trim() : null; };
  return (
    <Card title={tr("Préréglages")} pad={false} actions={<May><button className="btn sm" onClick={() => setEditing({ step: "wash", duration_s: null, name: "" })}><Icon name="plus" size={14} />{tr("Ajouter")}</button></May>}>
      {!presets?.length ? <Empty icon="timer" title={tr("Aucun préréglage")} text={tr("Enregistrez les durées de lavage et de polymérisation de vos résines (fiche technique du fabricant, vos tests).")} /> :
        presets.map((p: any) => (
          <div key={p.id} className="list-item">
            <Icon name={STEP_ICON[p.step]} size={15} />
            <div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{STEP[p.step]} · {minsec(p.duration_s)}{p.material_id ? ` · ${mname(p.material_id) || tr("résine")}` : ""}</div></div>
            <May><button className="btn ghost icon sm" aria-label={tr("Modifier")} onClick={() => setEditing(p)}><Icon name="edit" size={13} /></button></May>
          </div>
        ))}
      {editing && <PresetForm preset={editing} materials={materials || []} onClose={() => { setEditing(null); reload(); }} />}
    </Card>
  );
}

function PresetForm({ preset, materials, onClose }: { preset: any; materials: any[]; onClose: () => void }) {
  const [f, setF] = useState<any>({ ...preset });
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const body = { name: f.name, step: f.step, duration_s: f.duration_s, material_id: f.material_id || null, notes: f.notes || null };
  return (
    <Modal title={preset.id ? tr("Modifier le préréglage") : tr("Nouveau préréglage")} onClose={onClose} footer={<>
      {preset.id && <button className="btn danger" onClick={() => run(async () => { await del(`/postprocess/presets/${preset.id}`); onClose(); })}><Icon name="trash" />{tr("Supprimer")}</button>}
      <span className="spacer" />
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !f.name?.trim() || !f.duration_s} onClick={() => run(async () => { if (preset.id) await patch(`/postprocess/presets/${preset.id}`, body); else await post("/postprocess/presets", body); onClose(); }, tr("Préréglage enregistré"))}>{tr("Enregistrer")}</button>
    </>}>
      <div className="form-grid">
        <Field label={tr("Nom")} full><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder={tr("ex. Lavage IPA — station")} /></Field>
        <Field label={tr("Étape")}><select value={f.step} onChange={(e) => set("step", e.target.value)}>{Object.entries(STEP).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <Field label={tr("Durée")}><DurationInput unit="ms" value={f.duration_s} onChange={(v) => set("duration_s", v)} /></Field>
        <Field label={tr("Résine (optionnel)")} full hint={tr("Proposé en premier pour les impressions faites avec cette résine")}><select value={f.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}><option value="">{tr("Toutes les résines")}</option>{materials.map((m) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        <Field label={tr("Source / notes")} full><input value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} placeholder={tr("ex. fiche technique fabricant, test du 12/03")} /></Field>
      </div>
    </Modal>
  );
}

/** Post-processing of one print (print detail). */
