// Everything before a workspace is open: sign in, sign up, links received by e-mail, first workspace.
import { useEffect, useState } from "react";
import { account } from "../lib/api";
import { tr } from "../lib/i18n";
import { go, useRoute } from "../lib/router";
import { toast } from "../lib/store";
import { Card, Empty, Field, useAsync } from "../ui/kit";
import { Brand } from "../ui/Shell";
import { openPortal, payer } from "./Billing";
import { ContractLinks } from "./Contract";
import { Code, TurnOn } from "./Protection";
import { openSpace, timezone, usePublicConfig, useSession, type Me, type PublicConfig, type Space } from "./session";

export function Gate({ title, text, children, foot }: { title: string; text?: React.ReactNode; children: React.ReactNode; foot?: React.ReactNode }) {
  return (
    <div className="gate">
      <div className="gate-box">
        <a className="brand" href="#/welcome"><Brand /></a>
        <Card><div className="stack" style={{ gap: 16 }}><div><h1>{title}</h1>{text && <div className="muted small">{text}</div>}</div>{children}</div></Card>
        {foot && <div className="gate-foot small">{foot}</div>}
      </div>
    </div>
  );
}

const LINKS: [keyof PublicConfig["links"], string][] = [["download", tr("Télécharger PRINT OS")], ["terms", tr("Conditions d'utilisation")], ["privacy", tr("Politique de confidentialité")], ["contact", tr("Nous écrire")]];

/** Those that whoever runs the service has given; nothing when there is none. */
export function PublicLinks({ only }: { only?: (keyof PublicConfig["links"])[] }) {
  const links = usePublicConfig()?.links || {};
  return <>{LINKS.filter(([k]) => links[k] && (!only || only.includes(k))).map(([k, label]) => <a key={k} href={links[k]} target="_blank" rel="noreferrer">{label}</a>)}</>;
}

export function Form({ onSubmit, label, disabled, children }: { onSubmit: () => Promise<unknown>; label: string; disabled?: boolean; children: React.ReactNode }) {
  const { busy, run } = useAsync();
  return (
    <form className="stack" style={{ gap: 14 }} onSubmit={(e) => { e.preventDefault(); run(onSubmit); }}>
      {children}
      <button className="btn primary" type="submit" disabled={busy || disabled} style={{ justifyContent: "center" }}>{busy && <span className="spinner" />}{label}</button>
    </form>
  );
}

export const Email = ({ value, onChange, fixed, label = tr("Adresse e-mail") }: { value: string; onChange: (v: string) => void; fixed?: boolean; label?: string }) =>
  <Field label={label}><input type="email" autoComplete="email" required readOnly={fixed} value={value} onChange={(e) => onChange(e.target.value)} /></Field>;
const Password = ({ value, onChange, fresh, min = 12 }: { value: string; onChange: (v: string) => void; fresh?: boolean; min?: number }) =>
  <Field label={fresh ? tr("Choisissez un mot de passe") : tr("Mot de passe")} hint={fresh ? tr("{0} caractères au moins. Une phrase est plus sûre et plus simple à retenir.", { 0: min }) : undefined}>
    <input type="password" autoComplete={fresh ? "new-password" : "current-password"} required minLength={fresh ? min : undefined} value={value} onChange={(e) => onChange(e.target.value)} /></Field>;

