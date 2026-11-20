import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { dateTime, money, n1, unitOf } from "../lib/format";
import { go } from "../lib/router";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Modal, NumInput, Seg, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

export default function Inventory({ tab = "materials" }: { tab?: string }) {
  const t = (["materials", "consumables", "profiles"].includes(tab) ? tab : "materials") as "materials" | "consumables" | "profiles";
  return (
    <>
      <div className="page-head"><h1>Matériaux & stock</h1></div>
      <Tabs value={t} onChange={(v) => go(`inventory/${v}`)} items={[["materials", "Résines & filaments"], ["consumables", "Consommables"], ["profiles", "Profils d'impression"]]} />
      {t === "materials" && <Materials />}
      {t === "consumables" && <Consumables />}
      {t === "profiles" && <Profiles />}
    </>
  );
}

const lowStock = (x: any) => x.low_stock_threshold != null && x.quantity <= x.low_stock_threshold;

function Materials() {
  const [kind, setKind] = useState<"all" | "resin" | "filament">("all");
  const { data, error, loading, reload } = useLoad(() => get(`/materials${kind === "all" ? "" : `?kind=${kind}`}`), [kind]);
  const [edit, setEdit] = useState<any>(null);
  const [detail, setDetail] = useState<number | null>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <Seg value={kind} onChange={setKind} items={[["all", "Tous"], ["resin", "Résines"], ["filament", "Filaments"]]} />
        <span className="spacer" />
        <button className="btn primary" onClick={() => setEdit({})}><Icon name="plus" />Nouveau matériau</button>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : (
        <Card pad={false}>
          {data?.length === 0 ? <Empty icon="flask" title="Aucun matériau" text="Ajoutez vos résines et filaments avec prix, contenance et seuil d'alerte." action={<button className="btn primary" onClick={() => setEdit({})}>Ajouter</button>} /> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>Matériau</th><th>Type</th><th>Couleur</th><th>Stock</th><th>Prix</th><th>Coût unitaire</th><th /></tr></thead>
              <tbody>{data?.map((m: any) => (
                <tr key={m.id} className="clickable" onClick={() => setDetail(m.id)}>
                  <td><strong>{m.brand ? `${m.brand} ` : ""}{m.name}</strong>{m.material_type && <div className="faint small">{m.material_type}</div>}</td>
                  <td>{m.kind === "resin" ? "Résine" : `Filament${m.diameter_mm ? ` ${m.diameter_mm} mm` : ""}`}</td>
                  <td><span className="row">{m.color_hex && <span className="swatch" style={{ background: m.color_hex }} />}{m.color || "—"}</span></td>
                  <td className="num">{n1(m.quantity)} {unitOf(m.kind)} {lowStock(m) && <Badge tone="warn">bas</Badge>}</td>
                  <td className="num">{m.price != null ? `${money(m.price)}${m.package_size ? ` / ${n1(m.package_size)} ${unitOf(m.kind)}` : ""}` : "—"}</td>
                  <td className="num">{m.price != null && m.package_size ? `${money((m.price / m.package_size) * (m.kind === "resin" ? 1 : 1000))} / ${m.kind === "resin" ? "ml" : "kg"}` : "—"}</td>
                  <td><button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); setEdit(m); }}><Icon name="edit" size={15} /></button></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
        </Card>
      )}
      {edit && <MaterialForm material={edit} onClose={() => { setEdit(null); reload(); }} />}
      {detail && <MaterialDetail id={detail} onClose={() => { setDetail(null); reload(); }} onEdit={(m) => { setDetail(null); setEdit(m); }} />}
    </>
  );
}

const PROP_FIELDS: [string, string][] = [
  ["youngs_modulus_mpa", "Module d'Young (MPa)"], ["poisson_ratio", "Coef. de Poisson"], ["tensile_strength_mpa", "Résistance traction (MPa)"],
  ["elongation_pct", "Allongement rupture (%)"], ["hdt_c", "HDT (°C)"], ["shore_hardness", "Dureté Shore"],
  ["print_temp_c", "Temp. d'impression (°C)"], ["bed_temp_c", "Temp. plateau (°C)"], ["exposure_s", "Exposition normale (s)"], ["bottom_exposure_s", "Exposition couches de base (s)"],
];

