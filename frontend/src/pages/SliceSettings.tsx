// Slicing settings by category: "Essentials" (the settings changed most often) or "All settings"
// (every category, search, settings already changed). Each field shows the preset's value as a
// placeholder; a filled field overrides it for this job only. Settings outside the catalog stay
// reachable by name in "Other OrcaSlicer settings". The catalog comes from the engine
// (GET /slicing/orca/settings-catalog), which only lists settings the installed OrcaSlicer knows.
import { useEffect, useMemo, useState } from "react";
import { get, post } from "../lib/api";
import { num } from "../lib/format";
import { tr, trn } from "../lib/i18n";
import { toast } from "../lib/store";
import { Badge, Seg } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { KeyValueEditor, TYPES, typeLabel, type PType } from "./Slicing";

type Setting = { key: string; type: PType; label: string; unit?: string; kind: "num" | "pct" | "num_or_pct" | "bool" | "enum"; options?: [string, string][]; step?: number; essential: boolean };
type Category = { id: string; label: string; settings: Setting[] };
type Overrides = Record<PType, Record<string, any>>;

const VIEW_KEY = "printos.slicing.view";
const first = (v: any) => (Array.isArray(v) ? v[0] : v);
const readView = (): "essential" | "all" => { try { return localStorage.getItem(VIEW_KEY) === "all" ? "all" : "essential"; } catch { return "essential"; } };

let catalogCache: Promise<{ categories: Category[]; keys: string[] }> | null = null;
export function useSettingsCatalog() {
  const [cat, setCat] = useState<{ categories: Category[]; keys: string[] } | null>(null);
  useEffect(() => {
    catalogCache = catalogCache || get("/slicing/orca/settings-catalog");
    catalogCache.then(setCat).catch(() => { catalogCache = null; setCat({ categories: [], keys: [] }); });
  }, []);
  return cat;
}

export function SettingsPanel({ resolved, overrides, onChange }: { resolved: any; overrides: Overrides; onChange: (t: PType, key: string, value: any) => void }) {
  const cat = useSettingsCatalog();
  const [view, setViewState] = useState(readView);
  const [q, setQ] = useState("");
  const [active, setActive] = useState("quality");
  const setView = (v: "essential" | "all") => { setViewState(v); try { localStorage.setItem(VIEW_KEY, v); } catch { /* private mode */ } };
  const values = resolved?.values || {};
  // settings the installed OrcaSlicer resolved (a newer / older version may lack one)
  const cats: Category[] = useMemo(() => (cat?.categories || []).map((c) => ({ ...c, settings: c.settings.filter((s) => s.key in values) })).filter((c) => c.settings.length), [cat, values]);
  const changed = (s: Setting) => overrides[s.type]?.[s.key] !== undefined;
  const nChanged = (c: Category) => c.settings.filter(changed).length;
  const catalogKeys = new Set(cat?.keys || []);
  const others = TYPES.reduce((n, t) => n + Object.keys(overrides[t] || {}).filter((k) => !catalogKeys.has(k)).length, 0);
  if (!cat) return null;

  const field = (s: Setting) => <SettingField key={s.key} s={s} base={values[s.key]} value={overrides[s.type]?.[s.key]} onChange={(v) => onChange(s.type, s.key, v)} />;
  const needle = q.trim().toLowerCase();
  const searching = needle.length >= 2;
  const matches = (s: Setting) => s.label.toLowerCase().includes(needle) || s.key.includes(needle);
  let body: React.ReactNode;
  if (searching) {
    const found = cats.map((c) => ({ ...c, settings: c.settings.filter(matches) })).filter((c) => c.settings.length);
    body = found.length ? found.map((c) => <Group key={c.id} title={c.label}>{c.settings.map(field)}</Group>)
      : <div className="faint small">{tr("Aucun réglage ne correspond. Les autres réglages d'OrcaSlicer se cherchent par leur nom dans « Autres réglages OrcaSlicer ».")}</div>;
  } else if (view === "essential") {
    body = cats.map((c) => ({ ...c, settings: c.settings.filter((s) => s.essential || changed(s)) })).filter((c) => c.settings.length)
      .map((c) => <Group key={c.id} title={c.label}>{c.settings.map(field)}</Group>);
  } else {
    const current = active === "changed" ? null : active === "other" ? "other" : cats.find((c) => c.id === active) || cats[0];
    body = (
      <div className="settings-layout">
        <nav className="settings-nav" aria-label={tr("Catégories de réglages")}>
          {cats.map((c) => <button key={c.id} className={current !== "other" && current?.id === c.id ? "active" : ""} onClick={() => setActive(c.id)}>
            <span className="truncate">{c.label}</span>{nChanged(c) > 0 ? <span className="count info">{nChanged(c)}</span> : <span className="faint small">{c.settings.length}</span>}</button>)}
          <button className={active === "changed" ? "active" : ""} onClick={() => setActive("changed")}><span>{tr("Réglages modifiés")}</span><span className="count info">{cats.reduce((n, c) => n + nChanged(c), 0) + others}</span></button>
          <button className={active === "other" ? "active" : ""} onClick={() => setActive("other")}><span>{tr("Autres réglages OrcaSlicer")}</span>{others > 0 && <span className="count info">{others}</span>}</button>
        </nav>
        <div style={{ minWidth: 0 }}>
          {current === null ? <ChangedList cats={cats} overrides={overrides} catalogKeys={catalogKeys} field={field} onChange={onChange} />
            : current === "other" ? <div className="stack" style={{ gap: 12 }}>
              <div className="faint small">{tr("Tous les autres réglages d'OrcaSlicer ({0}), par leur nom. PRINT OS vérifie le type de profil et la valeur avant de trancher.", { 0: Object.keys(values).length - catalogKeys.size })}</div>
              {TYPES.map((t) => <KeyValueEditor key={t} type={t} values={overrides[t]} base={values} types={resolved.types} hiddenKeys={[...catalogKeys]} onChange={(k, v) => onChange(t, k, v)} />)}
            </div>
              : <Group title={current.label}>{current.settings.map(field)}</Group>}
        </div>
      </div>
    );
  }
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="row wrap" style={{ gap: 10 }}>
        <Seg value={view} onChange={setView} items={[["essential", tr("Essentiels")], ["all", tr("Tous les réglages")]]} />
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Rechercher un réglage (ex. vitesse, couture, z-hop)")} style={{ flex: 1, minWidth: 180 }} aria-label={tr("Rechercher un réglage")} />
      </div>
      {body}
      <div className="faint small">{tr("Un champ vide garde la valeur du profil (affichée en gris). Un champ rempli ne vaut que pour ce tranchage, sauf si vous l'enregistrez comme profil.")}</div>
    </div>
  );
}

