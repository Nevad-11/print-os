// The models, photos and assistant's notes of a workshop's computer, copied here by its Bridge: asked, followed, stopped.
import { useEffect, useState } from "react";
import { del, get, post } from "../lib/api";
import { has } from "../lib/features";
import { tr, trn } from "../lib/i18n";
import { useLoad } from "../lib/store";
import { Field, Modal, Progress, useAsync } from "../ui/kit";

type Kind = "model" | "photo" | "memory";
interface State {
  bridges: { id: string; name: string; allowed: boolean }[];
  copy: { id: string; name: string; online: boolean; what: Kind[]; status: "running" | "done" | "failed" | "cancelled"; message: string | null; total: number | null; done: number; counts: Record<string, number> } | null;
}
const KINDS: Record<Kind, string> = { model: tr("Modèles 3D"), photo: tr("Photos des impressions"), memory: tr("Notes de l'assistant") };
const BECAME: [string, string][] = [["copied", tr("en plus")], ["known", tr("déjà ici")], ["no_print", tr("sans leur impression dans cet espace")], ["missing", tr("sans fichier sur l'ordinateur")],
  ["large", tr("de plus de 256 Mo")], ["unreadable", tr("dont l'image ne s'ouvre pas")], ["damaged", tr("en erreur")]];

export function CopyLibrary() {
  const [open, setOpen] = useState(false);
  const { data, reload } = useLoad<State>(() => get("/cloud/copies"));
  const { busy, run } = useAsync();
  const c = data?.copy, running = c?.status === "running";
  useEffect(() => { if (!running) return; const t = setInterval(reload, 2000); return () => clearInterval(t); }, [running]);
  if (!running) return <><div className="row wrap"><button className="btn" disabled={!data} onClick={() => setOpen(true)}>{tr("Copier la bibliothèque…")}</button></div>
    {c && <Outcome c={c} />}{open && <Ask bridges={data!.bridges} onClose={() => setOpen(false)} onDone={reload} />}</>;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="row between small"><span>{c!.online ? tr("Copie depuis « {0} »", { 0: c!.name }) : tr("« {0} » est hors ligne : la copie reprendra à son retour.", { 0: c!.name })}</span>
        <span className="num muted">{c!.total != null && `${Math.min(c!.done, c!.total)} / ${c!.total}`}</span></div>
      <Progress value={c!.total ? c!.done / c!.total : 0} />
      <div><button className="btn sm" disabled={busy} onClick={() => run(async () => { await del(`/cloud/copies/${c!.id}`); reload(); }, tr("Copie arrêtée"))}>{tr("Arrêter la copie")}</button></div>
    </div>
  );
}

/** What became of the last one, in a line for each kind of thing. */
function Outcome({ c }: { c: NonNullable<State["copy"]> }) {
  const of = (k: Kind) => BECAME.filter(([w]) => c.counts[`${k}.${w}`]).map(([w, label]) => `${c.counts[`${k}.${w}`]} ${label}`).join(", ");
  const lines = c.what.filter(of);
  return (
    <div className={`small ${c.status === "failed" ? "callout warn" : "muted"}`}>
      {c.message && <div>{c.message}</div>}
      {lines.map((k) => <div key={k}>{KINDS[k]} : {of(k)}</div>)}
      {c.status === "done" && !lines.length && <div>{tr("Cet ordinateur n'avait rien à copier.")}</div>}
      {c.status === "cancelled" && <div>{tr("Copie arrêtée avant la fin : relancée, elle n'apportera que le reste.")}</div>}
    </div>
  );
}

function Ask({ bridges, onClose, onDone }: { bridges: State["bridges"]; onClose: () => void; onDone: () => void }) {
  const ready = bridges.filter((b) => b.allowed);
  const [chosen, setBridge] = useState<string>();
  const bridge = (ready.find((b) => b.id === chosen) || ready[0])?.id;      // one may be allowed, or leave, while this is open
  const [what, setWhat] = useState<Kind[]>(["model", "photo"]);
  const { busy, run } = useAsync();
  const start = () => run(async () => { await post("/cloud/copies", { bridge, what }); onDone(); onClose(); });
  return (
    <Modal title={tr("Copier la bibliothèque d'un ordinateur")} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{ready.length ? tr("Annuler") : tr("Fermer")}</button>
      {ready.length > 0 && <button className="btn primary" disabled={busy || !what.length} onClick={start}>{busy && <span className="spinner" />}{tr("Copier")}</button>}</>}>
      {!ready.length ? <div>{bridges.length ? trn("« {1} » est connecté, mais n'autorise pas cette copie.", "Aucun des {0} ordinateurs connectés n'autorise cette copie.", bridges.length, { 1: bridges[0].name })
        : tr("Aucun ordinateur de l'atelier n'est connecté à cet espace.")} {tr("Sur l'ordinateur : PRINT OS › Paramètres › PRINT OS Cloud, cochez « copier dans l'espace les modèles 3D, les photos et les notes de l'assistant ».")}</div>
        : <div className="stack" style={{ gap: 14 }}>
          {ready.length > 1 ? <Field label={tr("Ordinateur")}><select value={bridge} onChange={(e) => setBridge(e.target.value)}>{ready.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></Field>
            : <div>{tr("Depuis « {0} » :", { 0: ready[0].name })}</div>}
          <div className="stack" style={{ gap: 6 }}>{(Object.keys(KINDS) as Kind[]).filter((k) => k !== "memory" || has("assistant")).map((k) => (
            <label key={k} className="check"><input type="checkbox" checked={what.includes(k)} onChange={(e) => setWhat(e.target.checked ? [...what, k] : what.filter((x) => x !== k))} />
              <span>{KINDS[k]}{k === "memory" && <span className="faint small"> — {tr("lues par tous les membres qui utilisent l'assistant")}</span>}</span></label>))}</div>
          <div className="muted small">{tr("Les photos vont avec leurs impressions : importez d'abord l'atelier. Ce qui est déjà ici n'est pas doublé, et rien n'est effacé, ni ici ni sur l'ordinateur.")}</div>
        </div>}
    </Modal>
  );
}
