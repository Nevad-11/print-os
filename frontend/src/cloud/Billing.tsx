// The subscription of an organisation. Cards, invoices and cancellation are on Stripe's own pages: nothing of them passes here.
import { useEffect, useRef, useState } from "react";
import { account } from "../lib/api";
import { has } from "../lib/features";
import { bytes, date, money } from "../lib/format";
import { tr } from "../lib/i18n";
import { useRoute } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Empty, Loading, useAsync } from "../ui/kit";
import { useSession, type Me, type Organization, type Plan } from "./session";

interface Offer { price: string; plan: Plan; amount: number; currency: string; tax: "inclusive" | "exclusive" | "unspecified" | null; interval: "day" | "week" | "month" | "year"; every: number }
interface Subscription {
  test: boolean; plan: Plan; status: string | null; managed: boolean; granted: boolean; customer: boolean;
  /** The buyer may still change their mind and be refunded; null: no, or a business. */ withdraw_until: string | null;
  /** Asked for here, not yet done at Stripe. */ asked: ("termination" | "withdrawal")[];
  period_end: string | null; ends_at: string | null; offers: Offer[];
}

/** The organisation whose subscription this person may manage, if there is anything to sell here. */
export const payer = (me: Me, id: string): Organization | undefined =>
  me.billing ? me.organizations.find((o) => o.id === id && o.permissions.includes("organization.billing")) : undefined;
export const inTrouble = (o?: Organization) => o?.subscription === "past_due" || o?.subscription === "unpaid";

export async function openPortal(org: string) {
  window.location.assign((await account(`/organizations/${org}/billing/portal`, { method: "POST" })).url);
}

const day = (iso: string) => date(new Date(iso).getTime() / 1000);
const EVERY: Record<Offer["interval"], [string, (n: number) => string]> = {
  day: [tr("par jour"), (n) => tr("tous les {0} jours", { 0: n })], week: [tr("par semaine"), (n) => tr("toutes les {0} semaines", { 0: n })],
  month: [tr("par mois"), (n) => tr("tous les {0} mois", { 0: n })], year: [tr("par an"), (n) => tr("tous les {0} ans", { 0: n })],
};
const LIMIT: [keyof Plan["limits"], string][] = [["printers", tr("Imprimantes par espace")], ["bridges", tr("Bridges par espace")], ["storage_mb", tr("Fichiers par espace")],
  ["assistant_messages", tr("Messages à l'assistant par mois")], ["workspaces", tr("Espaces")], ["members", tr("Membres")]];