function ChangedList({ cats, overrides, catalogKeys, field, onChange }: { cats: Category[]; overrides: Overrides; catalogKeys: Set<string>; field: (s: Setting) => React.ReactNode; onChange: (t: PType, k: string, v: any) => void }) {
  const groups = cats.map((c) => ({ ...c, settings: c.settings.filter((s) => overrides[s.type]?.[s.key] !== undefined) })).filter((c) => c.settings.length);
  const extra = TYPES.flatMap((t) => Object.entries(overrides[t] || {}).filter(([k]) => !catalogKeys.has(k)).map(([k, v]) => ({ t, k, v })));
  if (!groups.length && !extra.length) return <div className="faint small">{tr("Aucun réglage modifié : toutes les valeurs viennent des profils.")}</div>;
  return (
    <div className="stack" style={{ gap: 12 }}>
      {groups.map((c) => <Group key={c.id} title={c.label}>{c.settings.map(field)}</Group>)}
      {extra.length > 0 && <Group title={tr("Autres réglages OrcaSlicer")}>{extra.map(({ t, k, v }) => (
        <div key={`${t}:${k}`} className="row" style={{ gap: 6 }}><code className="truncate small" title={k}>{k}</code><span className="small">= {String(v)}</span>
          <span className="faint small">({typeLabel(t).toLowerCase()})</span>
          <button className="btn ghost icon sm" aria-label={tr("Retirer")} onClick={() => onChange(t, k, undefined)}><Icon name="x" size={12} /></button></div>))}</Group>}
    </div>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="stack" style={{ gap: 8 }}><strong className="small muted">{title}</strong><div className="settings-grid">{children}</div></div>;
}

/** One OrcaSlicer setting as a field: the preset's value as placeholder, a marker and a reset button when changed. */
export function SettingField({ s, base, value, onChange }: { s: Setting; base: any; value: any; onChange: (v: any) => void }) {
  const b = first(base);
  const isSet = value !== undefined;
  const label = (
    <span className="setting-label">
      <span className="truncate" title={`${s.label} — ${s.key}`}>{s.label}{s.unit ? ` (${s.unit})` : ""}</span>
      {isSet && <button className="btn ghost icon xs" title={tr("Revenir à la valeur du profil ({0})", { 0: String(b ?? "—") })} aria-label={tr("Revenir à la valeur du profil")} onClick={() => onChange(undefined)}><Icon name="x" size={11} /></button>}
    </span>
  );
  let input: React.ReactNode;
  if (s.kind === "bool") {
    const on = (x: any) => x === true || x === 1 || x === "1" || x === "true";
    input = <select value={isSet ? (on(value) ? "1" : "0") : ""} onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "1")}>
      <option value="">{tr("Profil : {0}", { 0: on(b) ? tr("oui") : tr("non") })}</option><option value="1">{tr("Oui")}</option><option value="0">{tr("Non")}</option></select>;
  } else if (s.kind === "enum") {
    const opts = s.options || [];
    const lab = (v: string) => opts.find((o) => o[0] === v)?.[1] || v;
    const extra = [b, value].filter((v) => v != null && v !== "" && !opts.some((o) => o[0] === String(v))).map(String);
    input = <select value={isSet ? String(value) : ""} onChange={(e) => onChange(e.target.value || undefined)}>
      <option value="">{tr("Profil : {0}", { 0: lab(String(b ?? "—")) })}</option>
      {opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      {[...new Set(extra)].map((v) => <option key={v} value={v}>{v}</option>)}</select>;
  } else if (s.kind === "pct") {
    input = <input type="number" step={s.step ?? "any"} min={0} placeholder={b == null ? "" : String(b).replace("%", "")} value={isSet ? String(value).replace("%", "") : ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : `${e.target.value}%`)} />;
  } else if (s.kind === "num_or_pct") {
    input = <input inputMode="decimal" placeholder={b == null ? "" : String(b)} value={isSet ? String(value) : ""}
      onChange={(e) => { const t = e.target.value.trim(); onChange(t === "" ? undefined : /%$/.test(t) ? t : /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : t); }} />;
  } else {
    input = <input type="number" step={s.step ?? "any"} placeholder={b == null ? "" : String(b)} value={isSet ? String(value) : ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} />;
  }
  return <label className={`field setting-field ${isSet ? "changed" : ""}`}>{label}{input}</label>;
}