function MaterialForm({ material, onClose }: { material: any; onClose: () => void }) {
  const isNew = !material.id;
  const [f, setF] = useState<any>({ kind: "resin", quantity: 0, properties: {}, ...material });
  const [del_, setDel] = useState(false);
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const setProp = (k: string, v: any) => setF((o: any) => { const p = { ...(o.properties || {}) }; if (v === null || v === "") delete p[k]; else p[k] = v; return { ...o, properties: p }; });
  const u = unitOf(f.kind);
  const save = () => run(async () => {
    const body: any = {};
    for (const k of ["kind", "brand", "name", "color", "color_hex", "material_type", "diameter_mm", "density_g_cm3", "price", "package_size", "quantity", "low_stock_threshold", "properties", "notes"]) {
      if (f[k] !== undefined) body[k] = f[k] === "" ? null : f[k];
    }
    if (!isNew) delete body.kind;
    if (isNew) await post("/materials", body); else await patch(`/materials/${material.id}`, body);
    onClose();
  }, isNew ? "Matériau ajouté" : "Matériau mis à jour");
  return (
    <Modal title={isNew ? "Nouveau matériau" : `${material.brand || ""} ${material.name}`} onClose={onClose} wide footer={<>
      {!isNew && <button className="btn danger" onClick={() => setDel(true)}><Icon name="trash" />Supprimer</button>}
      <span className="spacer" /><button className="btn" onClick={onClose}>Annuler</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Enregistrer</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="form-grid">
          <Field label="Type"><select value={f.kind} disabled={!isNew} onChange={(e) => set("kind", e.target.value)}><option value="resin">Résine</option><option value="filament">Filament</option></select></Field>
          <Field label="Matière" hint={f.kind === "resin" ? "ex. Standard, ABS-like, Tough, Water washable" : "ex. PLA, PETG, ABS, TPU 95A"}><input value={f.material_type || ""} onChange={(e) => set("material_type", e.target.value)} /></Field>
          <Field label="Marque"><input value={f.brand || ""} onChange={(e) => set("brand", e.target.value)} /></Field>
          <Field label="Nom"><input value={f.name || ""} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label="Couleur"><div className="row"><input value={f.color || ""} onChange={(e) => set("color", e.target.value)} /><input type="color" value={f.color_hex || "#888888"} onChange={(e) => set("color_hex", e.target.value)} /></div></Field>
          {f.kind === "filament" ? <Field label="Diamètre (mm)"><NumInput value={f.diameter_mm} onChange={(v) => set("diameter_mm", v)} /></Field> : <div />}
          <Field label={`Prix d'un conditionnement`}><NumInput value={f.price} onChange={(v) => set("price", v)} /></Field>
          <Field label={`Contenance (${u})`} hint={f.kind === "resin" ? "ex. 1000 ml" : "ex. 1000 g"}><NumInput value={f.package_size} onChange={(v) => set("package_size", v)} /></Field>
          <Field label={`Densité (g/cm³)`} hint="Fiche technique — nécessaire pour convertir un volume en grammes"><NumInput value={f.density_g_cm3} onChange={(v) => set("density_g_cm3", v)} /></Field>
          <Field label={`Stock actuel (${u})`} hint={isNew ? "Stock initial" : "Une correction crée un mouvement d'inventaire"}><NumInput value={f.quantity} onChange={(v) => set("quantity", v ?? 0)} /></Field>
          <Field label={`Seuil d'alerte (${u})`}><NumInput value={f.low_stock_threshold} onChange={(v) => set("low_stock_threshold", v)} /></Field>
        </div>
        <h3>Caractéristiques techniques (fiche fabricant)</h3>
        <div className="form-grid">
          {PROP_FIELDS.filter(([k]) => f.kind === "resin" ? !["print_temp_c", "bed_temp_c"].includes(k) : !["exposure_s", "bottom_exposure_s"].includes(k)).map(([k, l]) => (
            <Field key={k} label={l}><NumInput value={f.properties?.[k]} onChange={(v) => setProp(k, v)} /></Field>
          ))}
        </div>
        <Field label="Notes"><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} /></Field>
      </div>
      {del_ && <Confirm title="Supprimer le matériau" danger confirmLabel="Supprimer" text="Le matériau et ses mouvements de stock seront supprimés. Les impressions liées sont conservées." onConfirm={async () => { await del(`/materials/${material.id}`); onClose(); }} onClose={() => setDel(false)} />}
    </Modal>
  );
}