/** Signed out: which form to show follows the address (links of the e-mails point here too). */
export function SignedOut({ onDone }: { onDone: () => void }) {
  const route = useRoute();
  const page = route.path[0], token = route.query.get("token") || "";
  const cfg = usePublicConfig();
  const [f, setF] = useState({ email: "", password: "", name: "" });
  const [sent, setSent] = useState(false);
  const [code, setCode] = useState<string | null>(null);        // null: not asked for
  const [invitation, setInvitation] = useState<any>(null);
  const [asked, setAsked] = useState("");                        // the link whose invitation is known, or refused
  const set = (k: string) => (v: string) => setF((o) => ({ ...o, [k]: v }));
  useEffect(() => {
    if (!["invitation", "signup"].includes(page) || !token) return;
    account("/invitations/show", { body: { token } }).then((i) => { setInvitation(i); set("email")(i.email); }).catch((e) => toast("error", e.message)).finally(() => setAsked(token));
  }, [page, token]);
  const waiting = !!token && asked !== token;                    // an account made before would miss the workshop, or have another address
  const min = cfg?.password_min;
  const login = async () => {
    const r = await account("/auth/login", { body: { email: f.email, password: f.password, code: code || "" } });
    if (r.second_factor) setCode(""); else onDone();
  };
  const toLogin = <button type="button" onClick={() => { setSent(false); go(invitation?.workspace ? `invitation?token=${token}` : "login"); }}>{tr("Se connecter")}</button>;

  if (page === "reset" && token) return (
    <Gate title={tr("Nouveau mot de passe")} foot={toLogin}>
      <Form label={tr("Enregistrer")} onSubmit={async () => { await account("/auth/reset", { body: { token, password: f.password } }); toast("success", tr("Mot de passe changé. Connectez-vous.")); go("login"); }}>
        <Password fresh min={min} value={f.password} onChange={set("password")} />
      </Form>
    </Gate>
  );
  if (page === "forgot") return (
    <Gate title={tr("Mot de passe oublié")} text={sent ? undefined : tr("Nous vous envoyons un lien pour en choisir un nouveau.")} foot={toLogin}>
      {sent ? <div className="callout">{tr("Si un compte existe avec cette adresse, un e-mail vient de partir. Le lien est valable 30 minutes.")}</div>
        : <Form label={tr("Envoyer le lien")} onSubmit={async () => { await account("/auth/forgot", { body: { email: f.email } }); setSent(true); }}>
          <Email value={f.email} onChange={set("email")} />
        </Form>}
    </Gate>
  );
  if ((page === "verify" || page === "email") && token) return <Verify token={token} change={page === "email"} onDone={onDone} />;
  const mayJoin = cfg?.signup === "open" || (cfg?.signup === "invite" && !!invitation);
  if (page === "signup" && mayJoin) return (
    <Gate title={tr("Créer un compte")} text={invitation?.workspace && tr("Vous rejoindrez l'atelier « {0} ».", { 0: invitation.workspace })} foot={<>{tr("Déjà un compte ?")} {toLogin}</>}>
      <Form label={tr("Créer mon compte")} disabled={waiting} onSubmit={async () => {
        await account("/auth/signup", { body: { ...f, invitation: token || null } });
        if (invitation?.workspace) openSpace((await account("/invitations/accept", { body: { token } })).workspace_id);
        else onDone();
      }}>
        <Field label={tr("Nom")}><input autoComplete="name" required maxLength={120} value={f.name} onChange={(e) => set("name")(e.target.value)} autoFocus /></Field>
        <Email value={f.email} onChange={set("email")} fixed={waiting || !!invitation} />
        <Password fresh min={min} value={f.password} onChange={set("password")} />
        {cfg?.links.terms && <div className="muted small">{tr("En créant votre compte, vous acceptez les conditions du service.")}</div>}
        <div className="gate-links small"><PublicLinks only={["terms", "privacy"]} /></div>
      </Form>
    </Gate>
  );
  if (code !== null) return (
    <Gate title={tr("Double authentification")} text={f.email} foot={<button type="button" onClick={() => { setCode(null); set("password")(""); }}>{tr("Changer de compte")}</button>}>
      <Form label={tr("Se connecter")} onSubmit={login}><Code value={code} onChange={setCode} /></Form>
    </Gate>
  );
  return (
    <Gate title={invitation?.workspace ? tr("Rejoindre « {0} »", { 0: invitation.workspace }) : tr("Connexion")}
      text={invitation?.workspace && tr("Connectez-vous ou créez un compte avec {0} pour accepter l'invitation.", { 0: invitation.email })}
      foot={mayJoin && <>{tr("Pas encore de compte ?")} <button type="button" onClick={() => go(token ? `signup?token=${token}` : "signup")}>{tr("Créer un compte")}</button></>}>
      <Form label={tr("Se connecter")} onSubmit={login}>
        <Email value={f.email} onChange={set("email")} />
        <Password value={f.password} onChange={set("password")} />
        <a className="small" href="#/forgot">{tr("Mot de passe oublié ?")}</a>
        <div className="gate-links small"><ContractLinks /></div>
      </Form>
    </Gate>
  );
}

