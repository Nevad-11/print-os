import { lazy, Suspense, useState } from "react";
import { del, get, patch, post, put } from "../lib/api";
import { dateTime, money, n1, unitOf } from "../lib/format";
import { go } from "../lib/router";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Modal, NumInput, Seg, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr } from "../lib/i18n";

export default function Inventory({ tab = "materials", printer }: { tab?: string; printer: string }) {
  const t = (["materials", "consumables", "profiles"].includes(tab) ? tab : "materials") as "materials" | "consumables" | "profiles";
  return (
    <>
      <div className="page-head"><h1>{tr("Matériaux & stock")}</h1></div>
      <Tabs value={t} onChange={(v) => go(`inventory/${v}`)} items={[["materials", tr("Résines & filaments")], ["consumables", tr("Consommables")], ["profiles", tr("Profils d'impression")]]} />
      {t !== "profiles" && <Demand/>}
      {t === "materials" && <Materials />}
      {t === "consumables" && <Consumables />}
      {t === "profiles" && <Profiles key={printer} printer={printer} />}
    </>
  );
}

const lowStock = (x: any) => x.low_stock_threshold != null && x.quantity <= x.low_stock_threshold;

function Demand() {
  const {data} = useLoad(()=>get("/insights"));
  if(!data) return null;
  const rows = [...data.stock,...data.supplies];
  if(!rows.length && !data.unassigned) return null;
  return <details open={data.conflicts.length>0} className="card card-body" style={{marginBottom:14}}>
    <summary>{tr("Besoins de la file")} · {tr("Manques")} {rows.filter((m:any)=>m.demand>m.quantity).length}</summary>
    {data.conflicts.map((c:any)=><div className="callout warn" key={c.id}>
      {tr("Matériau incompatible")} · {c.name} · {c.material} / {c.technology.toUpperCase()}
    </div>)}
    {rows.map((m:any)=><div className="row wrap list-item" key={m.kind+":"+m.id}>
      <strong>{m.name}</strong>
      <span>{tr("Stock")} {n1(m.quantity)} {m.unit || unitOf(m.kind)}</span>
      <span>{tr("Besoin estimé")} {m.demand===null?"—":n1(m.demand)} {m.unit || unitOf(m.kind)}</span>
      {m.demand>m.quantity && <Badge tone="err">−{n1(m.demand-m.quantity)} {m.unit || unitOf(m.kind)}</Badge>}
      {!!m.unknown && <Badge tone="warn">{tr("Estimation incomplète")}</Badge>}
    </div>)}
    <div className="muted small">{tr("Lignes sans matériau")} · {data.unassigned}</div>
  </details>;
}

