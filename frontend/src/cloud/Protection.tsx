// Second factor and e-mail address of the signed-in person.
import { useState } from "react";
import { account } from "../lib/api";
import { tr } from "../lib/i18n";
import { toast } from "../lib/store";
import { Badge, Card, Field, Modal, useAsync } from "../ui/kit";
import { QrCode } from "../ui/QrCode";
import { useSession } from "./session";

/** Of the authenticator application, or a recovery code. */
export const Code = ({ value, onChange, first, label = tr("Code à 6 chiffres") }: { value: string; onChange: (v: string) => void; first?: boolean; label?: string }) =>
  <Field label={label} hint={first ? undefined : tr("De votre application d'authentification, ou l'un de vos codes de secours.")}>
    <input className="mono" autoComplete="one-time-code" inputMode={first ? "numeric" : "text"} autoCapitalize="characters" spellCheck={false} required maxLength={40} autoFocus value={value} onChange={(e) => onChange(e.target.value)} /></Field>;

/** Asks for the password, and for a code when a second factor is on, before something that matters. */
export function Prove({ title, text, button, danger, onConfirm, onClose, children }: { title: string; text?: React.ReactNode; button: string; danger?: boolean; onConfirm: (proof: { password: string; code: string }) => Promise<unknown>; onClose: () => void; children?: React.ReactNode }) {
  const { me } = useSession();
  const [f, setF] = useState({ password: "", code: "" });
  const { busy, run } = useAsync();
  const second = me.user.second_factor.on;
  return (
    <Modal title={title} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className={`btn ${danger ? "danger" : "primary"}`} type="submit" form="prove" disabled={busy || !f.password || (second && !f.code.trim())}>{button}</button></>}>
      <form id="prove" className="stack" style={{ gap: 14 }} onSubmit={(e) => { e.preventDefault(); run(() => onConfirm(f)); }}>
        {text && <div>{text}</div>}
        {children}
        <input type="email" autoComplete="username" value={me.user.email} readOnly hidden />
        <Field label={tr("Mot de passe actuel")}><input type="password" autoComplete="current-password" required autoFocus={!children} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
        {second && <Field label={tr("Code à 6 chiffres ou code de secours")}><input className="mono" autoComplete="one-time-code" required maxLength={40} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>}
      </form>
    </Modal>
  );
}

export function ChangeEmail({ onClose }: { onClose: () => void }) {
  const [email, setEmail] = useState("");
  return (
    <Prove title={tr("Changer d'adresse e-mail")} text={tr("Un lien part à la nouvelle adresse. Rien ne change tant qu'il n'est pas ouvert.")} button={tr("Envoyer le lien")} onClose={onClose}
      onConfirm={async (proof) => { await account("/me/email", { body: { email, ...proof } }); toast("success", tr("E-mail envoyé"), email); onClose(); }}>
      <Field label={tr("Nouvelle adresse")}><input type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
    </Prove>
  );
}

/** The button, and the steps behind it. */
export function TurnOn({ main }: { main?: boolean }) {
  const { reload } = useSession();
  const [asking, setAsking] = useState(false);
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [code, setCode] = useState("");
  const { busy, run } = useAsync();
  const close = () => { setAsking(false); setSetup(null); setCode(""); };
  return (
    <>
      <button className={`btn ${main ? "primary" : ""}`} style={main ? { justifyContent: "center" } : undefined} onClick={() => setAsking(true)}>{tr("Activer…")}</button>
      {asking && !setup && <Prove title={tr("Activer la double authentification")} button={tr("Continuer")} onClose={close}
        onConfirm={async ({ password }) => setSetup(await account("/me/factor", { body: { password } }))} />}
      {setup && <Modal title={tr("Activer la double authentification")} onClose={close} footer={<><button className="btn" onClick={close}>{tr("Annuler")}</button>
        <button className="btn primary" type="submit" form="first-code" disabled={busy || !code.trim()}>{tr("Activer")}</button></>}>
        <ol className="steps-list">
          <li><div>{tr("Ouvrez une application d'authentification sur votre téléphone (celle de votre gestionnaire de mots de passe convient).")}</div></li>
          <li><div className="stack" style={{ gap: 10 }}><div>{tr("Scannez ce code, ou recopiez la clé.")}</div><QrCode text={setup.uri} size={184} /><code className="secret">{setup.secret.match(/.{1,4}/g)!.join(" ")}</code></div></li>
          <li><form id="first-code" onSubmit={(e) => { e.preventDefault(); run(async () => { const r = await account("/me/factor/confirm", { body: { code } }); close(); setCodes(r.codes); }); }}>
            <Code first label={tr("Entrez le code affiché")} value={code} onChange={setCode} /></form></li>
        </ol>
      </Modal>}
      {codes && <Recovery codes={codes} onClose={() => { setCodes(null); reload(); }} />}
    </>
  );
}

