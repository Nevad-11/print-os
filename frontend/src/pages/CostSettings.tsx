import { useState } from "react";
import { put } from "../lib/api";
import { setCurrency } from "../lib/format";
import { tr } from "../lib/i18n";
import { Card, Field, NumInput, useAsync } from "../ui/kit";

/** Default rates used by every cost calculation. */
export function CostSettings({ s, reload }: { s: any; reload: () => void }) {
  const [f, setF] = useState(s.costs);
  const { busy, run } = useAsync();
  return (
    <Card title={tr("Tarifs par défaut")}>
      <div className="form-grid">
        <Field label={tr("Devise (code ISO)")}><input value={f.currency} onChange={(e) => setF({ ...f, currency: e.target.value.toUpperCase().slice(0, 3) })} /></Field>
        <Field label={tr("Prix du kWh")} hint={tr("Voir votre facture d'électricité")}><NumInput value={f.electricity_price_kwh} onChange={(v) => setF({ ...f, electricity_price_kwh: v })} /></Field>
        <Field label={tr("Taux horaire main-d'œuvre")}><NumInput value={f.labor_rate_hour} onChange={(v) => setF({ ...f, labor_rate_hour: v })} /></Field>
        <Field label={tr("Provision pour échecs (%)")} hint={tr("Majoration couvrant les impressions ratées")}><NumInput value={f.failure_rate_pct} onChange={(v) => setF({ ...f, failure_rate_pct: v ?? 0 })} /></Field>
        <Field label={tr("Marge commerciale (%)")}><NumInput value={f.margin_pct} onChange={(v) => setF({ ...f, margin_pct: v ?? 0 })} /></Field>
      </div>
      <button className="btn primary" style={{ marginTop: 14 }} disabled={busy} onClick={() => run(async () => { await put("/settings/costs", f); setCurrency(f.currency); reload(); }, tr("Tarifs enregistrés"))}>{tr("Enregistrer")}</button>
    </Card>
  );
}