export function Billing({ org }: { org: Organization }) {
  const { reload } = useSession();
  const route = useRoute();
  const { data, loading, error, reload: again, set } = useBilling(org.id);
  const { busy, run } = useAsync();
  const [waiting, setWaiting] = useState(false);
  const asked = useRef(false);
  const paid = route.query.has("paid"), back = route.query.has("back");

  // back from Stripe: its message may still be on its way, so the state is asked for
  useEffect(() => {
    if ((!paid && !back) || asked.current) return;
    asked.current = true;
    history.replaceState(null, "", "#/settings/billing");
    let left = paid ? 10 : 1, timer = 0;
    const look = async () => {
      left -= 1;
      const s = await account<Subscription>(`/organizations/${org.id}/billing/refresh`, { method: "POST" }).catch((e) => { toast("error", tr("Échec"), e.message); return null; });
      if (s) set(s);
      if (!paid || s?.managed) {
        setWaiting(false);
        if (paid) toast("success", tr("Abonnement actif"), tr("Formule « {0} »", { 0: s!.plan.name }));
        await reload();
      } else if (left > 0) timer = window.setTimeout(look, 3000);
      else { setWaiting(false); toast("warning", tr("Paiement pas encore confirmé"), tr("La formule changera dès que Stripe l'aura confirmé.")); }
    };
    setWaiting(paid);
    look();
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (loading && !data) return <Loading />;
  if (!data) return <Card><Empty icon="wifi" title={error || tr("Indisponible")} action={<button className="btn" onClick={again}>{tr("Réessayer")}</button>} /></Card>;
  const plans = [...new Map(data.offers.map((o) => [o.plan.key, o.plan])).values()];
  const portal = () => run(() => openPortal(org.id));
  return (
    <div className="stack" style={{ gap: 16 }}>
      {data.test && <div className="callout warn">{tr("Mode test : Stripe simule les paiements, personne n'est débité.")}</div>}
      <Card title={tr("Abonnement de « {0} »", { 0: org.name })} actions={<State s={data} />}>
        <div className="stack" style={{ gap: 14 }}>
          <div className="plan-name">{data.plan.name}</div>
          {waiting && <div className="row"><span className="spinner" /><span>{tr("Paiement reçu par Stripe, activation en cours…")}</span></div>}
          <Explain s={data} />
          {(data.managed || data.customer) && <div className="row wrap">
            <button className={`btn ${data.managed ? "primary" : ""}`} disabled={busy} onClick={portal}>{data.managed ? tr("Gérer l'abonnement") : tr("Voir mes factures")}</button>
            <span className="faint small">{tr("Moyen de paiement, factures et changement de formule se gèrent sur les pages de Stripe.")}</span></div>}
          {data.managed && data.asked.length > 0 && <div className="callout warn">{tr("Votre demande est enregistrée et compte depuis ce moment. Elle sera transmise à Stripe dès qu'il répondra.")}</div>}
          {data.managed && <div className="gate-links small">
            {!data.ends_at && !data.asked.length && <a href="#/contract-end">{tr("Résilier votre contrat")}</a>}
            {data.withdraw_until && !data.asked.includes("withdrawal") && <span><a href="#/contract-withdrawal">{tr("Renoncer au contrat ici")}</a> <span className="muted">{tr("(remboursement intégral, jusqu'au {0})", { 0: day(data.withdraw_until) })}</span></span>}</div>}
        </div>
      </Card>
      {plans.length > 0 && !waiting && <div className="grid auto offers">{plans.map((p) => (
        <Card key={p.key} title={p.name}>
          <div className="stack" style={{ gap: 14 }}>
            <dl className="offer">{LIMIT.filter(([k]) => k !== "assistant_messages" || has("assistant")).map(([k, label]) => <div key={k}><dt>{label}</dt><dd className="num">{p.limits[k] == null ? tr("illimité") : k === "storage_mb" ? bytes(p.limits[k]! * 1024 * 1024) : p.limits[k]}</dd></div>)}</dl>
            {data.offers.filter((o) => o.plan.key === p.key).map((o) => (
              <div key={o.price} className="row" style={{ justifyContent: "space-between" }}>
                <span><strong className="num">{money(o.amount, o.currency)}</strong> <span className="muted small">{o.every === 1 ? EVERY[o.interval][0] : EVERY[o.interval][1](o.every)}{o.tax === "exclusive" ? `, ${tr("hors taxes")}` : o.tax === "inclusive" ? `, ${tr("taxes comprises")}` : ""}</span></span>
                <button className="btn primary sm" disabled={busy} onClick={() => run(async () => { window.location.assign((await account(`/organizations/${org.id}/billing/checkout`, { body: { price: o.price } })).url); })}>{tr("S'abonner")}</button>
              </div>))}
          </div>
        </Card>))}</div>}
      {plans.length > 0 && <div className="faint small">{tr("Le paiement se fait sur une page de Stripe : votre carte n'est jamais transmise à PRINT OS.")}{org.kind === "personal" && ` ${tr("Vous avez 14 jours après l'achat pour changer d'avis et être intégralement remboursé.")}`}</div>}
    </div>
  );
}

function useBilling(org: string) {
  const [changed, set] = useState<Subscription | null>(null);
  const { data, loading, error, reload } = useLoad(() => account<Subscription>(`/organizations/${org}/billing`), [org], false);
  return { data: changed || data, loading, error, reload: () => { set(null); reload(); }, set };
}

function State({ s }: { s: Subscription }) {
  if (s.status === "past_due" || s.status === "unpaid") return <Badge tone="err">{tr("Paiement refusé")}</Badge>;
  if (!s.managed) return null;
  if (s.ends_at) return <Badge tone="warn">{tr("Résilié")}</Badge>;
  return s.status === "paused" ? <Badge tone="warn">{tr("En pause")}</Badge> : <Badge tone="ok">{s.status === "trialing" ? tr("Essai") : tr("Actif")}</Badge>;
}

function Explain({ s }: { s: Subscription }) {
  if (s.granted) return <div className="muted">{tr("Cette formule est attribuée par l'exploitant du service : il n'y a rien à payer ici.")}</div>;
  if (s.status === "past_due") return <div className="callout warn">{tr("Le dernier paiement a échoué. La formule reste active pendant que Stripe réessaie : vérifiez le moyen de paiement.")}</div>;
  if (s.status === "unpaid") return <div className="callout err">{tr("Le paiement a échoué plusieurs fois : la formule « {0} » s'applique. Rien n'est supprimé ; réglez la facture pour retrouver votre formule.", { 0: s.plan.name })}</div>;
  if (s.status === "paused") return <div className="callout warn">{tr("L'abonnement est en pause : la formule « {0} » s'applique jusqu'à sa reprise.", { 0: s.plan.name })}</div>;
  if (s.managed && s.ends_at) return <div className="muted">{tr("La formule reste active jusqu'au {0}. Ensuite, rien n'est supprimé : seuls les ajouts sont limités.", { 0: day(s.ends_at) })}</div>;
  if (s.managed && s.period_end) return <div className="muted">{tr("Prochaine échéance le {0}.", { 0: day(s.period_end) })}</div>;
  return s.managed ? null : <div className="muted">{tr("Une formule supérieure s'applique à tous les espaces de l'organisation, dès le paiement.")}</div>;
}
