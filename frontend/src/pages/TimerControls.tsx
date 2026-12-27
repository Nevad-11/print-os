import { useState } from "react";
import { get, post } from "../lib/api";
import { dateTime } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Confirm, DurationInput, Field, Menu, Modal, Progress, useAsync, useNow, May } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { can } from "../lib/features";
import { tr, locale } from "../lib/i18n";

export const STEP: Record<string, string> = { wash: tr("Lavage"), dry: tr("Séchage"), cure: tr("Polymérisation"), other: tr("Autre") };
export const STEP_ICON: Record<string, string> = { wash: "droplet", dry: "sun", cure: "sun", other: "timer" };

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
export function groups(timers: any[]) {
  const m = new Map<string, any[]>();
  for (const t of timers) m.set(t.group_id, [...(m.get(t.group_id) || []), t]);
  return [...m.values()].map((g) => g.sort((a, b) => a.seq - b.seq));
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
        <May><Menu items={[
          { label: tr("+1 min"), icon: "plus", disabled: busy, onClick: () => act(cur, "extend", 60) },
          { label: tr("−1 min"), icon: "down", hidden: cur.status === "pending", disabled: busy || left < 61, onClick: () => act(cur, "extend", -60) },
          { label: tr("Terminer l'étape maintenant"), icon: "check", hidden: cur.status === "pending", disabled: busy, onClick: () => act(cur, "finish") },
          { label: tr("Annuler l'étape"), icon: "x", danger: true, onClick: () => setCancel(cur) },
        ]} /></May>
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
          {cur.status === "pending" && can("workshop.write") && <button className="btn primary" disabled={busy} onClick={() => act(cur, "start")}><Icon name="play" />{tr("Démarrer")}</button>}
          {cur.status === "running" && can("workshop.write") && <button className="btn" disabled={busy} onClick={() => act(cur, "pause")}><Icon name="pause" />{tr("Pause")}</button>}
          {cur.status === "paused" && can("workshop.write") && <button className="btn primary" disabled={busy} onClick={() => act(cur, "resume")}><Icon name="play" />{tr("Reprendre")}</button>}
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

export function PrintPostProcess({ print }: { print: any }) {
  const { data: timers, reload } = useLoad(() => get(`/postprocess/timers?active=false&print_id=${print.id}`), [print.id]);
  const [starting, setStarting] = useState(false);
  const gs = groups(timers || []);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row between"><h3>{tr("Post-traitement")}</h3><May><button className="btn sm" onClick={() => setStarting(true)}><Icon name="timer" size={14} />{tr("Démarrer")}</button></May></div>
      {gs.length === 0 ? <div className="faint small">{tr("Aucun lavage ni polymérisation enregistré pour cette impression.")}</div> :
        gs.map((g) => g.some((t) => ["pending", "running", "paused"].includes(t.status))
          ? <RunCard key={g[0].group_id} steps={g} onChange={reload} compact />
          : <div key={g[0].group_id} className="steps">{g.map((t) => <span key={t.id} className={`step-chip ${t.status}`}>{t.status === "done" && <Icon name="check" size={11} />}{STEP[t.step]} {minsec(t.duration_s)}</span>)}<span className="faint small">{dateTime(g[g.length - 1].finished_at)}</span></div>)}
      {starting && <StartModal print={{ id: print.id, name: print.name, material_id: print.material_id }} onClose={() => { setStarting(false); reload(); }} />}
    </div>
  );
}