function MaterialDetail({ id, onClose, onEdit }: { id: number; onClose: () => void; onEdit: (m: any) => void }) {
  const { data: m, reload } = useLoad(() => get(`/materials/${id}`), [id]);
  const [adj, setAdj] = useState<{ delta: number | null; reason: string }>({ delta: null, reason: "" });
  const { busy, run } = useAsync();
  if (!m) return null;
  const u = unitOf(m.kind);
  return (
    <Modal title={`${m.brand || ""} ${m.name}`} onClose={onClose} wide footer={<button className="btn" onClick={() => onEdit(m)}><Icon name="edit" />Modifier la fiche</button>}>
      <div className="grid cols-2">
        <div className="stack">
          <div className="row"><span className="stat" style={{ padding: 0 }}><span className="label">Stock</span><div className="value">{n1(m.quantity)} {u}</div></span>{lowStock(m) && <Badge tone="warn">sous le seuil</Badge>}</div>
          <Card title="Mouvement de stock">
            <div className="stack">
              <div className="row"><NumInput value={adj.delta} onChange={(v) => setAdj({ ...adj, delta: v })} placeholder={`± ${u}`} /><button className="btn sm" onClick={() => setAdj({ ...adj, delta: m.package_size || null, reason: adj.reason || "Nouveau conditionnement" })} disabled={!m.package_size}>+1 conditionnement</button></div>
              <input placeholder="Motif (ex. Réception, perte, recyclage)" value={adj.reason} onChange={(e) => setAdj({ ...adj, reason: e.target.value })} />
              <button className="btn primary" disabled={busy || !adj.delta || !adj.reason.trim()} onClick={() => run(async () => { await post(`/materials/${id}/stock`, adj); setAdj({ delta: null, reason: "" }); reload(); }, "Stock mis à jour")}>Enregistrer le mouvement</button>
            </div>
          </Card>
          {Object.keys(m.properties || {}).length > 0 && <Card title="Caractéristiques"><dl className="kv small">{Object.entries(m.properties).map(([k, v]: any) => <Fragment2 key={k} k={PROP_FIELDS.find(([x]) => x === k)?.[1] || k} v={String(v)} />)}</dl></Card>}
        </div>
        <div className="stack">
          <h3>Historique des mouvements</h3>
          <div className="card" style={{ maxHeight: 320, overflowY: "auto" }}>
            {m.movements.length === 0 ? <Empty title="Aucun mouvement" /> : m.movements.map((mv: any) => (
              <div key={mv.id} className="list-item small"><span className="num" style={{ color: mv.delta < 0 ? "var(--err)" : "var(--ok)", minWidth: 70 }}>{mv.delta > 0 ? "+" : ""}{n1(mv.delta)} {u}</span><span className="truncate" style={{ flex: 1 }}>{mv.reason}</span><span className="faint nowrap">{dateTime(mv.ts)}</span></div>
            ))}
          </div>
          <h3>Profils associés</h3>
          {m.profiles.length === 0 ? <div className="faint small">Aucun profil.</div> : m.profiles.map((p: any) => <div key={p.id} className="small">{p.name}</div>)}
        </div>
      </div>
    </Modal>
  );
}

function Fragment2({ k, v }: { k: string; v: string }) { return <><dt>{k}</dt><dd>{v}</dd></>; }

function Consumables() {
  const { data, error, loading, reload } = useLoad(() => get("/consumables"));
  const [edit, setEdit] = useState<any>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}><span className="muted small">IPA, gants, films FEP, buses, papier… Les quantités « par impression » sont ajoutées au calcul de coût.</span><span className="spacer" /><button className="btn primary" onClick={() => setEdit({})}><Icon name="plus" />Nouveau consommable</button></div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : <Card pad={false}>{data?.length === 0 ? <Empty icon="box" title="Aucun consommable" /> : (
        <table className="table"><thead><tr><th>Nom</th><th>Stock</th><th>Coût unitaire</th><th>Par impression résine</th><th>Par impression FDM</th></tr></thead>
          <tbody>{data?.map((c: any) => <tr key={c.id} className="clickable" onClick={() => setEdit(c)}>
            <td><strong>{c.name}</strong></td><td className="num">{n1(c.quantity)} {c.unit} {lowStock(c) && <Badge tone="warn">bas</Badge>}</td><td className="num">{money(c.unit_cost)} / {c.unit}</td><td className="num">{c.per_print_resin || "—"}</td><td className="num">{c.per_print_fdm || "—"}</td>
          </tr>)}</tbody></table>)}</Card>}
      {edit && <ConsumableForm c={edit} onClose={() => { setEdit(null); reload(); }} />}
    </>
  );
}

