import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, DurationInput, Empty, ErrorBox, Field, Loading, Modal, Progress, useAsync, useNow } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr, locale } from "../lib/i18n";
import { useIntent } from "../lib/router";

export const STEP: Record<string, string> = { wash: tr("Lavage"), dry: tr("Séchage"), cure: tr("Polymérisation"), other: tr("Autre") };
const STEP_ICON: Record<string, string> = { wash: "droplet", dry: "sun", cure: "sun", other: "timer" };

export function clock(s: number) {
  s = Math.max(0, Math.ceil(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const p = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(sec)}` : `${p(m)}:${p(sec)}`;
}
export const minsec = (s: number) => {
  const m = Math.floor(s / 60), sec = Math.round(s % 60);
  return m ? `${m} min${sec ? ` ${sec} s` : ""}` : `${sec} s`;
};

function remaining(t: any, now: number) {
  if (t.status === "running") return Math.max(0, t.ends_at - now);
  return t.remaining_s ?? t.duration_s;
}

/** Group timers by run (group_id), steps in order. */
function groups(timers: any[]) {
  const m = new Map<string, any[]>();
  for (const t of timers) m.set(t.group_id, [...(m.get(t.group_id) || []), t]);
  return [...m.values()].map((g) => g.sort((a, b) => a.seq - b.seq));
}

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
      <div className="page-head"><h1>{tr("Post-traitement")}</h1><span className="spacer" /><button className="btn primary" onClick={() => setStarting({})}><Icon name="timer" />{tr("Démarrer un minuteur")}</button></div>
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
                <button className="btn ghost icon sm" aria-label={tr("Supprimer")} onClick={() => run(async () => { await del(`/postprocess/groups/${g[0].group_id}`); reload(); })}><Icon name="trash" size={13} /></button>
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
                  <button className="btn sm primary" onClick={() => setStarting({ print: p })}>{tr("Démarrer")}</button>
                  <button className="btn ghost icon sm" title={tr("Pas de post-traitement pour cette impression")} aria-label={tr("Ignorer")} onClick={() => run(async () => { await post(`/postprocess/todo/${p.id}/dismiss`); reload(); })}><Icon name="x" size={13} /></button>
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

export function RunCard({ steps, onChange, compact }: { steps: any[]; onChange: () => void; compact?: boolean }) {
  const now = useNow(500);
  const { busy, run } = useAsync();
  const [cancel, setCancel] = useState<any>(null);
  const cur = steps.find((t) => t.status === "running" || t.status === "paused") || steps.find((t) => t.status === "pending");
  const act = (t: any, action: string, seconds?: number) => run(async () => { await post(`/postprocess/timers/${t.id}`, { action, seconds }); onChange(); });
  if (!cur) return null;
  const left = remaining(cur, now);
  const frac = cur.status === "pending" ? 0 : 1 - left / cur.duration_s;
  const prevDone = steps.filter((t) => t.seq < cur.seq && t.status === "done").pop();
  return (
    <div className="timer-card">
      <div className="row between" style={{ marginBottom: 6 }}>
        <div style={{ minWidth: 0 }}>
          <strong className="truncate">{cur.print_id ? <a href={`#/prints/${cur.print_id}`} style={{ color: "inherit" }}>{cur.label}</a> : cur.label}</strong>
          <div className="steps" style={{ marginTop: 4 }}>{steps.map((t) => <span key={t.id} className={`step-chip ${t.status}`}>{t.status === "done" && <Icon name="check" size={11} />}{STEP[t.step]} {minsec(t.duration_s)}</span>)}</div>
        </div>
        <button className="btn ghost icon sm" aria-label={tr("Annuler l'étape")} title={tr("Annuler cette étape")} onClick={() => setCancel(cur)}><Icon name="x" size={14} /></button>
      </div>
      <div className="row wrap" style={{ gap: 16, alignItems: "flex-end" }}>
        <div style={{ flex: 1, minWidth: 180 }}>
          <div className="muted small row" style={{ gap: 6 }}><Icon name={STEP_ICON[cur.step]} size={14} />{STEP[cur.step]}{cur.status === "paused" && <Badge tone="warn">{tr("En pause")}</Badge>}{cur.status === "pending" && <Badge>{tr("À démarrer")}</Badge>}</div>
          <div className={compact ? "" : "timer-big"} style={compact ? { fontSize: 24, fontWeight: 650, fontVariantNumeric: "tabular-nums" } : undefined}>{clock(left)}</div>
          <Progress value={frac} tone={cur.status === "paused" ? "warn" : ""} />
          {cur.status === "running" && <div className="faint small" style={{ marginTop: 4 }}>{tr("Fin à {0}", { 0: new Date(cur.ends_at * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }) })}</div>}
          {cur.status === "pending" && prevDone && <div className="small" style={{ marginTop: 4, color: "var(--ok)" }}>{tr("{0} terminé{1} — placez la pièce puis démarrez.", { 0: STEP[prevDone.step], 1: prevDone.step === "cure" ? "e" : "" })}</div>}
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          {cur.status === "pending" && <button className="btn primary" disabled={busy} onClick={() => act(cur, "start")}><Icon name="play" />{tr("Démarrer")}</button>}
          {cur.status === "running" && <button className="btn" disabled={busy} onClick={() => act(cur, "pause")}><Icon name="pause" />{tr("Pause")}</button>}
          {cur.status === "paused" && <button className="btn primary" disabled={busy} onClick={() => act(cur, "resume")}><Icon name="play" />{tr("Reprendre")}</button>}
          <button className="btn sm" disabled={busy} onClick={() => act(cur, "extend", 60)}>{tr("+1 min")}</button>
          {cur.status !== "pending" && <button className="btn sm" disabled={busy || left < 61} onClick={() => act(cur, "extend", -60)}>{tr("−1 min")}</button>}
          {cur.status !== "pending" && <button className="btn sm" disabled={busy} onClick={() => act(cur, "finish")}><Icon name="check" size={14} />{tr("Terminer")}</button>}
        </div>
      </div>
      {cancel && <Confirm title={tr("Annuler l'étape")} danger confirmLabel={tr("Annuler l'étape")} text={tr("Annuler « {0} » de {1} ? Les étapes suivantes restent disponibles.", { 0: STEP[cancel.step], 1: cancel.label })}
        onConfirm={async () => { await post(`/postprocess/timers/${cancel.id}`, { action: "cancel" }); onChange(); }} onClose={() => setCancel(null)} />}
    </div>
  );
}