/** The PRINT OS material against the OrcaSlicer filament preset: what is sent, what can be filled. */
export function MaterialSync({ resolved, material, presets, printerId, useTemps, onUseTemps, onMaterial }: {
  resolved: any; material: any | null; presets: Record<PType, string | null>; printerId: number | null; useTemps: boolean;
  onUseTemps: (v: boolean) => void; onMaterial: (m: any) => void;
}) {
  const [busy, setBusy] = useState(false);
  if (!resolved) return null;
  const fill: any[] = resolved.material_sync?.fill || [];
  const props = material?.properties || {};
  const act = async (fn: () => Promise<void>) => { setBusy(true); try { await fn(); } catch (e: any) { toast("error", tr("Action impossible"), e.message); } finally { setBusy(false); } };
  if (!material) {
    const f = resolved.filament_as_material || {};
    return (
      <div className="callout small row between wrap" style={{ gap: 8 }}>
        <span>{tr("Aucun matériau PRINT OS choisi : le stock et le coût ne seront pas suivis.")}{f.material_type ? ` ${tr("Le profil filament décrit du {0}.", { 0: f.material_type })}` : ""}</span>
        <button className="btn sm" disabled={busy} onClick={() => act(async () => {
          const m = await post("/slicing/orca/materials/from-preset", { presets, printer_id: printerId });
          toast("success", tr("Matériau « {0} » créé", { 0: m.name }), tr("Stock à 0 : complétez la quantité et le prix dans Matériaux & stock."));
          onMaterial(m);
        })}><Icon name="plus" size={14} />{tr("Créer le matériau depuis ce profil")}</button>
      </div>
    );
  }
  return (
    <div className="stack" style={{ gap: 8 }}>
      {resolved.material_has_temperatures && <label className="check small">
        <input type="checkbox" checked={useTemps} onChange={(e) => onUseTemps(e.target.checked)} />
        {tr("Utiliser les températures de la fiche du matériau")}
        <span className="faint">({[props.print_temp_c != null && tr("buse {0} °C", { 0: num(props.print_temp_c, 0) }), props.bed_temp_c != null && tr("plateau {0} °C", { 0: num(props.bed_temp_c, 0) })].filter(Boolean).join(", ")})</span>
      </label>}
      {fill.length > 0 && <div className="callout small row between wrap" style={{ gap: 8 }}>
        <span>{trn("La fiche « {1} » ne renseigne pas {0} valeur que le profil filament connaît :", "La fiche « {1} » ne renseigne pas {0} valeurs que le profil filament connaît :", fill.length, { 1: material.name })}{" "}
          {fill.map((f) => <Badge key={f.field}>{f.label} : {f.field === "color_hex" ? <span className="swatch" style={{ background: f.value }} /> : String(f.value)}</Badge>)}</span>
        <button className="btn sm" disabled={busy} title={tr("Seuls les champs vides de la fiche sont remplis ; une valeur existante n'est jamais remplacée.")} onClick={() => act(async () => {
          const r = await post(`/slicing/orca/materials/${material.id}/fill`, { presets, printer_id: printerId });
          toast("success", tr("Fiche du matériau complétée"), r.filled.join(", "));
          onMaterial(r.material);
        })}>{tr("Compléter la fiche")}</button>
      </div>}
    </div>
  );
}