/** The address given at sign-up, or the new one of an account that changes. */
export function Verify({ token, change, onDone }: { token: string; change?: boolean; onDone: () => void }) {
  const [state, setState] = useState<string>("");
  useEffect(() => {
    account(change ? "/auth/email" : "/auth/verify", { body: { token } }).then(() => setState("ok")).catch((e) => setState(e.message));
  }, [token]);
  if (!state) return <Gate title={tr("Vérification de l'adresse…")}><span className="spinner" /></Gate>;
  return (
    <Gate title={state === "ok" ? tr("Adresse confirmée") : tr("Lien non valable")} text={state === "ok" ? undefined : state}>
      <button className="btn primary" style={{ justifyContent: "center" }} onClick={() => { go("dashboard"); onDone(); }}>{tr("Continuer")}</button>
    </Gate>
  );
}

/** The organisation asks for a second factor that this person does not have yet: nothing of its workspaces opens before. */
export function Locked({ space, onSignOut }: { space: Space; onSignOut: () => void }) {
  const { me } = useSession();
  const open = me.workspaces.filter((w) => !w.locked);
  return (
    <Gate title={tr("Un code en plus du mot de passe")} text={tr("« {0} » demande la double authentification à tous ses membres. Activez-la pour ouvrir « {1} » : il faut un téléphone et deux minutes.", { 0: space.organization.name, 1: space.name })}
      foot={<button type="button" onClick={onSignOut}>{tr("Se déconnecter")}</button>}>
      <TurnOn main />
      {open.length > 0 && <div className="gate-links small">{open.map((w) => <a key={w.id} href="#/dashboard" onClick={(e) => { e.preventDefault(); openSpace(w.id); }}>{tr("Ouvrir « {0} »", { 0: w.name })}</a>)}</div>}
    </Gate>
  );
}

/** From an e-mail of an automation: no more of them, signed in or not. */
export function Refuse({ token, onDone }: { token: string; onDone: () => void }) {
  const [space, setSpace] = useState<string | null>(null);
  if (space !== null) return (
    <Gate title={tr("C'est noté")} text={tr("Vous ne recevrez plus les e-mails de « {0} ». Pour les recevoir de nouveau : Paramètres › Espace.", { 0: space })}>
      <button className="btn" style={{ justifyContent: "center" }} onClick={() => { go("dashboard"); onDone(); }}>{tr("Ouvrir PRINT OS")}</button>
    </Gate>
  );
  return (
    <Gate title={tr("Ne plus recevoir ces e-mails")} text={tr("Ceux que les automatisations de cet espace vous envoient. Vos notifications et votre accès ne changent pas.")}>
      <Form label={tr("Ne plus les recevoir")} onSubmit={async () => setSpace((await account(`/emails/refuse/${encodeURIComponent(token)}`, { method: "POST" })).workspace)}>{null}</Form>
    </Gate>
  );
}

/** From the message sent to the former address of an account: it was not its owner who changed it. */
export function Restore({ token }: { token: string }) {
  return (
    <Gate title={tr("Récupérer mon compte")} text={tr("Votre compte reprend cette adresse, toutes les sessions se ferment et vous choisissez un nouveau mot de passe.")}>
      <Form label={tr("Récupérer mon compte")} onSubmit={async () => {
        const r = await account("/auth/restore", { body: { token } });
        history.replaceState(null, "", `/#/reset?token=${encodeURIComponent(r.reset)}`);
        window.location.reload();                       // nothing of an open session stays on the page
      }}>{null}</Form>
    </Gate>
  );
}

