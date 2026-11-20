import { useEffect, useRef, useState } from "react";
import { del, fileUrl, get, patch, post, upload } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Confirm, Empty, Field, Markdown, Modal, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const TOOL_LABEL: Record<string, string> = {
  search_workshop: "Recherche dans l'atelier", list_printers: "Lecture des imprimantes", get_printer: "Lecture d'une imprimante",
  list_materials: "Lecture de l'inventaire", list_consumables: "Lecture des consommables", get_print_history: "Lecture de l'historique",
  get_print: "Lecture d'une impression", view_print_photos: "Examen des photos", get_statistics: "Statistiques", list_models: "Bibliothèque",
  analyze_mesh: "Analyse géométrique", calculate_cost: "Calcul de coût", simulation_status: "Outils de simulation", run_simulation: "Simulation FEA",
  load_skill: "Compétence chargée", list_memory: "Lecture de la mémoire", update_material_stock: "Mise à jour du stock", create_material: "Création de matériau",
  update_material: "Modification de matériau", create_print_record: "Création de fiche d'impression", update_print_record: "Modification de fiche",
  add_model_to_library: "Ajout à la bibliothèque", create_profile: "Création de profil", remember: "Mémorisation", forget_memory: "Suppression de mémoire",
  printer_command: "Commande imprimante",
};

export default function Assistant({ id }: { id?: number }) {
  const { data: convs, reload } = useLoad(() => get("/assistant/conversations"));
  const { data: settings } = useLoad(() => get("/settings"), [], false);
  const [panel, setPanel] = useState<null | "memory" | "skills">(() => (window.location.hash.includes("memory=1") ? "memory" : null));
  const { run } = useAsync();
  const newConv = () => run(async () => { const c = await post("/assistant/conversations"); reload(); go(`assistant/${c.id}`); });
  const ai = settings?.ai;
  const usable = ai?.providers?.filter((p: any) => p.enabled && p.model && (p.type === "openai_compatible" || p.api_key?.configured));
  return (
    <div className="chat">
      <aside className="chat-list">
        <div style={{ padding: 12, display: "flex", gap: 6 }}>
          <button className="btn primary" style={{ flex: 1 }} onClick={newConv}><Icon name="plus" />Nouvelle</button>
          <button className="btn icon" title="Mémoire technique" onClick={() => setPanel("memory")}><Icon name="brain" /></button>
          <button className="btn icon" title="Compétences" onClick={() => setPanel("skills")}><Icon name="layers" /></button>
        </div>
        {convs?.length === 0 && <div className="faint small" style={{ padding: "0 14px" }}>Aucune conversation.</div>}
        {convs?.map((c: any) => (
          <div key={c.id} className={`item ${id === c.id ? "sel" : ""}`} onClick={() => go(`assistant/${c.id}`)}>
            <div className="row"><span className="truncate" style={{ flex: 1 }}>{c.title}</span>{c.pending && <span className="dot warn" title="Action en attente" />}</div>
            <div className="faint small">{ago(c.updated_at)}</div>
          </div>
        ))}
      </aside>
      <div className="chat-main">
        {ai && usable?.length === 0 && <div className="callout warn" style={{ margin: 12 }}>Aucun fournisseur d'IA n'est prêt (clé API ou modèle manquant). <a href="#/settings/ai">Configurer</a></div>}
        {id ? <Conversation key={id} id={id} providers={ai?.providers || []} defaultProvider={ai?.default_provider} onChange={reload} /> : (
          <Empty icon="chat" title="Assistant technique" text="Diagnostic, réglages, matériaux, analyse de modèles, coûts : l'assistant s'appuie sur les données réelles de votre atelier. Les actions qui modifient l'atelier vous sont toujours soumises." action={<button className="btn primary" onClick={newConv}>Démarrer une conversation</button>} />
        )}
      </div>
      {panel === "memory" && <MemoryPanel onClose={() => setPanel(null)} />}
      {panel === "skills" && <SkillsPanel onClose={() => setPanel(null)} />}
    </div>
  );
}

