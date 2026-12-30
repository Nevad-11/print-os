// People of the workspace and pending invitations.
import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { can } from "../lib/features";
import { tr } from "../lib/i18n";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, ErrorBox, Field, Loading, May, Modal, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { account } from "../lib/api";
import { Prove } from "./Protection";
import { useSession } from "./session";

export const ROLE: Record<string, string> = { admin: tr("Administration"), operator: tr("Atelier"), viewer: tr("Lecture seule") };
const ROLE_TEXT: Record<string, string> = {
  admin: tr("Tout, y compris les imprimantes, les Bridges et les membres."),
  operator: tr("Stocks, impressions, entretien, caméras et timelapses, assistant, et pause ou arrêt des machines."),
  viewer: tr("Consulte sans rien modifier, sans voir les caméras ni les timelapses, et sans l'assistant."),
};

export default function Members() {
  const { me, space, reload: again } = useSession();
  const [asking, setAsking] = useState(false);
  const org = me.organizations.find((o) => o.id === space.organization.id);
  const { data, error, loading, reload } = useLoad(() => get("/cloud/members"));
  const [inviting, setInviting] = useState(false);
  const [removing, setRemoving] = useState<any>(null);
  const { busy, run } = useAsync();
  const manage = can("members.manage");
  if (loading && !data) return <Loading />;
  return (
    <>
      <div className="page-head"><h1>{tr("Membres")}</h1><span className="spacer" />
        <May do="members.manage"><button className="btn primary" onClick={() => setInviting(true)}><Icon name="plus" />{tr("Inviter")}</button></May></div>
      <ErrorBox error={error} />
      <Card pad={false}>
        {data?.members.map((m: any) => {
          const owner = m.organization_role && m.organization_role !== "member" && m.organization_role !== "billing";
          const self = m.id === me.user.id;
          return (
            <div key={m.id} className="list-item">
              <div style={{ flex: 1, minWidth: 0 }}><strong className="truncate">{m.name}{self && <span className="faint"> {tr("(vous)")}</span>}</strong>{m.email && <div className="faint small truncate">{m.email}</div>}</div>
              {m.second_factor === false && (org?.factor_required ? <Badge tone="warn">{tr("Accès fermé : sans double authentification")}</Badge> : org?.permissions.includes("organization.security") && <Badge>{tr("Sans double authentification")}</Badge>)}
              {manage && !owner && !self
                ? <select aria-label={tr("Rôle de {0}", { 0: m.name })} style={{ width: "auto" }} disabled={busy} value={m.role} onChange={(e) => run(async () => { await patch(`/cloud/members/${m.id}`, { role: e.target.value }); reload(); }, tr("Rôle changé"))}>
                  {Object.entries(ROLE).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
                : <Badge>{owner ? tr("Responsable") : ROLE[m.role]}</Badge>}
              {!owner && (manage || self) && <button className="btn ghost icon sm" aria-label={self ? tr("Quitter l'espace") : tr("Retirer {0}", { 0: m.name })} onClick={() => setRemoving({ ...m, self })}><Icon name="x" size={14} /></button>}
            </div>
          );
        })}
      </Card>
      {data?.invitations.length > 0 && <div style={{ marginTop: 16 }}><Card title={tr("Invitations en attente")} pad={false}>
        {data.invitations.map((i: any) => (
          <div key={i.id} className="list-item"><div style={{ flex: 1, minWidth: 0 }}><span className="truncate">{i.email}</span></div><Badge>{ROLE[i.role]}</Badge>
            <button className="btn ghost sm" disabled={busy} onClick={() => run(async () => { await del(`/cloud/invitations/${i.id}`); reload(); }, tr("Invitation annulée"))}>{tr("Annuler")}</button></div>
        ))}
      </Card></div>}
      {org?.permissions.includes("organization.security") && (me.user.second_factor.available || org.factor_required) && <div style={{ marginTop: 16 }}>
        <Card title={tr("Double authentification obligatoire")} actions={org.factor_required ? <Badge tone="ok">{tr("Activée")}</Badge> : <Badge>{tr("Désactivée")}</Badge>}>
          <div className="stack" style={{ gap: 14 }}>
            <div className="muted small">{tr("Chaque membre de « {0} » doit avoir un code de son téléphone en plus de son mot de passe. Sans ce code, les espaces de l'organisation lui restent fermés jusqu'à ce qu'il l'active.", { 0: org.name })}</div>
            <div className="row wrap">{me.user.second_factor.on || org.factor_required
              ? <button className="btn" onClick={() => setAsking(true)}>{org.factor_required ? tr("Ne plus l'exiger…") : tr("L'exiger…")}</button>
              : <><button className="btn" onClick={() => go("settings/account")}>{tr("Activer la mienne")}</button><span className="faint small">{tr("Il faut d'abord protéger votre propre compte.")}</span></>}</div>
          </div>
        </Card></div>}
      {asking && org && <Prove title={tr("Double authentification obligatoire")} button={org.factor_required ? tr("Ne plus l'exiger") : tr("L'exiger")} onClose={() => setAsking(false)}
        text={org.factor_required ? tr("Le mot de passe suffira de nouveau aux membres qui n'ont pas activé la leur.") : tr("Les membres qui ne l'ont pas encore activée perdent l'accès tout de suite, le temps de le faire. Un e-mail les prévient.")}
        onConfirm={async (proof) => { await account(`/organizations/${org.id}/second-factor`, { method: "PUT", body: { required: !org.factor_required, ...proof } }); setAsking(false); toast("success", tr("Enregistré")); reload(); await again(); }} />}
      {inviting && <Invite onClose={() => { setInviting(false); reload(); }} />}
      {removing && <Confirm title={removing.self ? tr("Quitter l'espace") : tr("Retirer {0}", { 0: removing.name })} danger confirmLabel={removing.self ? tr("Quitter") : tr("Retirer")}
        text={removing.self ? tr("Vous n'aurez plus accès à cet espace. Vos conversations avec l'assistant y seront supprimées.") : tr("Cette personne perd tout de suite l'accès à cet espace. Ses conversations avec l'assistant sont supprimées ; le reste de son travail est conservé.")}
        onConfirm={async () => { await del(`/cloud/members/${removing.id}`); if (removing.self) window.location.reload(); else reload(); }} onClose={() => setRemoving(null)} />}
    </>
  );
}

function Invite({ onClose }: { onClose: () => void }) {
  const [f, setF] = useState({ email: "", role: "operator" });
  const [link, setLink] = useState("");
  const { busy, run } = useAsync();
  return (
    <Modal title={tr("Inviter une personne")} onClose={onClose} footer={link ? <button className="btn primary" onClick={onClose}>{tr("Terminé")}</button> : <><button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !f.email.includes("@")} onClick={() => run(async () => { setLink((await post("/cloud/invitations", f)).link); })}>{tr("Envoyer l'invitation")}</button></>}>
      {link ? <div className="stack"><div>{tr("Invitation envoyée à {0}. Vous pouvez aussi transmettre ce lien, valable 7 jours et pour cette adresse seulement :", { 0: f.email })}</div>
        <div className="command"><code>{link}</code><button className="btn ghost sm" onClick={() => navigator.clipboard?.writeText(link).then(() => toast("success", tr("Copié")), () => toast("error", tr("Copie impossible")))}>{tr("Copier")}</button></div></div>
        : <div className="stack" style={{ gap: 14 }}>
          <Field label={tr("Adresse e-mail")}><input type="email" autoFocus value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label={tr("Rôle")} hint={ROLE_TEXT[f.role]}><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{Object.entries(ROLE).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        </div>}
    </Modal>
  );
}
