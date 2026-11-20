import { useState } from "react";
import { api, del, fileUrl, get, patch, upload } from "../lib/api";
import { bytes, date, n2, num } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Viewer } from "../three/Viewer";
import { Badge, Confirm, Empty, ErrorBox, Field, FilePick, Loading, Modal, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const PAGE = 48;

export default function Library() {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [page, setPage] = useState(0);
  const { data, error, loading, reload } = useLoad(() => get(`/models?limit=${PAGE}&offset=${page * PAGE}${q ? `&q=${encodeURIComponent(q)}` : ""}${cat ? `&category=${encodeURIComponent(cat)}` : ""}`), [q, cat, page]);
  const { data: cats } = useLoad(() => get("/models/categories"));
  const [edit, setEdit] = useState<any>(null);
  const [uploading, setUploading] = useState<string | null>(null);

  const onFiles = async (files: File[]) => {
    for (const f of files) {
      setUploading(f.name);
      try {
        const m = await upload("/models", f, { name: f.name.replace(/\.[^.]+$/, ""), category: cat });
        if (m.duplicate_of) toast("info", "Fichier identique déjà présent", `Même contenu que le modèle #${m.duplicate_of}`);
        try {
          const png = await Viewer.thumbnail(await f.arrayBuffer(), m.file_format);
          await api(`/models/${m.id}/thumbnail`, { method: "PUT", raw: png });
        } catch { /* thumbnail optional */ }
      } catch (e: any) {
        toast("error", `Import de ${f.name} impossible`, e.message);
      }
    }
    setUploading(null);
    reload();
  };

  return (
    <>
      <div className="page-head">
        <h1>Bibliothèque</h1>
        <span className="faint">{data?.total ?? ""} modèle(s)</span>
        <span className="spacer" />
        <FilePick accept=".stl,.obj,.3mf" multiple onFiles={onFiles} className="btn primary">{uploading ? <><span className="spinner" />{uploading}</> : <><Icon name="upload" />Importer</>}</FilePick>
      </div>
      <div className="row wrap" style={{ marginBottom: 14 }}>
        <input style={{ maxWidth: 320 }} placeholder="Rechercher nom, tag, description…" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
        <select style={{ maxWidth: 220 }} value={cat} onChange={(e) => { setCat(e.target.value); setPage(0); }}>
          <option value="">Toutes les catégories</option>
          {cats?.map((c: any) => <option key={c.category} value={c.category}>{c.category} ({c.n})</option>)}
        </select>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : data?.items.length === 0 ? (
        <div className="card"><Empty icon="library" title={q || cat ? "Aucun résultat" : "Bibliothèque vide"} text="Importez vos fichiers STL, OBJ ou 3MF. Ils sont stockés localement et dédoublonnés." /></div>
      ) : (
        <div className="grid auto" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))" }}>
          {data?.items.map((m: any) => (
            <div key={m.id} className="card model-card" onClick={() => setEdit(m)}>
              <div className="thumb">{m.thumbnail_path ? <img src={fileUrl(`/models/${m.id}/thumbnail`) + `&v=${m.updated_at}`} alt="" loading="lazy" /> : <Icon name="cube" size={32} />}</div>
              <div style={{ padding: "10px 12px" }} className="stack">
                <div className="row between" style={{ gap: 6 }}><strong className="truncate">{m.name}</strong>{m.stats?.score != null && <Badge tone={m.stats.printable ? "ok" : "warn"}>{m.stats.score}</Badge>}</div>
                <div className="faint small row" style={{ gap: 6 }}><span>{m.file_format.toUpperCase()}</span><span>{bytes(m.file_size)}</span>{m.category && <span className="truncate">· {m.category}</span>}</div>
                {m.stats?.dimensions_mm && <div className="faint small num">{m.stats.dimensions_mm.map((d: number) => n2(d)).join(" × ")} mm</div>}
              </div>
            </div>
          ))}
        </div>
      )}
      {data && data.total > PAGE && (
        <div className="row" style={{ justifyContent: "center", marginTop: 16 }}>
          <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Précédent</button>
          <span className="small muted">Page {page + 1} / {Math.ceil(data.total / PAGE)}</span>
          <button className="btn sm" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>Suivant</button>
        </div>
      )}
      {edit && <ModelModal model={edit} onClose={() => { setEdit(null); reload(); }} />}
    </>
  );
}