function Conversation({ id, providers, defaultProvider, onChange }: { id: number; providers: any[]; defaultProvider?: string; onChange: () => void }) {
  const [conv, setConv] = useState<any>(null);
  const [text, setText] = useState(() => { const d = sessionStorage.getItem(`printos.draft.${id}`); if (d) sessionStorage.removeItem(`printos.draft.${id}`); return d || ""; });
  const [atts, setAtts] = useState<any[]>([]);
  const [sending, setSending] = useState(false);
  const [provider, setProvider] = useState<string>("");
  const [renaming, setRenaming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const lastEvent = useStore((s) => s.lastEvent);

  const load = async () => { const c = await get(`/assistant/conversations/${id}`); setConv(c); setProvider((p) => p || c.provider_id || defaultProvider || ""); };
  useEffect(() => { load().catch((e) => toast("error", "Conversation", e.message)); /* eslint-disable-next-line */ }, [id]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [conv?.messages?.length, sending]);
  useEffect(() => { /* keep display fresh while the agent works (messages are also pushed over SSE) */ }, [lastEvent]);

  const send = async () => {
    if (!text.trim() || sending) return;
    setSending(true);
    const body = { text, attachment_ids: atts.map((a) => a.id), provider_id: provider || undefined };
    setConv((c: any) => ({ ...c, messages: [...c.messages, { id: -1, role: "user", content: { text, attachments: atts.map((a) => ({ name: a.file_name })) } }] }));
    setText(""); setAtts([]);
    try {
      await post(`/assistant/conversations/${id}/messages`, body);
    } catch (e: any) {
      toast("error", "Assistant", e.message);
      setText(body.text);
    } finally {
      await load(); setSending(false); onChange();
    }
  };

  const decide = async (decisions: Record<string, boolean>) => {
    setSending(true);
    try { await post(`/assistant/conversations/${id}/decide`, { decisions }); } catch (e: any) { toast("error", "Assistant", e.message); } finally { await load(); setSending(false); onChange(); }
  };

  const attach = async (files: File[]) => {
    for (const f of files) {
      try { const a = await upload(`/assistant/attachments?conversation_id=${id}`, f); setAtts((x) => [...x, a]); } catch (e: any) { toast("error", "Pièce jointe", e.message); }
    }
  };

  if (!conv) return <div className="row muted" style={{ padding: 20 }}><span className="spinner" />Chargement…</div>;
  const lastConfirmIdx = conv.messages.map((m: any) => m.role).lastIndexOf("confirm");
  return (
    <>
      <div className="row" style={{ padding: "10px 16px", borderBottom: "1px solid var(--border)", background: "var(--surface)" }}>
        <strong className="truncate" style={{ flex: 1 }}>{conv.title}</strong>
        <select value={provider} onChange={(e) => setProvider(e.target.value)} style={{ maxWidth: 240 }} aria-label="Fournisseur IA">
          {providers.filter((p) => p.enabled).map((p) => <option key={p.id} value={p.id}>{p.name}{p.model ? ` — ${p.model}` : " (modèle non défini)"}</option>)}
        </select>
        <button className="btn ghost icon sm" onClick={() => setRenaming(true)} aria-label="Renommer"><Icon name="edit" size={15} /></button>
        <button className="btn ghost icon sm" onClick={() => setDeleting(true)} aria-label="Supprimer"><Icon name="trash" size={15} /></button>
      </div>
      <div className="messages" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); attach(Array.from(e.dataTransfer.files)); }}>
        {conv.messages.length === 0 && <div className="faint small" style={{ textAlign: "center", marginTop: 40 }}>Posez une question, joignez une photo d'impression, un fichier STL ou un document technique.</div>}
        {conv.messages.map((m: any, i: number) => <Message key={m.id + "-" + i} m={m} pending={i === lastConfirmIdx ? conv.pending : null} onDecide={decide} busy={sending} />)}
        {sending && <div className="msg tool"><span className="spinner" />L'assistant travaille…</div>}
        <div ref={bottom} />
      </div>
      <div className="composer">
        {atts.length > 0 && <div className="chips">{atts.map((a) => <span key={a.id} className="chip"><Icon name="paperclip" size={13} />{a.file_name}<button className="btn ghost icon sm" onClick={() => setAtts((x) => x.filter((y) => y.id !== a.id))}><Icon name="x" size={12} /></button></span>)}</div>}
        <div className="row" style={{ alignItems: "flex-end" }}>
          <button className="btn icon" onClick={() => fileRef.current?.click()} aria-label="Joindre"><Icon name="paperclip" /></button>
          <input ref={fileRef} type="file" hidden multiple onChange={(e) => { attach(Array.from(e.target.files || [])); e.target.value = ""; }} />
          <textarea value={text} placeholder={conv.pending ? "Confirmez ou refusez l'action proposée ci-dessus." : "Votre message… (Entrée pour envoyer, Maj+Entrée pour une nouvelle ligne)"} disabled={!!conv.pending}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
          <button className="btn primary icon" onClick={send} disabled={sending || !text.trim() || !!conv.pending} aria-label="Envoyer"><Icon name="send" /></button>
        </div>
      </div>
      {renaming && <RenameModal title={conv.title} onClose={() => setRenaming(false)} onSave={async (t) => { await patch(`/assistant/conversations/${id}`, { title: t }); await load(); onChange(); }} />}
      {deleting && <Confirm title="Supprimer la conversation" danger confirmLabel="Supprimer" text="La conversation et son historique seront supprimés." onConfirm={async () => { await del(`/assistant/conversations/${id}`); onChange(); go("assistant"); }} onClose={() => setDeleting(false)} />}
    </>
  );
}