/** Signed in, with an invitation link. */
export function Invitation({ token, me, onSignOut }: { token: string; me: Me; onSignOut: () => void }) {
  const [i, setI] = useState<any>(null);
  const [error, setError] = useState("");
  const { busy, run } = useAsync();
  useEffect(() => { account("/invitations/show", { body: { token } }).then(setI).catch((e) => setError(e.message)); }, [token]);
  if (error) return <Gate title={tr("Lien non valable")} text={error}><button className="btn" style={{ justifyContent: "center" }} onClick={() => go("dashboard")}>{tr("Continuer")}</button></Gate>;
  if (!i) return <Gate title={tr("Invitation")}><span className="spinner" /></Gate>;
  const mine = i.email.toLowerCase() === me.user.email.toLowerCase();
  return (
    <Gate title={tr("Rejoindre « {0} »", { 0: i.workspace })} text={mine ? i.organization : tr("Cette invitation est destinée à {0}. Vous êtes connecté avec {1}.", { 0: i.email, 1: me.user.email })}>
      {mine ? <button className="btn primary" style={{ justifyContent: "center" }} disabled={busy}
        onClick={() => run(async () => { const r = await account("/invitations/accept", { body: { token } }); openSpace(r.workspace_id); })}>{tr("Accepter l'invitation")}</button>
        : <button className="btn" style={{ justifyContent: "center" }} onClick={onSignOut}>{tr("Changer de compte")}</button>}
    </Gate>
  );
}

/** Creates a workspace: the first one right after signing up, others from the workspace menu. */
export function NewSpace({ me, onCancel, onSignOut }: { me: Me; onCancel?: () => void; onSignOut: () => void }) {
  const mine = me.organizations.filter((o) => o.permissions.includes("organization.workspaces"));
  const [name, setName] = useState("");
  const [org, setOrg] = useState(mine[0]?.id || "new");
  const [orgName, setOrgName] = useState("");
  // without any workspace, the subscription would have no page left to be cancelled from
  const pays = me.workspaces.length ? undefined : me.organizations.find((o) => o.subscription && payer(me, o.id));
  const { busy, run } = useAsync();
  const foot = <>{pays && <><button type="button" disabled={busy} onClick={() => run(() => openPortal(pays.id))}>{tr("Gérer l'abonnement")}</button> · </>}
    <button type="button" onClick={onCancel || onSignOut}>{onCancel ? tr("Annuler") : tr("Se déconnecter")}</button></>;
  return (
    <Gate title={me.workspaces.length ? tr("Nouvel espace") : tr("Créez votre espace")} text={tr("Un espace correspond à un atelier : ses imprimantes, ses stocks, ses impressions et ses membres.")} foot={foot}>
      <Form label={tr("Créer l'espace")} disabled={!name.trim() || (org === "new" && !orgName.trim())} onSubmit={async () => {
        const owner = org === "new" ? (await account("/organizations", { body: { name: orgName.trim() } })).id : org;
        const w = await account("/workspaces", { body: { organization_id: owner, name: name.trim(), timezone: timezone() } });
        openSpace(w.id);
      }}>
        <Field label={tr("Nom de l'espace")}><input required maxLength={120} autoFocus placeholder={tr("ex. Atelier, Garage, FabLab")} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label={tr("Pour")} hint={tr("L'abonnement et les limites sont ceux de l'organisation.")}>
          <select value={org} onChange={(e) => setOrg(e.target.value)}>
            {mine.map((o) => <option key={o.id} value={o.id}>{o.kind === "personal" ? tr("Moi ({0})", { 0: o.name }) : o.name}</option>)}
            <option value="new">{tr("Une nouvelle organisation professionnelle…")}</option>
          </select></Field>
        {org === "new" && <Field label={tr("Nom de l'organisation")}><input required maxLength={120} value={orgName} onChange={(e) => setOrgName(e.target.value)} /></Field>}
      </Form>
    </Gate>
  );
}

export const Lost = ({ message }: { message: string }) => (
  <Gate title={tr("Connexion impossible")}><Empty icon="wifi" title={message} action={<button className="btn" onClick={() => window.location.reload()}>{tr("Réessayer")}</button>} /></Gate>
);
