// This computer as a Bridge of PRINT OS Cloud: association with a code, what the cloud may do, dissociation.
import { useEffect, useState } from "react";
import { del, fileUrl, get, isPhone, post, put } from "../lib/api";
import { brand, tr, trn } from "../lib/i18n";
import { Badge, Card, Confirm, Field, Loading, Modal, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const TONE: Record<string, string> = { online: "ok", pending: "warn", revoked: "err", offline: "warn" };
const label = (state: string) => ({ online: tr("connecté"), pending: tr("à approuver"), revoked: tr("révoqué"), offline: tr("cloud injoignable") } as Record<string, string>)[state] || tr("connexion…");

export function CloudLink() {
  const [st, setSt] = useState<any>(null);
  const [f, setF] = useState({ cloud: "", code: "" });
  const [who, setWho] = useState<any>(null);
  const [ask, setAsk] = useState<"unpair" | "control" | "prints" | "cameras" | "films" | "watch" | "manual" | "files" | "computing" | "library" | "assistant" | null>(null);
  const { busy, run } = useAsync();
  const load = () => get("/bridge").then((r) => { setSt(r); setF((x) => ({ ...x, cloud: x.cloud || r.cloud })); }).catch(() => undefined);
  useEffect(() => { if (!isPhone()) load(); }, []);
  // approval and cuts happen elsewhere: seen without reloading the page
  useEffect(() => { if (!st?.linked) return; const t = setInterval(load, 3000); return () => clearInterval(t); }, [st?.linked]);
  const allow = (what: string, allowed: boolean) => run(async () => setSt(await put("/bridge/permissions", { what, allowed })));
  const title = <span className="row"><Icon name="link" size={16} />{brand} Cloud{st?.linked && <Badge tone={TONE[st.state] || ""} dot>{label(st.state)}</Badge>}</span>;
  if (isPhone()) return <Card title={title}><div className="muted small">{tr("L'association avec PRINT OS Cloud se règle sur l'ordinateur.")}</div></Card>;
  if (!st) return <Card title={title}><Loading /></Card>;
  return (
    <Card title={title}>
      {!st.linked ? <form className="stack" onSubmit={(e) => { e.preventDefault(); run(async () => setWho({ ...(await post("/bridge/check", f)), name: st.name })); }}>
        <div className="muted small">{tr("Suivez cet atelier depuis un navigateur, où que vous soyez. Facultatif : sans association, PRINT OS reste entièrement local et n'envoie rien.")}</div>
        <Field label={tr("Adresse du service")} hint={tr("Celle de votre propre serveur PRINT OS Cloud : aucun service public n'est ouvert pour l'instant.")}>
          <input value={f.cloud} placeholder="https://" spellCheck={false} autoCapitalize="off" onChange={(e) => setF({ ...f, cloud: e.target.value })} /></Field>
        <Field label={tr("Code d'association")} hint={tr("Affiché dans PRINT OS Cloud › Bridges › Associer un Bridge.")}>
          <input className="mono" value={f.code} placeholder="XXXXX-XXXXX" maxLength={20} autoComplete="off" spellCheck={false} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} /></Field>
        <div><button className="btn primary" disabled={busy || !f.cloud.trim() || f.code.trim().length < 8}>{tr("Continuer")}</button></div>
      </form> : <div className="stack">
        {st.state === "pending" && <div className="callout warn">
          <div className="small">{tr("Dans PRINT OS Cloud › Bridges, vérifiez que cette empreinte est la même, puis approuvez :")}</div>
          <div className="fingerprint" style={{ marginTop: 6 }}>{st.fingerprint}</div></div>}
        {st.state === "revoked" && <div className="callout err small">{tr("L'accès de cet ordinateur a été retiré dans PRINT OS Cloud. Vos imprimantes et vos données ici ne changent pas. Dissociez-le pour utiliser un nouveau code.")}</div>}
        {st.state === "offline" && <div className="callout warn small">{tr("Vos imprimantes restent suivies ici ; le reste sera envoyé au retour de la connexion.")}
          {st.waiting > 0 && ` ${trn("{0} événement en attente.", "{0} événements en attente.", st.waiting)}`}
          {st.detail && <div className="faint" style={{ marginTop: 4, wordBreak: "break-word" }}>{st.detail}</div>}</div>}
        <dl className="kv small">
          <dt>{tr("Espace")}</dt><dd>{st.workspace} · {st.organization}</dd>
          <dt>{tr("Service")}</dt><dd style={{ wordBreak: "break-all" }}>{st.cloud}</dd>
          <dt>{tr("Nom de cet ordinateur")}</dt><dd>{st.name}</dd>
          <dt>{tr("Empreinte")}</dt><dd className="mono">{st.fingerprint || tr("clé introuvable : dissociez, puis associez de nouveau")}</dd>
        </dl>
        <div className="stack" style={{ gap: 6 }}>
          <strong className="small">{tr("Depuis le cloud, les membres de l'espace peuvent :")}</strong>
          <label className="check"><input type="checkbox" checked={st.permissions.discovery} disabled={busy} onChange={(e) => allow("discovery", e.target.checked)} />{tr("rechercher des imprimantes sur ce réseau et les ajouter")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.machine_control} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("control") : allow("machine_control", false))} />{tr("mettre en pause, reprendre et arrêter une impression")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.manual_control} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("manual") : allow("manual_control", false))} />{tr("déplacer, chauffer et calibrer une machine, lancer ses macros")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.remote_prints} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("prints") : allow("remote_prints", false))} />{tr("envoyer un fichier tranché à une imprimante et lancer l'impression")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.printer_files} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("files") : allow("printer_files", false))} />{tr("voir et supprimer les fichiers gardés dans les imprimantes")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.cameras} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("cameras") : allow("cameras", false))} />{tr("voir en direct les caméras des imprimantes")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.timelapses} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("films") : allow("timelapses", false))} />{tr("lancer des timelapses, les régler et garder les films terminés")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.failure_watch} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("watch") : allow("failure_watch", false))} />{tr("régler la surveillance des échecs et recevoir ses alertes avec leur photo")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.computing} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("computing") : allow("computing", false))} />{tr("faire trancher et simuler des modèles par cet ordinateur (OrcaSlicer, CalculiX)")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.library} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("library") : allow("library", false))} />{tr("copier dans l'espace les modèles 3D, les photos et les notes de l'assistant")}</label>
          <label className="check"><input type="checkbox" checked={st.permissions.assistant} disabled={busy} onChange={(e) => (e.target.checked ? setAsk("assistant") : allow("assistant", false))} />{tr("poser leurs questions aux modèles d'IA de cet ordinateur (Ollama, LM Studio…)")}</label>
          {st.watched.length > 0 && <div className="callout warn small row"><Icon name="camera" size={15} />{tr("Caméra regardée en ce moment depuis le cloud : {0}", { 0: st.watched.join(", ") })}</div>}
          {st.films.sending ? <div className="muted small">{tr("Timelapse en cours d'envoi : {0} ({1} %)", { 0: st.films.sending, 1: Math.round(st.films.progress * 100) })}</div>
            : st.films.full ? <div className="callout warn small">{tr("L'espace de stockage de « {0} » est plein : les timelapses terminés attendent ici.", { 0: st.workspace })}</div>
            : st.films.waiting > 0 && <div className="muted small">{trn("{0} timelapse à envoyer", "{0} timelapses à envoyer", st.films.waiting)}</div>}
          {(st.works.running || st.works.waiting > 0) && <div className="muted small">{st.works.running && tr("Calcul en cours pour l'espace : {0} ({1} %)", { 0: st.works.running, 1: Math.round((st.works.progress || 0) * 100) })}
            {st.works.waiting > 0 && ` ${trn("{0} calcul en attente.", "{0} calculs en attente.", st.works.waiting)}`}</div>}
          {st.answers > 0 && <div className="muted small">{tr("Un modèle d'IA de cet ordinateur répond à une question de l'espace.")}</div>}
          {st.library.running && <div className="muted small">{tr("Copie de la bibliothèque dans l'espace ({0} %)", { 0: Math.round((st.library.progress || 0) * 100) })}</div>}
        </div>
        <div className="faint small">{tr("Envoyé : nom, modèle et état des imprimantes, et leurs impressions depuis l'association.")} {st.permissions.library ? tr("La bibliothèque est copiée quand l'espace le demande. Jamais envoyé : adresses, numéros de série et codes d'accès.") : tr("Jamais envoyé : adresses, numéros de série, codes d'accès et fichiers.")} {st.permissions.cameras ? tr("Les images des caméras partent seulement pendant que quelqu'un les regarde.") : !st.permissions.timelapses && !st.permissions.failure_watch && tr("Aucune image de caméra n'est envoyée.")} {st.permissions.timelapses && tr("Les timelapses terminés sont envoyés et gardés dans l'espace.")} {st.permissions.failure_watch && tr("Une alerte de la surveillance part avec sa photo, gardée dans l'espace.")} {st.permissions.computing && tr("Le résultat des tranchages demandés par l'espace y est renvoyé, avec la liste des profils d'OrcaSlicer.")}</div>
        <div><button className="btn danger" disabled={busy} onClick={() => setAsk("unpair")}>{tr("Dissocier")}</button></div>
      </div>}
      <div className="stack" style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid var(--border)" }}>
        <div className="muted small">{tr("Pour retrouver cet atelier dans un espace : imprimantes, stocks, impressions, entretien. Le fichier ne contient ni adresses, ni codes d'accès, ni numéros de série, ni modèles, ni images. Rien n'est envoyé : vous le choisissez ensuite dans PRINT OS Cloud › Paramètres.")}</div>
        <div><a className="btn" href={fileUrl("/bridge/transfer")} download><Icon name="download" size={14} />{tr("Préparer un fichier d'import")}</a></div>
      </div>
      {who && <Modal title={tr("Associer cet ordinateur")} onClose={() => setWho(null)} footer={<><button className="btn" onClick={() => setWho(null)}>{tr("Annuler")}</button>
        <button className="btn primary" disabled={busy || !who.name.trim()} onClick={() => run(async () => { setSt(await post("/bridge/pair", { cloud: who.cloud, code: f.code, name: who.name.trim() })); setWho(null); setF({ ...f, code: "" }); })}>{tr("Associer")}</button></>}>
        <div className="stack">
          <div>{tr("Ce code appartient à l'espace « {0} » de « {1} », sur {2}.", { 0: who.workspace, 1: who.organization, 2: who.cloud })}</div>
          <div className="muted small">{tr("Ses membres verront le nom, le modèle et l'état de vos imprimantes, et leurs prochaines impressions. Les adresses, codes d'accès et fichiers restent sur cet ordinateur.")}</div>
          <Field label={tr("Nom de cet ordinateur")}><input value={who.name} maxLength={80} onChange={(e) => setWho({ ...who, name: e.target.value })} /></Field>
        </div>
      </Modal>}
      {ask === "control" && <Confirm title={tr("Autoriser les commandes à distance")} confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={tr("Les membres de « {0} » qui en ont le droit pourront mettre en pause, reprendre et arrêter vos impressions sans être devant la machine. Chaque commande est confirmée dans le navigateur et inscrite au journal d'audit.", { 0: st.workspace })}
        onConfirm={() => allow("machine_control", true)} />}
      {ask === "manual" && <Confirm title={tr("Autoriser les commandes machine à distance")} danger confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » qui en ont le droit pourront déplacer la tête et le plateau, chauffer, lancer une calibration ou une macro de vos machines, et déclencher l'arrêt d'urgence, sans être sur place. Aucun G-code libre n'est accepté, et chaque commande est inscrite au journal d'audit.", { 0: st.workspace })}</span>
          <strong>{tr("Une machine peut bouger ou chauffer sans que personne ne soit devant : prévenez ceux qui travaillent à côté. Une chauffe demandée à distance se coupe après 30 minutes sans impression.")}</strong></div>}
        onConfirm={() => allow("manual_control", true)} />}
      {ask === "files" && <Confirm title={tr("Partager les fichiers des imprimantes")} confirmLabel={tr("Partager")} onClose={() => setAsk(null)}
        text={tr("Les membres de « {0} » qui en ont le droit verront le nom des fichiers gardés dans vos imprimantes et sur leur clé USB, et pourront les supprimer. Leur contenu reste ici. Lancer l'un d'eux demande aussi l'autorisation d'imprimer à distance.", { 0: st.workspace })}
        onConfirm={() => allow("printer_files", true)} />}
      {ask === "prints" && <Confirm title={tr("Autoriser les impressions à distance")} danger confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » qui en ont le droit pourront envoyer un fichier tranché à vos imprimantes et le lancer sans être devant la machine. Chaque lancement est confirmé dans le navigateur et inscrit au journal d'audit.", { 0: st.workspace })}</span>
          <strong>{tr("PRINT OS ne voit pas si le plateau est vide : convenez avec eux de qui le vérifie avant un lancement.")}</strong></div>}
        onConfirm={() => allow("remote_prints", true)} />}
      {ask === "cameras" && <Confirm title={tr("Partager les caméras")} confirmLabel={tr("Partager")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » qui en ont le droit verront en direct ce que filment les caméras de vos imprimantes. Les images passent par le service sans y être enregistrées ; l'une d'elles n'y reste que si quelqu'un l'ajoute à une impression.", { 0: st.workspace })}</span>
          <strong>{tr("Prévenez les personnes qui passent devant ces caméras. Cette page indique quand l'une d'elles est regardée.")}</strong></div>}
        onConfirm={() => allow("cameras", true)} />}
      {ask === "films" && <Confirm title={tr("Partager les timelapses")} confirmLabel={tr("Partager")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » qui en ont le droit pourront lancer un timelapse et décider lesquels se lancent tout seuls. Tous ceux enregistrés à partir de maintenant, ici ou depuis le navigateur, seront envoyés une fois terminés et gardés dans l'espace, où ils prennent de la place. Ceux d'avant restent ici.", { 0: st.workspace })}</span>
          <strong>{tr("Prévenez les personnes qui passent devant ces caméras : contrairement au direct, un film est conservé.")}</strong></div>}
        onConfirm={() => allow("timelapses", true)} />}
      {ask === "watch" && <Confirm title={tr("Partager la surveillance des échecs")} confirmLabel={tr("Partager")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » verront ce que dit la surveillance de vos impressions. Quand elle signale un échec possible, l'image qui l'a alertée est envoyée et gardée dans l'espace, pour ceux qui ont le droit de voir les caméras. Ils pourront aussi la régler et la tester ; l'avis de l'IA, lui, ne s'active qu'ici.", { 0: st.workspace })}</span>
          <strong>{tr("Prévenez les personnes qui passent devant ces caméras : l'image d'une alerte est conservée.")}</strong></div>}
        onConfirm={() => allow("failure_watch", true)} />}
      {ask === "computing" && <Confirm title={tr("Autoriser les calculs")} confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les membres de « {0} » qui en ont le droit pourront faire trancher leurs modèles par l'OrcaSlicer installé ici, et simuler leur résistance avec CalculiX. Le modèle est reçu, calculé, puis effacé de cet ordinateur ; le résultat est gardé dans l'espace. La liste des profils livrés avec OrcaSlicer est envoyée, pas vos profils personnels.", { 0: st.workspace })}</span>
          <strong>{tr("Un calcul occupe cet ordinateur quelques minutes. Rien n'est envoyé à une imprimante, et aucun programme ne peut être lancé depuis le cloud.")}</strong></div>}
        onConfirm={() => allow("computing", true)} />}
      {ask === "library" && <Confirm title={tr("Autoriser la copie de la bibliothèque")} confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("Les administrateurs de « {0} » pourront copier dans l'espace les modèles 3D de cet ordinateur, les photos de vos impressions et ce que l'assistant a retenu. Rien n'est effacé ni modifié ici. La date et le lieu inscrits dans les photos ne partent pas.", { 0: st.workspace })}</span>
          <strong>{tr("Les membres de l'espace verront ces modèles, ces photos et ces notes. Relisez les notes dans Assistant › Mémoire technique avant de les partager.")}</strong></div>}
        onConfirm={() => allow("library", true)} />}
      {ask === "assistant" && <Confirm title={tr("Prêter les modèles d'IA")} confirmLabel={tr("Autoriser")} onClose={() => setAsk(null)}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("L'assistant de « {0} » pourra poser les questions de ses membres aux modèles installés chez vous : ceux des serveurs compatibles activés dans Paramètres › IA (Ollama, LM Studio…). Vos comptes Anthropic et OpenAI ne servent jamais à cela.", { 0: st.workspace })}</span>
          <strong>{tr("Une réponse peut occuper cet ordinateur plusieurs minutes. Les questions arrivent ici : PRINT OS ne les y garde pas, mais votre serveur de modèles peut tenir son propre journal.")}</strong></div>}
        onConfirm={() => allow("assistant", true)} />}
      {ask === "unpair" && <Confirm title={tr("Dissocier cet ordinateur")} danger confirmLabel={tr("Dissocier")} onClose={() => setAsk(null)}
        text={tr("Plus rien n'est envoyé au cloud. Vos données ici ne changent pas ; celles déjà envoyées restent dans l'espace. Révoquez aussi ce Bridge dans PRINT OS Cloud.")}
        onConfirm={() => run(async () => setSt(await del("/bridge")), tr("Ordinateur dissocié"))} />}
    </Card>
  );
}