function Message({ m, pending, onDecide, busy }: { m: any; pending: any; onDecide: (d: Record<string, boolean>) => void; busy: boolean }) {
  const c = m.content || {};
  if (m.role === "user") return (
    <div className="msg user"><div style={{ whiteSpace: "pre-wrap" }}>{c.text}</div>
      {c.attachments?.length > 0 && <div className="chips" style={{ marginTop: 6, marginBottom: 0 }}>{c.attachments.map((a: any, i: number) => a.mime?.startsWith("image/") && a.id ? <img key={i} src={fileUrl(`/assistant/attachments/${a.id}`)} alt={a.name} style={{ maxHeight: 120, borderRadius: 6 }} /> : <span key={i} className="chip"><Icon name="paperclip" size={13} />{a.name}</span>)}</div>}
    </div>
  );
  if (m.role === "assistant") return (
    <div className="msg assistant">
      <Markdown text={c.text || ""} />
      {m.meta?.notice && <div className="callout warn small" style={{ marginTop: 6 }}>{m.meta.notice}</div>}
      <div className="meta">{m.meta?.model && <span>{m.meta.model}</span>}{m.meta?.skills?.length > 0 && <span>Compétences : {m.meta.skills.join(", ")}</span>}<span>{dateTime(m.created_at)}</span></div>
    </div>
  );
  if (m.role === "tool") return (
    <div className="msg tool" title={c.preview}>
      <Icon name={c.error ? "alert" : c.approved === false ? "x" : "check"} size={14} />
      {TOOL_LABEL[c.name] || c.name}{c.approved === true && " (confirmé)"}{c.approved === false && " (refusé)"}{c.error && " — erreur"}
    </div>
  );
  if (m.role === "confirm") return <ConfirmCard calls={c.calls} active={!!pending} onDecide={onDecide} busy={busy} />;
  if (m.role === "error") return <div className="msg error"><Icon name="alert" size={14} /> {c.text}</div>;
  return null;
}

function ConfirmCard({ calls, active, onDecide, busy }: { calls: any[]; active: boolean; onDecide: (d: Record<string, boolean>) => void; busy: boolean }) {
  const [dec, setDec] = useState<Record<string, boolean>>(() => Object.fromEntries(calls.map((c) => [c.id, true])));
  const [details, setDetails] = useState(false);
  return (
    <div className="confirm-card">
      <div className="row"><Icon name="shield" /><strong>{active ? "Confirmation requise" : "Action soumise à confirmation"}</strong></div>
      {calls.map((c) => (
        <div key={c.id} className="call">
          <label className="check"><input type="checkbox" disabled={!active} checked={dec[c.id]} onChange={(e) => setDec({ ...dec, [c.id]: e.target.checked })} /><span>{c.summary}</span></label>
          {details && <pre className="mono small" style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>{c.name} {JSON.stringify(c.input, null, 1)}</pre>}
        </div>
      ))}
      {active && <div className="row" style={{ marginTop: 10 }}>
        <button className="btn ghost sm" onClick={() => setDetails(!details)}>{details ? "Masquer" : "Détails techniques"}</button><span className="spacer" />
        <button className="btn" disabled={busy} onClick={() => onDecide(Object.fromEntries(calls.map((c) => [c.id, false])))}>Tout refuser</button>
        <button className="btn primary" disabled={busy} onClick={() => onDecide(dec)}>Valider la sélection</button>
      </div>}
    </div>
  );
}

