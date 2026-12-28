// The Bridges of the workspace: association with a code, approval, printers found in the workshop, revocation.
import { useEffect, useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { can } from "../lib/features";
import { ago } from "../lib/format";
import { tr, trn } from "../lib/i18n";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, May, Menu, Modal, useAsync, useNow } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { usePublicConfig } from "./session";

const stamp = (iso?: string | null) => (iso ? new Date(iso).getTime() / 1000 : null);

export default function Bridges() {
  const { data, error, loading, reload } = useLoad(() => get<any[]>("/cloud/bridges"));
  const [pairing, setPairing] = useState(false);
  const [open, setOpen] = useState<{ what: "scan" | "rename" | "revoke"; b: any } | null>(null);
  const { busy, run } = useAsync();
  // someone waiting in front of the Bridge: its request must appear by itself
  useEffect(() => { if (!pairing) return; const t = setInterval(reload, 3000); return () => clearInterval(t); }, [pairing]);
  const waiting = data?.some((b) => b.status === "pending");
  useEffect(() => { if (waiting) setPairing(false); }, [waiting]);
  const close = () => { setOpen(null); reload(); };
  return (
    <>
      <div className="page-head"><h1>{tr("Bridges")}</h1><span className="spacer" />
        <May do="devices.manage"><button className="btn primary" onClick={() => setPairing(true)}><Icon name="plus" />{tr("Associer un Bridge")}</button></May></div>
      <p className="muted" style={{ marginTop: 0, maxWidth: 720 }}>{tr("Un Bridge est un ordinateur de l'atelier où PRINT OS est ouvert. Il suit vos imprimantes sur le réseau local et transmet leur état ici. Sans Internet, il continue seul, et rattrape ensuite.")}</p>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : data?.length === 0 ? (
        <Card><Empty icon="link" title={tr("Aucun Bridge associé")} text={tr("Associez un ordinateur de l'atelier pour voir vos imprimantes en direct.")}
          action={<May do="devices.manage"><button className="btn primary" onClick={() => setPairing(true)}>{tr("Associer un Bridge")}</button></May>} /></Card>
      ) : <div className="grid cols-2">{data?.map((b) => (
        <Card key={b.id} title={<span className="row">{b.name}{b.status === "pending" ? <Badge tone="warn" dot>{tr("À approuver")}</Badge> : b.online ? <Badge tone="ok" dot>{tr("En ligne")}</Badge> : <Badge tone="err" dot>{tr("Hors ligne")}</Badge>}</span>}
          actions={<May do="devices.manage"><Menu items={[
            { label: tr("Renommer"), icon: "edit", onClick: () => setOpen({ what: "rename", b }) },
            { label: b.status === "pending" ? tr("Refuser") : tr("Révoquer"), icon: "trash", danger: true, onClick: () => setOpen({ what: "revoke", b }) },
          ]} /></May>}>
          <div className="stack">
            {b.status === "pending" && <div className="callout warn">
              <div className="small">{tr("Vérifiez que cette empreinte est la même que celle affichée par le Bridge :")}</div>
              <div className="fingerprint" style={{ margin: "6px 0 10px" }}>{b.fingerprint}</div>
              <May do="devices.manage"><button className="btn primary sm" disabled={busy} onClick={() => run(async () => { await post(`/cloud/bridges/${b.id}/approve`); reload(); }, tr("Bridge approuvé"))}><Icon name="check" size={14} />{tr("Elle est identique, approuver")}</button></May>
            </div>}
            <dl className="kv small">
              <dt>{tr("Imprimantes")}</dt><dd>{b.printers}</dd>
              {b.status === "active" && <><dt>{tr("Dernier contact")}</dt><dd>{b.online ? tr("maintenant") : ago(stamp(b.last_seen_at))}</dd></>}
              <dt>{tr("Ordinateur")}</dt><dd>{b.platform} · PRINT OS {b.app_version}</dd>
              {b.status === "active" && <><dt>{tr("Empreinte")}</dt><dd className="mono">{b.fingerprint}</dd>
                <dt>{tr("Commandes à distance")}</dt><dd>{b.policy.machine_control ? tr("autorisées sur le Bridge") : tr("non autorisées sur le Bridge")}</dd>
                <dt>{tr("Commandes machine")}</dt><dd>{b.policy.manual_control ? tr("autorisées sur le Bridge") : tr("non autorisées sur le Bridge")}</dd>
                <dt>{tr("Impressions à distance")}</dt><dd>{b.policy.remote_prints ? tr("autorisées sur le Bridge") : tr("non autorisées sur le Bridge")}</dd>
                <dt>{tr("Fichiers des imprimantes")}</dt><dd>{b.policy.printer_files ? tr("partagés par le Bridge") : tr("non partagés par le Bridge")}</dd>
                <dt>{tr("Caméras")}</dt><dd>{b.policy.cameras ? tr("partagées par le Bridge") : tr("non partagées par le Bridge")}</dd>
                <dt>{tr("Timelapses")}</dt><dd>{b.policy.timelapses ? tr("partagés par le Bridge") : tr("non partagés par le Bridge")}</dd>
                <dt>{tr("Surveillance des échecs")}</dt><dd>{b.policy.failure_watch ? tr("partagée par le Bridge") : tr("non partagée par le Bridge")}</dd>
                <dt>{tr("Calculs (tranchage, simulation)")}</dt><dd>{b.policy.computing ? tr("autorisés sur le Bridge") : tr("non autorisés sur le Bridge")}</dd>
                <dt>{tr("Modèles d'IA pour l'assistant")}</dt><dd>{b.policy.assistant ? tr("autorisés sur le Bridge") : tr("non autorisés sur le Bridge")}</dd>
                <dt>{tr("Copie de sa bibliothèque")}</dt><dd>{b.policy.library ? tr("autorisée sur le Bridge") : tr("non autorisée sur le Bridge")}</dd></>}
            </dl>
            {b.skipped.length > 0 && <div className="callout warn small">{tr("Limite de la formule atteinte, imprimantes non suivies ici : {0}.", { 0: b.skipped.join(", ") })}</div>}
            {b.online && b.policy.discovery && can("printers.manage") && <div><button className="btn sm" onClick={() => setOpen({ what: "scan", b })}><Icon name="search" size={14} />{tr("Rechercher des imprimantes")}</button></div>}
          </div>
        </Card>
      ))}</div>}
      {pairing && <Pair onClose={() => setPairing(false)} />}
      {open?.what === "scan" && <Scan b={open.b} onClose={close} />}
      {open?.what === "rename" && <Rename b={open.b} onClose={close} />}
      {open?.what === "revoke" && <Confirm title={open.b.status === "pending" ? tr("Refuser ce Bridge") : tr("Révoquer « {0} »", { 0: open.b.name })} danger confirmLabel={open.b.status === "pending" ? tr("Refuser") : tr("Révoquer")}
        text={tr("Il perd tout de suite l'accès à cet espace. Les imprimantes et l'historique déjà enregistrés ici restent. Pour le reconnecter, il faudra l'associer de nouveau.")}
        onConfirm={async () => { await del(`/cloud/bridges/${open.b.id}`); reload(); }} onClose={() => setOpen(null)} />}
    </>
  );
}

