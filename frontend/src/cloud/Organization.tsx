// What the owner of an organisation decides: its name, who owns and pays with them, and what is asked of every member.
import { useState } from "react";
import { account } from "../lib/api";
import { tr } from "../lib/i18n";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Icon } from "../ui/Icon";
import { Badge, Card, ErrorBox, Field, Modal, useAsync } from "../ui/kit";
import { Prove } from "./Protection";
import { useSession, type Organization } from "./session";

type Role = "owner" | "admin" | "billing" | "member";
interface Person { id: string; name: string; email: string; role: Role; workspaces: number }

const ROLES: [Role, string, string][] = [
  ["owner", tr("Propriétaire"), tr("Tout : les espaces, l'abonnement, les rôles et la sécurité. Peut aussi vous retirer.")],
  ["admin", tr("Administration de tous les espaces"), tr("Tous les espaces, présents et à venir, sans l'abonnement ni les rôles de l'organisation.")],
  ["billing", tr("Facturation"), tr("L'abonnement et les factures. Ses espaces restent ceux où cette personne est membre.")],
  ["member", tr("Membre"), tr("Seulement les espaces où cette personne est membre.")],
];
const label = (r: Role) => ROLES.find(([k]) => k === r)![1];

export function Ownership({ org, onChange }: { org: Organization; onChange: () => void }) {
  const { me, reload: again } = useSession();
  const { data, error, reload } = useLoad(() => account<Person[]>(`/organizations/${org.id}/members`), [org.id], false);
  const [changing, setChanging] = useState<{ p: Person; role: Role } | null>(null);
  const [removing, setRemoving] = useState<Person | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [asking, setAsking] = useState(false);
  const owners = data?.filter((p) => p.role === "owner").length || 0;
  const done = async (self: boolean) => { if (self) return window.location.reload(); toast("success", tr("Enregistré")); reload(); onChange(); await again(); };
  const text = changing && ROLES.find(([k]) => k === changing.role)![2];
  return (
    <div className="stack" style={{ gap: 16, marginTop: 16 }}>
      <ErrorBox error={error} />
      <Card title={tr("Organisation « {0} »", { 0: org.name })} pad={false} actions={<button className="btn ghost sm" onClick={() => setRenaming(true)}>{tr("Renommer…")}</button>}>
        {data?.map((p) => {
          const last = p.role === "owner" && owners < 2, self = p.id === me.user.id;
          return (
            <div key={p.id} className="list-item">
              <div style={{ flex: 1, minWidth: 0 }}><strong className="truncate">{p.name}{self && <span className="faint"> {tr("(vous)")}</span>}</strong><div className="faint small truncate">{p.email}</div></div>
              {last ? <Badge>{label(p.role)}</Badge>
                : <select aria-label={tr("Rôle de {0} dans l'organisation", { 0: p.name })} style={{ width: "auto" }} value={p.role} onChange={(e) => setChanging({ p, role: e.target.value as Role })}>
                  {ROLES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>}
              {!last && <button className="btn ghost icon sm" aria-label={tr("Retirer {0} de l'organisation", { 0: p.name })} onClick={() => setRemoving(p)}><Icon name="x" size={14} /></button>}
            </div>
          );
        })}
        {owners === 1 && <div className="list-item faint small">{tr("Un second propriétaire évite de tout perdre si le premier compte n'est plus accessible.")}</div>}
      </Card>

      {(me.user.second_factor.available || org.factor_required) && <Card title={tr("Double authentification obligatoire")} actions={org.factor_required ? <Badge tone="ok">{tr("Activée")}</Badge> : <Badge>{tr("Désactivée")}</Badge>}>
        <div className="stack" style={{ gap: 14 }}>
          <div className="muted small">{tr("Chaque membre de « {0} » doit avoir un code de son téléphone en plus de son mot de passe. Sans ce code, les espaces de l'organisation lui restent fermés jusqu'à ce qu'il l'active.", { 0: org.name })}</div>
          <div className="row wrap">{me.user.second_factor.on || org.factor_required
            ? <button className="btn" onClick={() => setAsking(true)}>{org.factor_required ? tr("Ne plus l'exiger…") : tr("L'exiger…")}</button>
            : <><button className="btn" onClick={() => go("settings/account")}>{tr("Activer la mienne")}</button><span className="faint small">{tr("Il faut d'abord protéger votre propre compte.")}</span></>}</div>
        </div>
      </Card>}

      {changing && <Prove title={`${changing.p.name} : ${label(changing.role)}`} button={tr("Changer le rôle")} danger={changing.role === "owner"} onClose={() => setChanging(null)}
        text={<>{text}{["owner", "admin"].includes(changing.p.role) && ["billing", "member"].includes(changing.role) && <p>{tr("Les espaces qui ne lui donnaient pas de rôle passent pour cette personne en lecture seule.")}</p>}</>}
        onConfirm={async (proof) => { await account(`/organizations/${org.id}/members/${changing.p.id}`, { method: "PATCH", body: { role: changing.role, ...proof } }); setChanging(null); await done(changing.p.id === me.user.id); }} />}
      {removing && <Prove title={tr("Retirer {0} de l'organisation", { 0: removing.name })} button={tr("Retirer")} danger onClose={() => setRemoving(null)}
        text={tr("L'accès à tous les espaces de « {0} » s'arrête tout de suite. Les conversations de cette personne avec l'assistant sont supprimées ; le reste de son travail est conservé.", { 0: org.name })}
        onConfirm={async (proof) => { await account(`/organizations/${org.id}/members/${removing.id}/remove`, { body: proof }); setRemoving(null); await done(removing.id === me.user.id); }} />}
      {renaming && <Rename org={org} onClose={() => setRenaming(false)} />}
      {asking && <Prove title={tr("Double authentification obligatoire")} button={org.factor_required ? tr("Ne plus l'exiger") : tr("L'exiger")} onClose={() => setAsking(false)}
        text={org.factor_required ? tr("Le mot de passe suffira de nouveau aux membres qui n'ont pas activé la leur.") : tr("Les membres qui ne l'ont pas encore activée perdent l'accès tout de suite, le temps de le faire. Un e-mail les prévient.")}
        onConfirm={async (proof) => { await account(`/organizations/${org.id}/second-factor`, { method: "PUT", body: { required: !org.factor_required, ...proof } }); setAsking(false); await done(false); }} />}
    </div>
  );
}

function Rename({ org, onClose }: { org: Organization; onClose: () => void }) {
  const { reload } = useSession();
  const [name, setName] = useState(org.name);
  const { busy, run } = useAsync();
  const save = () => run(async () => { await account(`/organizations/${org.id}`, { method: "PATCH", body: { name: name.trim() } }); onClose(); await reload(); }, tr("Enregistré"));
  return (
    <Modal title={tr("Renommer l'organisation")} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" type="submit" form="rename" disabled={busy || !name.trim()}>{tr("Enregistrer")}</button></>}>
      <form id="rename" onSubmit={(e) => { e.preventDefault(); save(); }}><Field label={tr("Nom")}><input required maxLength={120} autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field></form>
    </Modal>
  );
}