function RenameModal({ title, onClose, onSave }: { title: string; onClose: () => void; onSave: (t: string) => Promise<void> }) {
  const [t, setT] = useState(title);
  const { busy, run } = useAsync();
  return <Modal title="Renommer" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Annuler</button><button className="btn primary" disabled={busy || !t.trim()} onClick={() => run(async () => { await onSave(t); onClose(); })}>Enregistrer</button></>}><input value={t} onChange={(e) => setT(e.target.value)} autoFocus /></Modal>;
}

function MemoryPanel({ onClose }: { onClose: () => void }) {
  const { data, reload } = useLoad(() => get("/memory"));
  const [f, setF] = useState({ content: "", category: "général" });
  const [editing, setEditing] = useState<any>(null);
  const { busy, run } = useAsync();
  return (
    <Modal title="Mémoire technique de l'atelier" onClose={onClose} wide>
      <div className="callout small" style={{ marginBottom: 12 }}>Ces informations sont fournies à l'assistant à chaque conversation. L'assistant peut proposer d'en ajouter (avec votre confirmation) ; vous pouvez tout modifier ici.</div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <Field label="Catégorie"><input value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} style={{ width: 160 }} /></Field>
        <Field label="Information"><input value={f.content} onChange={(e) => setF({ ...f, content: e.target.value })} placeholder="ex. La résine X demande 2,8 s d'exposition sur la Saturn" /></Field>
        <button className="btn primary" disabled={busy || !f.content.trim()} onClick={() => run(async () => { await post("/memory", f); setF({ ...f, content: "" }); reload(); })}>Ajouter</button>
      </div>
      <div className="card" style={{ maxHeight: 420, overflowY: "auto" }}>
        {data?.length === 0 ? <Empty icon="brain" title="Mémoire vide" /> : data?.map((m: any) => (
          <div key={m.id} className="list-item">
            <button className="btn ghost icon sm" title={m.pinned ? "Désépingler" : "Épingler (prioritaire)"} onClick={() => run(async () => { await patch(`/memory/${m.id}`, { pinned: !m.pinned }); reload(); })}><Icon name={m.pinned ? "check" : "plus"} size={14} /></button>
            <Badge>{m.category}</Badge>
            {editing?.id === m.id ? <input value={editing.content} onChange={(e) => setEditing({ ...editing, content: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter") run(async () => { await patch(`/memory/${m.id}`, { content: editing.content }); setEditing(null); reload(); }); }} autoFocus />
              : <span style={{ flex: 1 }} onDoubleClick={() => setEditing(m)}>{m.content}</span>}
            <span className="faint small nowrap">{m.source === "assistant" ? "assistant" : "vous"}</span>
            <button className="btn ghost icon sm" onClick={() => setEditing(m)}><Icon name="edit" size={14} /></button>
            <button className="btn ghost icon sm" onClick={() => run(async () => { await del(`/memory/${m.id}`); reload(); })}><Icon name="trash" size={14} /></button>
          </div>
        ))}
      </div>
    </Modal>
  );
}

function SkillsPanel({ onClose }: { onClose: () => void }) {
  const { data } = useLoad(() => get("/assistant/skills"), [], false);
  const [sel, setSel] = useState<string>("");
  const s = data?.find((x: any) => x.name === sel) || data?.[0];
  return (
    <Modal title="Compétences spécialisées" onClose={onClose} wide>
      <div className="callout small" style={{ marginBottom: 12 }}>Sélectionnées automatiquement selon le sujet (mots-clés, photos jointes, fichiers 3D). Pour en ajouter ou en remplacer une, déposez un fichier <code>.md</code> au même format dans le dossier <code>skills</code> des données PRINT OS.</div>
      {data && <Tabs value={s?.name || ""} onChange={setSel} items={data.map((x: any) => [x.name, x.title])} />}
      {s && <div className="stack"><div className="faint small">Source : {s.source === "builtin" ? "intégrée" : "utilisateur"} · Mots-clés : {s.keywords.slice(0, 18).join(", ")}…</div><Markdown text={s.body} /></div>}
    </Modal>
  );
}
