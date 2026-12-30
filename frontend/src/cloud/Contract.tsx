// Ending a paid contract in three steps, signed in or not: who and which one, a summary that can be changed, the acknowledgement.
// The words of the buttons are those that the law asks for (docs/saas/billing.md): do not reword them.
import { useEffect, useState } from "react";
import { account } from "../lib/api";
import { date, dateTime, money } from "../lib/format";
import { tr } from "../lib/i18n";
import { go } from "../lib/router";
import { Email, Form, Gate } from "./Gate";
import { usePublicConfig } from "./session";
import { Field } from "../ui/kit";

export type Kind = "termination" | "withdrawal";
export const CONTRACT_PAGES: Record<string, Kind> = { "contract-end": "termination", "contract-withdrawal": "withdrawal" };
const pageOf = (k: Kind) => (k === "termination" ? "contract-end" : "contract-withdrawal");

interface Running { organization: { id: string; name: string }; reference: string; plan: string; started_at: string | null; ends_at: string; terminated: boolean; withdraw_until: string | null; asked: Kind[] }
interface Shown { name: string; email: string; contracts: Running[] }
interface Receipt { id: string; asked_at: string; ends_at: string; done: boolean; email: string; refunded: number | null; currency: string | null }

const seconds = (iso: string) => new Date(iso).getTime() / 1000;
const day = (iso: string) => date(seconds(iso));

/** Within reach of everybody, on every page seen before signing in; nothing where nothing is sold. */
export function ContractLinks() {
  return usePublicConfig()?.billing ? <><a href="#/contract-end">{tr("Résilier votre contrat")}</a><a href="#/contract-withdrawal">{tr("Renoncer au contrat ici")}</a></> : null;
}

export function Contract({ kind, token, signedIn }: { kind: Kind; token: string; signedIn: boolean }) {
  const cfg = usePublicConfig();
  const [data, setData] = useState<Shown | null>(null);
  const [error, setError] = useState("");
  const [chosen, setChosen] = useState(0);
  const [f, setF] = useState({ name: "", email: "" });
  const [step, setStep] = useState<"fill" | "check">("fill");
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const known = signedIn || !!token, leaving = kind === "termination";
  useEffect(() => {
    setStep("fill"); setReceipt(null); setChosen(0); setError("");
    if (!known || !cfg?.billing) return;
    account<Shown>("/contracts/show", { body: { token: token || null } })
      .then((d) => { setData(d); setF({ name: d.name, email: d.email }); }).catch((e) => setError(e.message));
  }, [kind, token, known, cfg?.billing]);

  const title = leaving ? tr("Résilier votre contrat") : tr("Renoncer au contrat ici");
  const other = leaving ? <a href={`#/${pageOf("withdrawal")}${token && `?token=${token}`}`}>{tr("Contrat récent ? Renoncer au contrat ici")}</a>
    : <a href={`#/${pageOf("termination")}${token && `?token=${token}`}`}>{tr("Résilier votre contrat")}</a>;
  const home = signedIn && <button type="button" onClick={() => go("settings/billing")}>{tr("Retour à l'abonnement")}</button>;
  const foot = <span className="gate-links" style={{ justifyContent: "center" }}>{other}{home}</span>;

  if (!cfg) return <Gate title={title}><span className="spinner" /></Gate>;
  if (!cfg.billing) return <Gate title={title} text={tr("Rien n'est vendu sur ce service : il n'y a pas de contrat à résilier.")}>{null}</Gate>;
  if (error) return <Gate title={title} text={error}><button className="btn primary" style={{ justifyContent: "center" }} onClick={() => { go(pageOf(kind)); if (signedIn) window.location.reload(); }}>{tr("Recommencer")}</button></Gate>;
  if (!known) return <AskLink kind={kind} title={title} other={other} />;
  if (!data) return <Gate title={title}><span className="spinner" /></Gate>;

  const open = data.contracts.filter((c) => (leaving ? !c.terminated : !!c.withdraw_until) && !c.asked.includes(kind));
  const c = open[Math.min(chosen, open.length - 1)];
  if (receipt) return (
    <Gate title={leaving ? tr("Résiliation enregistrée") : tr("Rétractation enregistrée")} foot={home}>
      <dl className="contract">
        <dt>{tr("Numéro de la demande")}</dt><dd>{receipt.id}</dd>
        <dt>{tr("Demande reçue le")}</dt><dd>{dateTime(seconds(receipt.asked_at))}</dd>
        <dt>{tr("Fin du contrat")}</dt><dd>{day(receipt.ends_at)}</dd>
        {receipt.refunded != null && <><dt>{tr("Remboursement")}</dt><dd>{receipt.refunded ? money(receipt.refunded, receipt.currency!) : tr("Rien n'avait été payé")}</dd></>}
      </dl>
      {!receipt.done && <div className="callout warn">{tr("Votre demande compte dès maintenant. Stripe ne répond pas encore : nous la lui transmettrons, sans rien à faire de votre part.")}</div>}
      <div className="muted small">{tr("Un accusé de réception part vers {0}.", { 0: receipt.email })}</div>
      <button className="btn" style={{ justifyContent: "center" }} onClick={() => window.print()}>{tr("Imprimer")}</button>
    </Gate>
  );
  if (!c) return <Gate title={title} foot={foot}><Nothing kind={kind} contracts={data.contracts} /></Gate>;
  if (step === "fill") return (
    <Gate title={title} text={leaving ? tr("Vérifiez vos informations. Rien n'est envoyé avant l'étape suivante.") : tr("Vous changez d'avis : tout ce que vous avez payé vous est remboursé. Rien n'est envoyé avant l'étape suivante.")} foot={foot}>
      <Form label={tr("Continuer")} onSubmit={async () => setStep("check")}>
        <Field label={tr("Nom")}><input autoComplete="name" required maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label={tr("Contrat")}><select value={open.indexOf(c)} onChange={(e) => setChosen(Number(e.target.value))}>
          {open.map((o, i) => <option key={o.reference} value={i}>{`${o.plan} — ${o.organization.name}`}</option>)}</select></Field>
        <Email label={tr("E-mail pour l'accusé de réception")} value={f.email} onChange={(email) => setF({ ...f, email })} />
      </Form>
    </Gate>
  );
  return (
    <Gate title={leaving ? tr("Votre résiliation") : tr("Votre rétractation")} foot={<button type="button" onClick={() => setStep("fill")}>{tr("Modifier")}</button>}>
      <dl className="contract">
        <dt>{tr("Nom")}</dt><dd>{f.name}</dd>
        <dt>{tr("Contrat")}</dt><dd>{tr("Formule « {0} » de « {1} »", { 0: c.plan, 1: c.organization.name })}</dd>
        <dt>{tr("Référence")}</dt><dd>{c.reference}</dd>
        <dt>{tr("Fin du contrat")}</dt><dd>{leaving ? day(c.ends_at) : tr("Tout de suite")}</dd>
        <dt>{tr("Accusé de réception")}</dt><dd>{f.email}</dd>
      </dl>
      <div className="muted small">{leaving ? tr("La formule reste active jusqu'à cette date, puis rien n'est plus prélevé. Vos données restent.") : tr("Le remboursement part vers le moyen de paiement utilisé. La formule gratuite s'applique, vos données restent.")}</div>
      <Form label={leaving ? tr("Notifier la résiliation") : tr("Confirmer la rétractation")}
        onSubmit={async () => setReceipt(await account<Receipt>(`/contracts/${c.organization.id}/end`, { body: { kind, token: token || null, ...f } }))}>{null}</Form>
    </Gate>
  );
}