function Pair({ onClose }: { onClose: () => void }) {
  const [c, setC] = useState<{ code: string; cloud: string; ends: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const now = useNow(1000);
  const download = usePublicConfig()?.links.download;
  const ask = () => { setError(null); post("/cloud/bridges/codes").then((r) => setC({ ...r, ends: Date.now() / 1000 + r.expires_in })).catch((e) => setError(e.message)); };
  useEffect(ask, []);
  const left = c ? Math.max(0, Math.round(c.ends - now)) : 0;
  return (
    <Modal title={tr("Associer un Bridge")} onClose={onClose} footer={<button className="btn" onClick={onClose}>{tr("Fermer")}</button>}>
      <ErrorBox error={error} />
      {c && <div className="stack" style={{ gap: 18 }}>
        <div>
          <div className="pair-code" aria-label={tr("Code d'association")}>{c.code}</div>
          <div className="row between small" style={{ marginTop: 8 }}>
            <span className="muted">{left > 0 ? tr("Valable encore {0}, une seule fois.", { 0: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` }) : tr("Ce code a expiré.")}</span>
            <button className="btn ghost sm" onClick={ask}><Icon name="refresh" size={14} />{tr("Nouveau code")}</button></div>
        </div>
        <ol className="steps-list">
          <li><div>{tr("Sur un ordinateur de l'atelier, ouvrez PRINT OS › Paramètres › PRINT OS Cloud. Saisissez cette adresse et le code :")}
            <Command text={c.cloud} />
            {download && <div className="small" style={{ marginTop: 6 }}>{tr("Pas encore installé ?")} <a href={download} target="_blank" rel="noreferrer">{tr("Télécharger PRINT OS")}</a></div>}</div></li>
          <li><div>{tr("Une empreinte s'affiche des deux côtés : comparez, puis approuvez ici.")}</div></li>
        </ol>
        <details className="small"><summary>{tr("Sans l'application : le Bridge autonome")}</summary>
          <p>{tr("Ouvrez printos-bridge sur cet ordinateur : il demande cette adresse et ce code, puis ce que l'espace peut y faire. En une commande :")}</p>
          <Command text={`printos-bridge pair ${c.code} --cloud ${c.cloud}`} /></details>
        <div className="row muted small"><span className="spinner" />{tr("En attente du Bridge…")}</div>
      </div>}
    </Modal>
  );
}

function Command({ text }: { text: string }) {
  return <div className="command" style={{ marginTop: 6 }}><code>{text}</code><button className="btn ghost sm" onClick={() => navigator.clipboard?.writeText(text).then(() => toast("success", tr("Copié")), () => toast("error", tr("Copie impossible")))}>{tr("Copier")}</button></div>;
}

function Rename({ b, onClose }: { b: any; onClose: () => void }) {
  const [name, setName] = useState(b.name);
  const { busy, run } = useAsync();
  return (
    <Modal title={tr("Renommer")} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !name.trim()} onClick={() => run(async () => { await patch(`/cloud/bridges/${b.id}`, { name: name.trim() }); onClose(); })}>{tr("Enregistrer")}</button></>}>
      <Field label={tr("Nom")}><input value={name} maxLength={80} autoFocus onChange={(e) => setName(e.target.value)} /></Field>
    </Modal>
  );
}

function Scan({ b, onClose }: { b: any; onClose: () => void }) {
  const [found, setFound] = useState<any[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<{ ref: string; name: string; kind: string } | null>(null);
  const { busy, run } = useAsync();
  const scan = () => { setFound(null); setError(null); post(`/cloud/bridges/${b.id}/scan`).then((r) => setFound(r.found)).catch((e) => { setError(e.message); setFound([]); }); };
  useEffect(scan, []);
  const add = () => run(async () => {
    await post(`/cloud/bridges/${b.id}/printers`, { found: form!.ref, name: form!.name.trim(), kind: form!.kind });
    onClose(); go("printers");
  }, tr("Imprimante ajoutée"));
  return (
    <Modal title={tr("Imprimantes trouvées par « {0} »", { 0: b.name })} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Fermer")}</button><button className="btn" disabled={!found} onClick={scan}><Icon name="refresh" />{tr("Relancer")}</button></>}>
      <ErrorBox error={error} />
      {!found ? <div className="row muted"><span className="spinner" />{tr("Le Bridge cherche sur le réseau de l'atelier…")}</div>
        : found.length === 0 ? (!error && <Empty icon="printer" title={tr("Aucune imprimante trouvée")} text={tr("Vérifiez qu'elles sont allumées et sur le même réseau que le Bridge.")} />)
          : <div className="stack"><div className="muted small">{trn("{0} machine répond.", "{0} machines répondent.", found.length)}</div>{found.map((f) => (
            <div key={f.ref} className="card"><div className="list-item">
              <Icon name="printer" />
              <div style={{ flex: 1, minWidth: 0 }}><strong className="truncate">{f.name}</strong><div className="faint small">{[f.name !== f.driver_name && f.driver_name, f.model !== f.name && f.model].filter(Boolean).join(" · ")}</div></div>
              {f.known ? <Badge tone="ok">{tr("Déjà ajoutée")}</Badge> : f.needs_code ? <span className="faint small" style={{ maxWidth: 200 }}>{tr("Demande un code d'accès : à ajouter depuis le Bridge.")}</span>
                : form?.ref === f.ref ? null : <button className="btn sm" onClick={() => setForm({ ref: f.ref, name: f.model || f.driver_name, kind: f.kinds[0] })}>{tr("Ajouter")}</button>}
            </div>
              {form?.ref === f.ref && <div className="card-body stack">
                <Field label={tr("Nom")}><input value={form!.name} maxLength={120} autoFocus onChange={(e) => setForm({ ...form!, name: e.target.value })} /></Field>
                {f.kinds.length > 1 && <Field label={tr("Technologie")}><select value={form!.kind} onChange={(e) => setForm({ ...form!, kind: e.target.value })}><option value="fdm">FDM</option><option value="resin">{tr("Résine (MSLA/SLA)")}</option></select></Field>}
                <div className="row"><button className="btn primary sm" disabled={busy || !form!.name.trim()} onClick={add}>{tr("Ajouter cette imprimante")}</button><button className="btn ghost sm" onClick={() => setForm(null)}>{tr("Annuler")}</button></div>
              </div>}
            </div>))}</div>}
    </Modal>
  );
}