export function StartModal({ print, onClose }: { print?: any; onClose: () => void }) {
  const { data: todo } = useLoad(() => get("/postprocess/todo?days=30"), [], false);
  const [printId, setPrintId] = useState<number | null>(print?.id ?? null);
  const selected = print || todo?.find((p: any) => p.id === printId);
  const materialId = selected?.material_id;
  const { data: presets } = useLoad(() => get(`/postprocess/presets${materialId ? `?material_id=${materialId}` : ""}`), [materialId], false);
  const [label, setLabel] = useState("");
  const [steps, setSteps] = useState<any[]>([{ step: "wash", duration_s: null }, { step: "cure", duration_s: null }]);
  const { busy, run } = useAsync();
  const setStep = (i: number, k: string, v: any) => setSteps((s) => s.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const valid = steps.length > 0 && steps.every((s) => s.duration_s && s.duration_s > 0);
  return (
    <Modal title={tr("Démarrer un post-traitement")} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !valid} onClick={() => run(async () => {
        await post("/postprocess/timers", { print_id: printId, label: label || null, steps: steps.map((s) => ({ step: s.step, duration_s: s.duration_s })) });
        onClose();
      }, tr("Minuteur démarré"))}><Icon name="play" />{tr("Démarrer {0}", { 0: STEP[steps[0]?.step]?.toLowerCase() })}</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="form-grid">
          <Field label={tr("Impression")}>
            {print ? <input value={print.name} disabled /> :
              <select value={printId ?? ""} onChange={(e) => setPrintId(e.target.value ? Number(e.target.value) : null)}>
                <option value="">{tr("— Aucune (minuteur libre) —")}</option>
                {todo?.map((p: any) => <option key={p.id} value={p.id}>{p.name} · {p.printer_name || ""} · {dateTime(p.ended_at)}</option>)}
              </select>}
          </Field>
          <Field label={tr("Libellé (optionnel)")}><input value={label} onChange={(e) => setLabel(e.target.value)} placeholder={selected?.name || tr("ex. Lot de figurines")} /></Field>
        </div>
        <div className="stack" style={{ gap: 8 }}>
          <span className="small muted">{tr("Étapes — la première démarre tout de suite, les suivantes quand vous avez déplacé la pièce.")}</span>
          {steps.map((s, i) => {
            const mine = (presets || []).filter((p: any) => p.step === s.step);
            return (
              <div key={i} className="card" style={{ padding: 10 }}>
                <div className="row wrap" style={{ gap: 10 }}>
                  <span className="qpos">{i + 1}</span>
                  <select value={s.step} onChange={(e) => setStep(i, "step", e.target.value)} style={{ width: 170 }}>{Object.entries(STEP).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
                  <DurationInput unit="ms" value={s.duration_s} onChange={(v) => setStep(i, "duration_s", v)} />
                  <span className="spacer" />
                  <button className="btn ghost icon sm" aria-label={tr("Monter")} disabled={i === 0} onClick={() => setSteps((x) => { const y = [...x]; [y[i - 1], y[i]] = [y[i], y[i - 1]]; return y; })}><Icon name="up" size={14} /></button>
                  <button className="btn ghost icon sm" aria-label={tr("Retirer")} disabled={steps.length === 1} onClick={() => setSteps((x) => x.filter((_, j) => j !== i))}><Icon name="trash" size={14} /></button>
                </div>
                {mine.length > 0 && <div className="chips" style={{ margin: "8px 0 0" }}>{mine.map((p: any) => <button key={p.id} type="button" className={`chip ${s.duration_s === p.duration_s ? "active" : ""}`} onClick={() => setStep(i, "duration_s", p.duration_s)}>{p.name} · {minsec(p.duration_s)}{p.material_id && p.material_id === materialId ? " ★" : ""}</button>)}</div>}
              </div>
            );
          })}
          <button className="btn sm" style={{ alignSelf: "flex-start" }} disabled={steps.length >= 10} onClick={() => setSteps((s) => [...s, { step: "other", duration_s: null }])}><Icon name="plus" size={14} />{tr("Ajouter une étape")}</button>
        </div>
        {(!presets || presets.length === 0) && <div className="callout small">{tr("Aucun préréglage : saisissez les durées de la fiche technique de votre résine et de votre station, puis enregistrez-les comme préréglages dans la page Post-traitement pour les retrouver en un clic.")}</div>}
      </div>
    </Modal>
  );
}

function Presets() {
  const { data: presets, reload } = useLoad(() => get("/postprocess/presets"));
  const { data: materials } = useLoad(() => get("/materials?kind=resin"), [], false);
  const [editing, setEditing] = useState<any>(null);
  const mname = (id: number) => { const m = materials?.find((x: any) => x.id === id); return m ? `${m.brand || ""} ${m.name}`.trim() : null; };
  return (
    <Card title={tr("Préréglages")} pad={false} actions={<button className="btn sm" onClick={() => setEditing({ step: "wash", duration_s: null, name: "" })}><Icon name="plus" size={14} />{tr("Ajouter")}</button>}>
      {!presets?.length ? <Empty icon="timer" title={tr("Aucun préréglage")} text={tr("Enregistrez les durées de lavage et de polymérisation de vos résines (fiche technique du fabricant, vos tests).")} /> :
        presets.map((p: any) => (
          <div key={p.id} className="list-item">
            <Icon name={STEP_ICON[p.step]} size={15} />
            <div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{p.name}</div><div className="faint small">{STEP[p.step]} · {minsec(p.duration_s)}{p.material_id ? ` · ${mname(p.material_id) || tr("résine")}` : ""}</div></div>
            <button className="btn ghost icon sm" aria-label={tr("Modifier")} onClick={() => setEditing(p)}><Icon name="edit" size={13} /></button>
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
export function PrintPostProcess({ print }: { print: any }) {
  const { data: timers, reload } = useLoad(() => get(`/postprocess/timers?active=false&print_id=${print.id}`), [print.id]);
  const [starting, setStarting] = useState(false);
  const gs = groups(timers || []);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row between"><h3>{tr("Post-traitement")}</h3><button className="btn sm" onClick={() => setStarting(true)}><Icon name="timer" size={14} />{tr("Démarrer")}</button></div>
      {gs.length === 0 ? <div className="faint small">{tr("Aucun lavage ni polymérisation enregistré pour cette impression.")}</div> :
        gs.map((g) => g.some((t) => ["pending", "running", "paused"].includes(t.status))
          ? <RunCard key={g[0].group_id} steps={g} onChange={reload} compact />
          : <div key={g[0].group_id} className="steps">{g.map((t) => <span key={t.id} className={`step-chip ${t.status}`}>{t.status === "done" && <Icon name="check" size={11} />}{STEP[t.step]} {minsec(t.duration_s)}</span>)}<span className="faint small">{dateTime(g[g.length - 1].finished_at)}</span></div>)}
      {starting && <StartModal print={{ id: print.id, name: print.name, material_id: print.material_id }} onClose={() => { setStarting(false); reload(); }} />}
    </div>
  );
}
