import { useEffect, useState } from "react";
import { get, post } from "../lib/api";
import { money, n1, unitOf } from "../lib/format";
import { useLoad } from "../lib/store";
import { Card, Field, NumInput } from "../ui/kit";
import { has } from "../lib/features";
import { tr } from "../lib/i18n";

export default function Costs() {
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const { data: materials } = useLoad(() => get("/materials"), [], false);
  const { data: models } = useLoad(() => has("library") ? get("/models?limit=500") : Promise.resolve({ items: [] }), [], false);
  const { data: settings } = useLoad(() => get("/settings"), [], false);
  const [f, setF] = useState<any>({ printer_id: null, material_id: null, material_quantity: null, model_volume_cm3: null, support_overhead_pct: 0, print_hours: null, labor_minutes: 0, post_processing_kwh: 0, quantity: 1, include_amortization: true, use_default_consumables: true });
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const mat = materials?.find((m: any) => m.id === f.material_id);

  useEffect(() => {
    const t = setTimeout(() => {
      const body: any = {};
      for (const [k, v] of Object.entries(f)) if (v !== null && v !== "") body[k] = v;
      post("/costs/calculate", body).then((r) => { setRes(r); setErr(null); }).catch((e) => setErr(e.message));
    }, 250);
    return () => clearTimeout(t);
  }, [f]);

  const cur = settings?.costs?.currency || "EUR";
  return (
    <>
      <div className="page-head"><h1>{tr("Calculateur de coûts")}</h1><span className="spacer" /><a href="#/settings/costs" className="small">{tr("Tarifs par défaut (kWh, main-d'œuvre, marge)")}</a></div>
      <div className="grid cols-2">
        <Card title={tr("Paramètres")}>
          <div className="form-grid">
            <Field label={tr("Imprimante")}><select value={f.printer_id || ""} onChange={(e) => set("printer_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{printers?.map((p: any) => <option key={p.id} value={p.id}>{p.name}{p.power_w ? ` (${p.power_w} W)` : ""}</option>)}</select></Field>
            <Field label={tr("Matériau")}><select value={f.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{materials?.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
            <Field label={tr("Volume depuis un modèle analysé")}><select value="" onChange={(e) => { const m = models?.items.find((x: any) => String(x.id) === e.target.value); if (m?.stats?.volume_cm3) set("model_volume_cm3", Math.round(m.stats.volume_cm3 * 1000) / 1000); }}>
              <option value="">{tr("— Choisir —")}</option>{models?.items.filter((m: any) => m.stats?.volume_cm3).map((m: any) => <option key={m.id} value={m.id}>{m.name} ({n1(m.stats.volume_cm3)} cm³)</option>)}</select></Field>
            <Field label={tr("Volume du modèle (cm³)")}><NumInput value={f.model_volume_cm3} onChange={(v) => set("model_volume_cm3", v)} /></Field>
            <Field label={tr("Supports / purge (%)")} hint={tr("Surplus de matière à ajouter au volume")}><NumInput value={f.support_overhead_pct} onChange={(v) => set("support_overhead_pct", v ?? 0)} /></Field>
            <Field label={tr("ou quantité directe ({0})", { 0: mat ? unitOf(mat.kind) : "ml/g" })} hint={tr("Prioritaire sur le volume (ex. valeur du trancheur)")}><NumInput value={f.material_quantity} onChange={(v) => set("material_quantity", v)} /></Field>
            <Field label={tr("Durée d'impression (h)")}><NumInput value={f.print_hours} onChange={(v) => set("print_hours", v)} /></Field>
            <Field label={tr("Post-traitement (kWh)")} hint={tr("Lavage, cuisson UV, séchage")}><NumInput value={f.post_processing_kwh} onChange={(v) => set("post_processing_kwh", v ?? 0)} /></Field>
            <Field label={tr("Main-d'œuvre (min)")}><NumInput value={f.labor_minutes} onChange={(v) => set("labor_minutes", v ?? 0)} /></Field>
            <Field label={tr("Quantité de pièces")}><NumInput value={f.quantity} onChange={(v) => set("quantity", Math.max(1, Math.round(v || 1)))} step="1" /></Field>
            <Field label={tr("Prix du kWh (surcharge)")} hint={settings?.costs?.electricity_price_kwh != null ? tr("Défaut : {0}", { 0: settings.costs.electricity_price_kwh }) : tr("Aucun défaut configuré")}><NumInput value={f.electricity_price_kwh} onChange={(v) => set("electricity_price_kwh", v)} /></Field>
            <Field label={tr("Marge (%) (surcharge)")} hint={tr("Défaut : {0} %", { 0: settings?.costs?.margin_pct ?? 0 })}><NumInput value={f.margin_pct} onChange={(v) => set("margin_pct", v)} /></Field>
            <label className="check full"><input type="checkbox" checked={f.include_amortization} onChange={(e) => set("include_amortization", e.target.checked)} />{tr("Inclure l'amortissement de la machine")}</label>
            <label className="check full"><input type="checkbox" checked={f.use_default_consumables} onChange={(e) => set("use_default_consumables", e.target.checked)} />{tr("Inclure les consommables « par impression »")}</label>
          </div>
        </Card>
        <Card title={tr("Résultat")}>
          {err && <div className="callout err small">{err}</div>}
          {res && <div className="stack">
            <table className="table"><tbody>
              {res.lines.length === 0 && <tr><td className="faint">{tr("Aucune composante calculable avec les données fournies.")}</td></tr>}
              {res.lines.map((l: any, i: number) => <tr key={i}><td>{l.label}</td><td className="num" style={{ textAlign: "right" }}>{money(l.amount, cur)}</td></tr>)}
              {res.failure_overhead > 0 && <tr><td>{tr("Provision pour échecs")}</td><td className="num" style={{ textAlign: "right" }}>{money(res.failure_overhead, cur)}</td></tr>}
              <tr><td><strong>{tr("Coût de revient / pièce")}</strong></td><td className="num" style={{ textAlign: "right" }}><strong>{money(res.cost_per_unit, cur)}</strong></td></tr>
              <tr><td>{tr("Prix conseillé / pièce (marge {0} %)", { 0: n1(res.margin_pct) })}</td><td className="num" style={{ textAlign: "right" }}>{money(res.price_per_unit, cur)}</td></tr>
              {res.quantity > 1 && <tr><td>{tr("Total pour {0} pièces", { 0: res.quantity })}</td><td className="num" style={{ textAlign: "right" }}>{money(res.total_cost, cur)} → {money(res.total_price, cur)}</td></tr>}
            </tbody></table>
            {res.warnings.length > 0 && <div className="callout warn small"><strong>{tr("Données manquantes — composantes ignorées :")}</strong><ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{res.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul></div>}
            {res.complete && <div className="callout ok small">{tr("Toutes les composantes ont été calculées à partir de vos données.")}</div>}
          </div>}
        </Card>
      </div>
    </>
  );
}