function Nothing({ kind, contracts }: { kind: Kind; contracts: Running[] }) {
  const asked = contracts.find((c) => c.asked.includes(kind)), ending = contracts.find((c) => c.terminated);
  return <div className="muted">{asked ? tr("Votre demande est déjà enregistrée. Un accusé de réception vous a été envoyé.")
    : kind === "termination" && ending ? tr("Ce contrat est déjà résilié : il prend fin le {0}.", { 0: day(ending.ends_at) })
      : kind === "withdrawal" && contracts.length ? tr("Le délai de rétractation est passé, ou ce contrat est celui d'une entreprise. Vous pouvez le résilier.")
        : tr("Aucun contrat payant en cours sur ce compte.")}</div>;
}

/** Not signed in: a lost password must keep nobody in a contract. */
function AskLink({ kind, title, other }: { kind: Kind; title: string; other: React.ReactNode }) {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  return (
    <Gate title={title} text={sent ? undefined : tr("Indiquez l'adresse de votre compte : un lien y arrive pour continuer, sans mot de passe.")} foot={<span className="gate-links" style={{ justifyContent: "center" }}>{other}</span>}>
      {sent ? <div className="callout">{tr("Si un contrat est en cours avec cette adresse, un e-mail vient de partir. Le lien est valable 1 heure.")}</div>
        : <><Form label={tr("Recevoir le lien")} onSubmit={async () => { await account("/contracts/link", { body: { email, kind } }); setSent(true); }}><Email value={email} onChange={setEmail} /></Form>
          <button className="btn" style={{ justifyContent: "center" }} onClick={() => go(`${pageOf(kind)}?login=1`)}>{tr("Se connecter")}</button></>}
    </Gate>
  );
}