function Materials() {
  const [kind, setKind] = useState<"all" | "resin" | "filament">("all");
  const { data, error, loading, reload } = useLoad(() => get(`/materials${kind === "all" ? "" : `?kind=${kind}`}`), [kind]);
  const [edit, setEdit] = useState<any>(null);
  const [detail, setDetail] = useState<number | null>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <Seg value={kind} onChange={setKind} items={[["all", tr("Tous")], ["resin", tr("Résines")], ["filament", tr("Filaments")]]} />
        <span className="spacer" />
        <button className="btn primary" onClick={() => setEdit({})}><Icon name="plus" />{tr("Nouveau matériau")}</button>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : (
        <Card pad={false}>
          {data?.length === 0 ? <Empty icon="flask" title={tr("Aucun matériau")} text={tr("Ajoutez vos résines et filaments avec prix, contenance et seuil d'alerte.")} action={<button className="btn primary" onClick={() => setEdit({})}>{tr("Ajouter")}</button>} /> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>{tr("Matériau")}</th><th>{tr("Type")}</th><th>{tr("Couleur")}</th><th>{tr("Stock")}</th><th>{tr("Prix")}</th><th>{tr("Coût unitaire")}</th><th /></tr></thead>
              <tbody>{data?.map((m: any) => (
                <tr key={m.id} className="clickable" onClick={() => setDetail(m.id)}>
                  <td><strong>{m.brand ? `${m.brand} ` : ""}{m.name}</strong>{m.material_type && <div className="faint small">{m.material_type}</div>}</td>
                  <td>{m.kind === "resin" ? tr("Résine") : tr("Filament{0}", { 0: m.diameter_mm ? ` ${m.diameter_mm} mm` : "" })}</td>
                  <td><span className="row">{m.color_hex && <span className="swatch" style={{ background: m.color_hex }} />}{m.color || (m.color_hex ? "" : "—")}</span></td>
                  <td className="num">{n1(m.quantity)} {unitOf(m.kind)} {lowStock(m) && <Badge tone="warn">{tr("bas")}</Badge>}</td>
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
  ["youngs_modulus_mpa", tr("Module d'Young (MPa)")], ["poisson_ratio", tr("Coef. de Poisson")], ["tensile_strength_mpa", tr("Résistance traction (MPa)")],
  ["elongation_pct", tr("Allongement rupture (%)")], ["hdt_c", tr("HDT (°C)")], ["shore_hardness", tr("Dureté Shore")],
  ["print_temp_c", tr("Temp. d'impression (°C)")], ["bed_temp_c", tr("Temp. plateau (°C)")], ["exposure_s", tr("Exposition normale (s)")], ["bottom_exposure_s", tr("Exposition couches de base (s)")],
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
  }, isNew ? tr("Matériau ajouté") : tr("Matériau mis à jour"));
  return (
    <Modal title={isNew ? tr("Nouveau matériau") : `${material.brand || ""} ${material.name}`} onClose={onClose} wide footer={<>
      {!isNew && <button className="btn danger" onClick={() => setDel(true)}><Icon name="trash" />{tr("Supprimer")}</button>}
      <span className="spacer" /><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="form-grid">
          <Field label={tr("Type")}><select value={f.kind} disabled={!isNew} onChange={(e) => set("kind", e.target.value)}><option value="resin">{tr("Résine")}</option><option value="filament">{tr("Filament")}</option></select></Field>
          <Field label={tr("Matière")} hint={f.kind === "resin" ? tr("ex. Standard, ABS-like, Tough, Water washable") : tr("ex. PLA, PETG, ABS, TPU 95A")}><input value={f.material_type || ""} onChange={(e) => set("material_type", e.target.value)} /></Field>
          <Field label={tr("Marque")}><input value={f.brand || ""} onChange={(e) => set("brand", e.target.value)} /></Field>
          <Field label={tr("Nom")}><input value={f.name || ""} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label={tr("Couleur")}><div className="row"><input value={f.color || ""} onChange={(e) => set("color", e.target.value)} /><input type="color" value={f.color_hex || "#888888"} onChange={(e) => set("color_hex", e.target.value)} /></div></Field>
          {f.kind === "filament" ? <Field label={tr("Diamètre (mm)")}><NumInput value={f.diameter_mm} onChange={(v) => set("diameter_mm", v)} /></Field> : <div />}
          <Field label={tr("Prix d'un conditionnement")}><NumInput value={f.price} onChange={(v) => set("price", v)} /></Field>
          <Field label={tr("Contenance ({0})", { 0: u })} hint={f.kind === "resin" ? tr("ex. 1000 ml") : tr("ex. 1000 g")}><NumInput value={f.package_size} onChange={(v) => set("package_size", v)} /></Field>
          <Field label={tr("Densité (g/cm³)")} hint={tr("Fiche technique — nécessaire pour convertir un volume en grammes")}><NumInput value={f.density_g_cm3} onChange={(v) => set("density_g_cm3", v)} /></Field>
          <Field label={tr("Stock actuel ({0})", { 0: u })} hint={isNew ? tr("Stock initial") : tr("Une correction crée un mouvement d'inventaire")}><NumInput value={f.quantity} onChange={(v) => set("quantity", v ?? 0)} /></Field>
          <Field label={tr("Seuil d'alerte ({0})", { 0: u })}><NumInput value={f.low_stock_threshold} onChange={(v) => set("low_stock_threshold", v)} /></Field>
        </div>
        <h3>{tr("Caractéristiques techniques (fiche fabricant)")}</h3>
        <div className="form-grid">
          {PROP_FIELDS.filter(([k]) => f.kind === "resin" ? !["print_temp_c", "bed_temp_c"].includes(k) : !["exposure_s", "bottom_exposure_s"].includes(k)).map(([k, l]) => (
            <Field key={k} label={l}><NumInput value={f.properties?.[k]} onChange={(v) => setProp(k, v)} /></Field>
          ))}
        </div>
        <Field label={tr("Notes")}><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} /></Field>
      </div>
      {del_ && <Confirm title={tr("Supprimer le matériau")} danger confirmLabel={tr("Supprimer")} text={tr("Le matériau et ses mouvements de stock seront supprimés. Les impressions liées sont conservées.")} onConfirm={async () => { await del(`/materials/${material.id}`); onClose(); }} onClose={() => setDel(false)} />}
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
    <Modal title={`${m.brand || ""} ${m.name}`} onClose={onClose} wide footer={<button className="btn" onClick={() => onEdit(m)}><Icon name="edit" />{tr("Modifier la fiche")}</button>}>
      <div className="grid cols-2">
        <div className="stack">
          <div className="row"><span className="stat" style={{ padding: 0 }}><span className="label">{tr("Stock")}</span><div className="value">{n1(m.quantity)} {u}</div></span>{lowStock(m) && <Badge tone="warn">{tr("sous le seuil")}</Badge>}</div>
          <Card title={tr("Mouvement de stock")}>
            <div className="stack">
              <div className="row"><NumInput value={adj.delta} onChange={(v) => setAdj({ ...adj, delta: v })} placeholder={`± ${u}`} /><button className="btn sm" onClick={() => setAdj({ ...adj, delta: m.package_size || null, reason: adj.reason || tr("Nouveau conditionnement") })} disabled={!m.package_size}>{tr("+1 conditionnement")}</button></div>
              <input placeholder={tr("Motif (ex. Réception, perte, recyclage)")} value={adj.reason} onChange={(e) => setAdj({ ...adj, reason: e.target.value })} />
              <button className="btn primary" disabled={busy || !adj.delta || !adj.reason.trim()} onClick={() => run(async () => { await post(`/materials/${id}/stock`, adj); setAdj({ delta: null, reason: "" }); reload(); }, tr("Stock mis à jour"))}>{tr("Enregistrer le mouvement")}</button>
            </div>
          </Card>
          {m.kind === "filament" && <SlicerLink material={m} />}
          {Object.keys(m.properties || {}).length > 0 && <Card title={tr("Caractéristiques")}><dl className="kv small">{Object.entries(m.properties).map(([k, v]: any) => <Fragment2 key={k} k={PROP_FIELDS.find(([x]) => x === k)?.[1] || k} v={String(v)} />)}</dl></Card>}
        </div>
        <div className="stack">
          <h3>{tr("Historique des mouvements")}</h3>
          <div className="card" style={{ maxHeight: 320, overflowY: "auto" }}>
            {m.movements.length === 0 ? <Empty title={tr("Aucun mouvement")} /> : m.movements.map((mv: any) => (
              <div key={mv.id} className="list-item small"><span className="num" style={{ color: mv.delta < 0 ? "var(--err)" : "var(--ok)", minWidth: 70 }}>{mv.delta > 0 ? "+" : ""}{n1(mv.delta)} {u}</span><span className="truncate" style={{ flex: 1 }}>{mv.reason}</span><span className="faint nowrap">{dateTime(mv.ts)}</span></div>
            ))}
          </div>
          <h3>{tr("Profils associés")}</h3>
          {m.profiles.length === 0 ? <div className="faint small">{tr("Aucun profil.")}</div> : m.profiles.map((p: any) => <div key={p.id} className="small">{p.name}</div>)}
        </div>
      </div>
    </Modal>
  );
}

// loaded only when a preset is picked (the Slicing page carries the 3D layer preview)
const PresetPicker = lazy(() => import("./Slicing").then((m) => ({ default: m.PresetPicker })));

/** The OrcaSlicer filament preset used for this material when slicing: chosen here, kept in one place. */
function SlicerLink({ material }: { material: any }) {
  const { data: links, reload } = useLoad(() => get(`/slicing/orca/links/material/${material.id}`).catch(() => null), [material.id], false);
  const { data: engines } = useLoad(() => get("/slicing/engines").catch(() => []), [], false);
  const [picking, setPicking] = useState(false);
  const [sug, setSug] = useState<string[]>([]);
  const ready = (engines || []).some((e: any) => e.id === "orca" && e.compatible);
  if (!ready) return null;
  const cur = links?.filament;
  const open = async () => {
    setPicking(true);
    get(`/slicing/orca/suggest?material_id=${material.id}`).then((r) => setSug(r.filament || [])).catch(() => setSug([]));
  };
  const set = async (ref: string | null) => {
    await put(`/slicing/orca/links/material/${material.id}`, { presets: { filament: ref } });
    setPicking(false); reload();
  };
  return (
    <Card title={tr("Tranchage (OrcaSlicer)")}>
      <div className="stack" style={{ gap: 8 }}>
        <div className="row between" style={{ gap: 8 }}>
          <span className="small truncate">{cur?.name ? <>{tr("Profil filament :")} <strong>{cur.name}</strong></> : <span className="faint">{tr("Aucun profil filament lié : il sera proposé d'après le type du matériau.")}</span>}</span>
          <span className="row" style={{ gap: 4 }}>
            <button className="btn sm" onClick={open}>{cur ? tr("Changer") : tr("Choisir")}</button>
            {cur && <button className="btn ghost sm" onClick={() => set(null)}>{tr("Retirer")}</button>}
          </span>
        </div>
        <div className="faint small">{tr("La fiche du matériau reste la référence pour le stock, le prix, la couleur, le diamètre et la densité (transmis à OrcaSlicer à chaque tranchage) ; le profil filament donne les températures et les vitesses.")}</div>
      </div>
      {picking && <Suspense fallback={null}><PresetPicker type="filament" value={cur?.ref || null} suggestions={sug} printos={[]} onPick={(ref) => set(ref)} onClose={() => setPicking(false)} /></Suspense>}
    </Card>
  );
}

function Fragment2({ k, v }: { k: string; v: string }) { return <><dt>{k}</dt><dd>{v}</dd></>; }

function Consumables() {
  const { data, error, loading, reload } = useLoad(() => get("/consumables"));
  const [edit, setEdit] = useState<any>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}><span className="muted small">{tr("IPA, gants, films FEP, buses, papier… Les quantités « par impression » sont ajoutées au calcul de coût.")}</span><span className="spacer" /><button className="btn primary" onClick={() => setEdit({})}><Icon name="plus" />{tr("Nouveau consommable")}</button></div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : <Card pad={false}>{data?.length === 0 ? <Empty icon="box" title={tr("Aucun consommable")} /> : (
        <table className="table"><thead><tr><th>{tr("Nom")}</th><th>{tr("Stock")}</th><th>{tr("Coût unitaire")}</th><th>{tr("Par impression résine")}</th><th>{tr("Par impression FDM")}</th></tr></thead>
          <tbody>{data?.map((c: any) => <tr key={c.id} className="clickable" onClick={() => setEdit(c)}>
            <td><strong>{c.name}</strong></td><td className="num">{n1(c.quantity)} {c.unit} {lowStock(c) && <Badge tone="warn">{tr("bas")}</Badge>}</td><td className="num">{money(c.unit_cost)} / {c.unit}</td><td className="num">{c.per_print_resin || "—"}</td><td className="num">{c.per_print_fdm || "—"}</td>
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
  }, tr("Enregistré"));
  return (
    <Modal title={isNew ? tr("Nouveau consommable") : c.name} onClose={onClose} footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="form-grid">
        <Field label={tr("Nom")} full><input value={f.name || ""} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label={tr("Unité")} hint={tr("ex. ml, paire, u, m")}><input value={f.unit} onChange={(e) => set("unit", e.target.value)} /></Field>
        <Field label={tr("Coût par unité")}><NumInput value={f.unit_cost} onChange={(v) => set("unit_cost", v ?? 0)} /></Field>
        <Field label={tr("Stock")}><NumInput value={f.quantity} onChange={(v) => set("quantity", v ?? 0)} /></Field>
        <Field label={tr("Seuil d'alerte")}><NumInput value={f.low_stock_threshold} onChange={(v) => set("low_stock_threshold", v)} /></Field>
        <Field label={tr("Utilisé par impression résine")}><NumInput value={f.per_print_resin} onChange={(v) => set("per_print_resin", v ?? 0)} /></Field>
        <Field label={tr("Utilisé par impression FDM")}><NumInput value={f.per_print_fdm} onChange={(v) => set("per_print_fdm", v ?? 0)} /></Field>
        <Field label={tr("Notes")} full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} /></Field>
      </div>
      {d && <Confirm title={tr("Supprimer")} danger text={tr("Supprimer ce consommable ?")} onConfirm={async () => { await del(`/consumables/${c.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}

function Profiles({printer}: {printer:string}) {
  const { data, error, reload } = useLoad(() => get(printer ? `/profiles?printer_id=${printer}` : "/profiles"), [printer]);
  const { data: printers } = useLoad(() => get("/printers"));
  const { data: materials } = useLoad(() => get("/materials"));
  const [edit, setEdit] = useState<any>(null);
  const pname = (id: number) => printers?.find((p: any) => p.id === id)?.name;
  const mname = (id: number) => { const m = materials?.find((x: any) => x.id === id); return m ? `${m.brand || ""} ${m.name}`.trim() : undefined; };
  return (
    <>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <select aria-label={tr("Imprimante")} style={{maxWidth:220}} value={printer} onChange={e => go("inventory/profiles" + (e.target.value ? `?printer=${e.target.value}` : ""))}>
          <option value="">{tr("Toutes les imprimantes")}</option>
          {printers?.map((p:any) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <span className="muted small">{tr("Un profil associe des paramètres validés à une machine et/ou un matériau.")}</span><span className="spacer" /><button className="btn primary" onClick={() => setEdit({ printer_id: Number(printer) || null, params: {} })}><Icon name="plus" />{tr("Nouveau profil")}</button></div>
      <div className="callout small" style={{ marginBottom: 12 }}>{tr("Pour le FDM, le tranchage utilise les profils OrcaSlicer (machine, impression, filament), choisis dans la page Tranchage ou liés à chaque imprimante et matériau. Les profils ci-dessous notent des paramètres de référence (résine, réglages validés) ; ils ne sont pas transmis à OrcaSlicer.")}</div>
      <ErrorBox error={error} />
      <Card pad={false}>{data?.length === 0 ? <Empty icon="layers" title={tr("Aucun profil")} /> : (
        <div className="table-wrap"><table className="table"><thead><tr><th>{tr("Profil")}</th><th>{tr("Imprimante")}</th><th>{tr("Matériau")}</th><th>{tr("Paramètres")}</th></tr></thead>
          <tbody>{data?.map((p: any) => <tr key={p.id} className="clickable" onClick={() => setEdit(p)}><td><strong>{p.name}</strong></td><td>{pname(p.printer_id) || "—"}</td><td>{mname(p.material_id) || "—"}</td><td className="mono small truncate" style={{ maxWidth: 380 }}>{Object.entries(p.params || {}).map(([k, v]) => `${k}=${v}`).join("  ")}</td></tr>)}</tbody></table></div>)}</Card>
      {edit && <ProfileForm p={edit} printers={printers || []} materials={materials || []} onClose={() => { setEdit(null); reload(); }} />}
    </>
  );
}

const PARAM_PRESETS: Record<string, [string, string][]> = {
  resin: [["layer_height_mm", tr("Hauteur de couche (mm)")], ["exposure_s", tr("Exposition (s)")], ["bottom_exposure_s", tr("Exposition base (s)")], ["bottom_layers", tr("Couches de base")], ["lift_distance_mm", tr("Levée (mm)")], ["lift_speed_mm_min", tr("Vitesse de levée (mm/min)")], ["light_off_delay_s", tr("Délai lumière éteinte (s)")]],
  fdm: [["layer_height_mm", tr("Hauteur de couche (mm)")], ["nozzle_mm", tr("Buse (mm)")], ["nozzle_temp_c", tr("Temp. buse (°C)")], ["bed_temp_c", tr("Temp. plateau (°C)")], ["speed_mm_s", tr("Vitesse (mm/s)")], ["retraction_mm", tr("Rétraction (mm)")], ["infill_pct", tr("Remplissage (%)")]],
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
  }, tr("Profil enregistré"));
  return (
    <Modal title={isNew ? tr("Nouveau profil") : p.name} onClose={onClose} wide footer={<>{!isNew && <button className="btn danger" onClick={() => setD(true)}><Icon name="trash" /></button>}<span className="spacer" /><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="form-grid">
          <Field label={tr("Nom")} full><input value={f.name || ""} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label={tr("Imprimante")}><select value={f.printer_id || ""} onChange={(e) => setF({ ...f, printer_id: e.target.value ? Number(e.target.value) : null })}><option value="">—</option>{printers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          <Field label={tr("Matériau")}><select value={f.material_id || ""} onChange={(e) => setF({ ...f, material_id: e.target.value ? Number(e.target.value) : null })}><option value="">—</option>{materials.map((m) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        </div>
        <h3>{tr("Paramètres ({0})", { 0: kind === "resin" ? tr("résine") : "FDM" })}</h3>
        <div className="form-grid">
          {PARAM_PRESETS[kind].map(([k, l]) => <Field key={k} label={l}><NumInput value={f.params[k]} onChange={(v) => setParam(k, v)} /></Field>)}
          {Object.entries(f.params).filter(([k]) => !known.includes(k)).map(([k, v]: any) => <Field key={k} label={k}><div className="row"><input value={v} onChange={(e) => setParam(k, e.target.value)} /><button className="btn ghost icon sm" onClick={() => setParam(k, null)}><Icon name="x" size={14} /></button></div></Field>)}
        </div>
        <div className="row"><input placeholder={tr("Autre paramètre (nom)")} value={extraKey} onChange={(e) => setExtraKey(e.target.value)} style={{ maxWidth: 260 }} /><button className="btn sm" disabled={!extraKey.trim()} onClick={() => { setParam(extraKey.trim(), ""); setF((o: any) => ({ ...o, params: { ...o.params, [extraKey.trim()]: "" } })); setExtraKey(""); }}>{tr("Ajouter")}</button></div>
        <Field label={tr("Notes")}><textarea value={f.notes || ""} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
      </div>
      {d && <Confirm title={tr("Supprimer le profil")} danger text={tr("Supprimer ce profil ?")} onConfirm={async () => { await del(`/profiles/${p.id}`); onClose(); }} onClose={() => setD(false)} />}
    </Modal>
  );
}