export function SecondFactor() {
  const { me, reload } = useSession();
  const { on, codes: left } = me.user.second_factor;
  const [ask, setAsk] = useState<"" | "off" | "codes">("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const close = () => setAsk("");
  const asked = me.organizations.filter((o) => o.factor_required);
  return (
    <Card title={tr("Double authentification")} actions={on ? <Badge tone="ok">{tr("Activée")}</Badge> : <Badge>{tr("Désactivée")}</Badge>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="muted small">{on ? tr("Un code de votre téléphone est demandé à chaque connexion.") : tr("En plus du mot de passe, un code de votre téléphone. Même avec votre mot de passe, personne d'autre n'entre.")}</div>
        {on && left < 4 && <div className="callout warn">{left ? tr("Il vous reste {0} code(s) de secours.", { 0: left }) : tr("Vous n'avez plus de code de secours : sans votre téléphone, vous ne pourriez plus entrer.")}</div>}
        <div className="row wrap">{on ? <><button className="btn" onClick={() => setAsk("codes")}>{tr("Nouveaux codes de secours…")}</button><button className="btn" onClick={() => setAsk("off")}>{tr("Désactiver…")}</button></>
          : <TurnOn />}</div>
      </div>
      {ask === "codes" && <Prove title={tr("Nouveaux codes de secours")} text={tr("Les anciens ne serviront plus.")} button={tr("Créer les codes")} onClose={close}
        onConfirm={async (proof) => { const r = await account("/me/factor/codes", { body: proof }); close(); setCodes(r.codes); }} />}
      {ask === "off" && <Prove title={tr("Désactiver la double authentification")} text={<>{tr("Votre mot de passe suffira de nouveau pour entrer.")}{asked.length > 0 && <div className="callout warn" style={{ marginTop: 10 }}>{tr("« {0} » la demande : ses espaces vous seront fermés jusqu'à ce que vous la réactiviez.", { 0: asked.map((o) => o.name).join(", ") })}</div>}</>} button={tr("Désactiver")} danger onClose={close}
        onConfirm={async (proof) => { await account("/me/factor/delete", { body: proof }); close(); await reload(); toast("success", tr("Double authentification désactivée")); }} />}
      {codes && <Recovery codes={codes} onClose={() => { setCodes(null); reload(); }} />}
    </Card>
  );
}

/** Shown once: only their hashes are kept. */
function Recovery({ codes, onClose }: { codes: string[]; onClose: () => void }) {
  const text = codes.join("\n") + "\n";
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = "printos-codes-de-secours.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <Modal title={tr("Vos codes de secours")} footer={<><button className="btn" onClick={() => navigator.clipboard?.writeText(text).then(() => toast("success", tr("Copié")), () => toast("error", tr("Copie impossible")))}>{tr("Copier")}</button>
      <button className="btn" onClick={save}>{tr("Télécharger")}</button><button className="btn primary" onClick={onClose}>{tr("Je les ai gardés")}</button></>}>
      <div className="stack" style={{ gap: 14 }}>
        <div>{tr("Sans votre téléphone, chacun ouvre votre compte une fois. Gardez-les ailleurs que sur ce téléphone : ils ne seront plus affichés.")}</div>
        <ul className="recovery">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      </div>
    </Modal>
  );
}