function ConsumableForm({ c, onClose }: { c: any; onClose: () => void }) {
  const isNew = !c.id;
  const [f, setF] = useState<any>({ unit: "u", unit_cost: 0, quantity: 0, per_print_resin: 0, per_print_fdm: 0, ...c });
  const [d, setD] = useState(false);
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const save = () => run(async () => {
    const body: any = {};
    for (const k of ["name", "unit", "unit_cost", "quantity", "per_print_resin", "per_print_fdm", "low_stock_threshold", "notes"]) body[k] = f[k] === "" ? null : f[k];
    if (isNew) await post("/consumables", body); else await patch(`/consumables/${c.id}`, body);
    onClose();
  }, "Enregistré");
  return (
    <Modal title={isNew ? "Nouveau consommable" : c.name} onClose={onClose} footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>Annuler</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Enregistrer</button></>}>
      <div className="form-grid">
        <Field label="Nom" full><input value={f.name || ""} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label="Unité" hint="ex. ml, paire, u, m"><input value={f.unit} onChange={(e) => set("unit", e.target.value)} /></Field>
        <Field label="Coût par unité"><NumInput value={f.unit_cost} onChange={(v) => set("unit_cost", v ?? 0)} /></Field>
        <Field label="Stock"><NumInput value={f.quantity} onChange={(v) => set("quantity", v ?? 0)} /></Field>
        <Field label="Seuil d'alerte"><NumInput value={f.low_stock_threshold} onChange={(v) => set("low_stock_threshold", v)} /></Field>
        <Field label="Utilisé par impression résine"><NumInput value={f.per_print_resin} onChange={(v) => set("per_print_resin", v ?? 0)} /></Field>
        <Field label="Utilisé par impression FDM"><NumInput value={f.per_print_fdm} onChange={(v) => set("per_print_fdm", v ?? 0)} /></Field>
        <Field label="Notes" full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} /></Field>
      </div>
      {d && <Confirm title="Supprimer" danger text="Supprimer ce consommable ?" onConfirm={async () => { await del(`/consumables/${c.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}

function Profiles() {
  const { data, error, reload } = useLoad(() => get("/profiles"));
  const { data: printers } = useLoad(() => get("/printers"));
  const { data: materials } = useLoad(() => get("/materials"));
  const [edit, setEdit] = useState<any>(null);
  const pname = (id: number) => printers?.find((p: any) => p.id === id)?.name;
  const mname = (id: number) => { const m = materials?.find((x: any) => x.id === id); return m ? `${m.brand || ""} ${m.name}`.trim() : undefined; };
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}><span className="muted small">Un profil associe des paramètres validés à une machine et/ou un matériau.</span><span className="spacer" /><button className="btn primary" onClick={() => setEdit({ params: {} })}><Icon name="plus" />Nouveau profil</button></div>
      <ErrorBox error={error} />
      <Card pad={false}>{data?.length === 0 ? <Empty icon="layers" title="Aucun profil" /> : (
        <table className="table"><thead><tr><th>Profil</th><th>Imprimante</th><th>Matériau</th><th>Paramètres</th></tr></thead>
          <tbody>{data?.map((p: any) => <tr key={p.id} className="clickable" onClick={() => setEdit(p)}><td><strong>{p.name}</strong></td><td>{pname(p.printer_id) || "—"}</td><td>{mname(p.material_id) || "—"}</td><td className="mono small truncate" style={{ maxWidth: 380 }}>{Object.entries(p.params || {}).map(([k, v]) => `${k}=${v}`).join("  ")}</td></tr>)}</tbody></table>)}</Card>
      {edit && <ProfileForm p={edit} printers={printers || []} materials={materials || []} onClose={() => { setEdit(null); reload(); }} />}
    </>
  );
}

const PARAM_PRESETS: Record<string, [string, string][]> = {
  resin: [["layer_height_mm", "Hauteur de couche (mm)"], ["exposure_s", "Exposition (s)"], ["bottom_exposure_s", "Exposition base (s)"], ["bottom_layers", "Couches de base"], ["lift_distance_mm", "Levée (mm)"], ["lift_speed_mm_min", "Vitesse de levée (mm/min)"], ["light_off_delay_s", "Délai lumière éteinte (s)"]],
  fdm: [["layer_height_mm", "Hauteur de couche (mm)"], ["nozzle_mm", "Buse (mm)"], ["nozzle_temp_c", "Temp. buse (°C)"], ["bed_temp_c", "Temp. plateau (°C)"], ["speed_mm_s", "Vitesse (mm/s)"], ["retraction_mm", "Rétraction (mm)"], ["infill_pct", "Remplissage (%)"]],
};

function ProfileForm({ p, printers, materials, onClose }: { p: any; printers: any[]; materials: any[]; onClose: () => void }) {
  const isNew = !p.id;
  const [f, setF] = useState<any>({ ...p, params: { ...(p.params || {}) } });
  const [extraKey, setExtraKey] = useState("");
  const [d, setD] = useState(false);
  const { busy, run } = useAsync();
  const printer = printers.find((x) => x.id === f.printer_id);
  const kind = printer?.kind || (materials.find((m) => m.id === f.material_id)?.kind === "filament" ? "fdm" : "resin");
  const setParam = (k: string, v: any) => setF((o: any) => { const ps = { ...o.params }; if (v === null || v === "") delete ps[k]; else ps[k] = v; return { ...o, params: ps }; });
  const known = PARAM_PRESETS[kind].map(([k]) => k);
  const save = () => run(async () => {
    const body = { name: f.name, printer_id: f.printer_id || null, material_id: f.material_id || null, params: f.params, notes: f.notes || null };
    if (isNew) await post("/profiles", body); else await patch(`/profiles/${p.id}`, body);
    onClose();
  }, "Profil enregistré");
  return (
    <Modal title={isNew ? "Nouveau profil" : p.name} onClose={onClose} wide footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>Annuler</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Enregistrer</button></>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="form-grid">
          <Field label="Nom" full><input value={f.name || ""} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Imprimante"><select value={f.printer_id || ""} onChange={(e) => setF({ ...f, printer_id: e.target.value ? Number(e.target.value) : null })}><option value="">—</option>{printers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          <Field label="Matériau"><select value={f.material_id || ""} onChange={(e) => setF({ ...f, material_id: e.target.value ? Number(e.target.value) : null })}><option value="">—</option>{materials.map((m) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        </div>
        <h3>Paramètres ({kind === "resin" ? "résine" : "FDM"})</h3>
        <div className="form-grid">
          {PARAM_PRESETS[kind].map(([k, l]) => <Field key={k} label={l}><NumInput value={f.params[k]} onChange={(v) => setParam(k, v)} /></Field>)}
          {Object.entries(f.params).filter(([k]) => !known.includes(k)).map(([k, v]: any) => <Field key={k} label={k}><div className="row"><input value={v} onChange={(e) => setParam(k, e.target.value)} /><button className="btn ghost icon sm" onClick={() => setParam(k, null)}><Icon name="x" size={14} /></button></div></Field>)}
        </div>
        <div className="row"><input placeholder="Autre paramètre (nom)" value={extraKey} onChange={(e) => setExtraKey(e.target.value)} style={{ maxWidth: 260 }} /><button className="btn sm" disabled={!extraKey.trim()} onClick={() => { setParam(extraKey.trim(), ""); setF((o: any) => ({ ...o, params: { ...o.params, [extraKey.trim()]: "" } })); setExtraKey(""); }}>Ajouter</button></div>
        <Field label="Notes"><textarea value={f.notes || ""} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
      </div>
      {d && <Confirm title="Supprimer le profil" danger text="Supprimer ce profil ?" onConfirm={async () => { await del(`/profiles/${p.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}