function ModelModal({ model, onClose }: { model: any; onClose: () => void }) {
  const [f, setF] = useState({ name: model.name, category: model.category || "", source: model.source || "", source_url: model.source_url || "", license: model.license || "", description: model.description || "", tags: (model.tags || []).join(", ") });
  const [deleting, setDeleting] = useState(false);
  const { busy, run } = useAsync();
  const set = (k: string, v: string) => setF((o) => ({ ...o, [k]: v }));
  const save = () => run(async () => {
    await patch(`/models/${model.id}`, { ...f, category: f.category || null, tags: String(f.tags).split(",").map((t: string) => t.trim()).filter(Boolean) });
    onClose();
  }, "Modèle mis à jour");
  return (
    <Modal title={model.name} onClose={onClose} wide footer={<>
      <button className="btn danger" onClick={() => setDeleting(true)}><Icon name="trash" />Supprimer</button>
      <span className="spacer" />
      <a className="btn" href={fileUrl(`/models/${model.id}/file`)} download><Icon name="download" />Télécharger</a>
      <button className="btn" onClick={() => go(`studio?model=${model.id}`)}><Icon name="cube" />Ouvrir dans 3D Studio</button>
      <button className="btn primary" disabled={busy} onClick={save}>Enregistrer</button>
    </>}>
      <div className="grid cols-2">
        <div className="stack">
          <div className="thumb" style={{ borderRadius: 8, border: "1px solid var(--border)" }}>{model.thumbnail_path ? <img src={fileUrl(`/models/${model.id}/thumbnail`)} alt="" /> : <Icon name="cube" size={40} />}</div>
          <dl className="kv small">
            <dt>Fichier</dt><dd className="truncate">{model.file_name}</dd>
            <dt>Taille</dt><dd>{bytes(model.file_size)}</dd>
            <dt>Ajouté le</dt><dd>{date(model.created_at)}</dd>
            {model.stats?.volume_cm3 != null && <><dt>Volume</dt><dd>{num(model.stats.volume_cm3, 3)} cm³</dd></>}
            {model.stats?.triangles != null && <><dt>Triangles</dt><dd>{model.stats.triangles.toLocaleString("fr-FR")}</dd></>}
            <dt>SHA-256</dt><dd className="mono truncate" title={model.sha256}>{model.sha256?.slice(0, 16)}…</dd>
          </dl>
        </div>
        <div className="stack">
          <Field label="Nom"><input value={f.name} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label="Catégorie"><input value={f.category} onChange={(e) => set("category", e.target.value)} placeholder="ex. Figurines, Pièces techniques" /></Field>
          <Field label="Tags (séparés par des virgules)"><input value={f.tags} onChange={(e) => set("tags", e.target.value)} /></Field>
          <div className="form-grid">
            <Field label="Source"><input value={f.source} onChange={(e) => set("source", e.target.value)} placeholder="ex. Printables, création" /></Field>
            <Field label="Licence"><input value={f.license} onChange={(e) => set("license", e.target.value)} placeholder="ex. CC BY-NC 4.0" /></Field>
          </div>
          <Field label="URL source"><input value={f.source_url} onChange={(e) => set("source_url", e.target.value)} /></Field>
          <Field label="Description"><textarea value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
        </div>
      </div>
      {deleting && <Confirm title="Supprimer le modèle" danger confirmLabel="Supprimer" text="Le fichier, sa miniature et son analyse seront supprimés. Les impressions liées sont conservées." onConfirm={async () => { await del(`/models/${model.id}`); onClose(); }} onClose={() => setDeleting(false)} />}
    </Modal>
  );
}
