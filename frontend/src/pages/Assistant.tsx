import { useEffect, useRef, useState } from "react";
import { del, fileUrl, get, patch, post, upload } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Confirm, Empty, Field, Markdown, Modal, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr } from "../lib/i18n";

const TOOL_LABEL: Record<string, string> = {
  workshop_insights: tr("Besoins de la file"),
  search_workshop: tr("Recherche dans l'atelier"), list_printers: tr("Lecture des imprimantes"), get_printer: tr("Lecture d'une imprimante"),
  list_materials: tr("Lecture de l'inventaire"), list_consumables: tr("Lecture des consommables"), get_print_history: tr("Lecture de l'historique"),
  get_print: tr("Lecture d'une impression"), view_print_photos: tr("Examen des photos"), get_statistics: tr("Statistiques"), list_models: tr("Bibliothèque"),
  analyze_mesh: tr("Analyse géométrique"), calculate_cost: tr("Calcul de coût"), simulation_status: tr("Outils de simulation"), run_simulation: tr("Simulation FEA"),
  load_skill: tr("Compétence chargée"), list_memory: tr("Lecture de la mémoire"), update_material_stock: tr("Mise à jour du stock"), create_material: tr("Création de matériau"),
  update_material: tr("Modification de matériau"), create_print_record: tr("Création de fiche d'impression"), update_print_record: tr("Modification de fiche"),
  add_model_to_library: tr("Ajout à la bibliothèque"), create_profile: tr("Création de profil"), remember: tr("Mémorisation"), forget_memory: tr("Suppression de mémoire"),
  printer_command: tr("Commande imprimante"),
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
          <button className="btn primary" style={{ flex: 1 }} onClick={newConv}><Icon name="plus" />{tr("Nouvelle")}</button>
          <button className="btn icon" title={tr("Mémoire technique")} onClick={() => setPanel("memory")}><Icon name="brain" /></button>
          <button className="btn icon" title={tr("Compétences")} onClick={() => setPanel("skills")}><Icon name="layers" /></button>
        </div>
        {convs?.length === 0 && <div className="faint small" style={{ padding: "0 14px" }}>{tr("Aucune conversation.")}</div>}
        {convs?.map((c: any) => (
          <div key={c.id} className={`item ${id === c.id ? "sel" : ""}`} onClick={() => go(`assistant/${c.id}`)}>
            <div className="row"><span className="truncate" style={{ flex: 1 }}>{c.title}</span>{c.pending && <span className="dot warn" title={tr("Action en attente")} />}</div>
            <div className="faint small">{ago(c.updated_at)}</div>
          </div>
        ))}
      </aside>
      <div className="chat-main">
        {ai && usable?.length === 0 && <div className="callout warn" style={{ margin: 12 }}>{tr("Aucun fournisseur d'IA n'est prêt (clé API ou modèle manquant).")} <a href="#/settings/ai">{tr("Configurer")}</a></div>}
        {id ? <Conversation key={id} id={id} providers={ai?.providers || []} defaultProvider={ai?.default_provider} onChange={reload} /> : (
          <Empty icon="chat" title={tr("Assistant technique")} text={tr("Diagnostic, réglages, matériaux, analyse de modèles, coûts : l'assistant s'appuie sur les données réelles de votre atelier. Les actions qui modifient l'atelier vous sont toujours soumises.")} action={<button className="btn primary" onClick={newConv}>{tr("Démarrer une conversation")}</button>} />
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
  useEffect(() => { load().catch((e) => toast("error", tr("Conversation"), e.message)); /* eslint-disable-next-line */ }, [id]);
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
      toast("error", tr("Assistant"), e.message);
      setText(body.text);
    } finally {
      await load(); setSending(false); onChange();
    }
  };

  const decide = async (decisions: Record<string, boolean>) => {
    setSending(true);
    try { await post(`/assistant/conversations/${id}/decide`, { decisions }); } catch (e: any) { toast("error", tr("Assistant"), e.message); } finally { await load(); setSending(false); onChange(); }
  };

  const attach = async (files: File[]) => {
    for (const f of files) {
      try { const a = await upload(`/assistant/attachments?conversation_id=${id}`, f); setAtts((x) => [...x, a]); } catch (e: any) { toast("error", tr("Pièce jointe"), e.message); }
    }
  };

  if (!conv) return <div className="row muted" style={{ padding: 20 }}><span className="spinner" />{tr("Chargement…")}</div>;
  const lastConfirmIdx = conv.messages.map((m: any) => m.role).lastIndexOf("confirm");
  return (
    <>
      <div className="row" style={{ padding: "10px 16px", borderBottom: "1px solid var(--border)", background: "var(--surface)" }}>
        <strong className="truncate" style={{ flex: 1 }}>{conv.title}</strong>
        <select value={provider} onChange={(e) => setProvider(e.target.value)} style={{ maxWidth: 240 }} aria-label={tr("Fournisseur IA")}>
          {providers.filter((p) => p.enabled).map((p) => <option key={p.id} value={p.id}>{p.name}{p.model ? ` — ${p.model}` : tr(" (modèle non défini)")}</option>)}
        </select>
        <button className="btn ghost icon sm" onClick={() => setRenaming(true)} aria-label={tr("Renommer")}><Icon name="edit" size={15} /></button>
        <button className="btn ghost icon sm" onClick={() => setDeleting(true)} aria-label={tr("Supprimer")}><Icon name="trash" size={15} /></button>
      </div>
      <div className="messages" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); attach(Array.from(e.dataTransfer.files)); }}>
        {conv.messages.length === 0 && <div className="faint small" style={{ textAlign: "center", marginTop: 40 }}>{tr("Posez une question, joignez une photo d'impression, un fichier STL ou un document technique.")}</div>}
        {!conv.messages.length && !text && <div className="row wrap suggestions">
          {[
            [tr("Diagnostic photo"),tr("Analyse la photo jointe. Distingue les défauts visibles des hypothèses et propose un test par cause probable.")],
            [tr("Tranchage"),tr("Compare les profils, les matériaux et les machines de mon atelier. Signale les incompatibilités et propose des réglages de tranchage à valider.")],
            [tr("Échecs"),tr("Analyse mes impressions échouées des 30 derniers jours par machine et matériau. Cite les fiches et les données manquantes.")],
            [tr("Entretien"),tr("Consulte les compteurs et les échéances. Propose un plan préventif pour les sept prochains jours.")],
            [tr("Bilan hebdomadaire"),tr("Résume les sept derniers jours de production par machine avec les heures, réussites, échecs et consommations déclarées.")],
            [tr("Besoins de la file"),tr("Utilise workshop_insights et les stocks pour estimer les manques en matière et consommables. Précise les hypothèses et les lignes incomplètes.")],
          ].map(([label,prompt])=><button key={label} className="btn sm" onClick={()=>setText(prompt)}>{label}</button>)}
        </div>}
        {conv.messages.map((m: any, i: number) => <Message key={m.id + "-" + i} m={m} pending={i === lastConfirmIdx ? conv.pending : null} onDecide={decide} busy={sending} />)}
        {sending && <div className="msg tool"><span className="spinner" />{tr("L'assistant travaille…")}</div>}
        <div ref={bottom} />
      </div>
      <div className="composer">
        {atts.length > 0 && <div className="chips">{atts.map((a) => <span key={a.id} className="chip"><Icon name="paperclip" size={13} />{a.file_name}<button className="btn ghost icon sm" onClick={() => setAtts((x) => x.filter((y) => y.id !== a.id))}><Icon name="x" size={12} /></button></span>)}</div>}
        <div className="row" style={{ alignItems: "flex-end" }}>
          <button className="btn icon" onClick={() => fileRef.current?.click()} aria-label={tr("Joindre")}><Icon name="paperclip" /></button>
          <input ref={fileRef} type="file" hidden multiple onChange={(e) => { attach(Array.from(e.target.files || [])); e.target.value = ""; }} />
          <textarea value={text} placeholder={conv.pending ? tr("Confirmez ou refusez l'action proposée ci-dessus.") : tr("Votre message… (Entrée pour envoyer, Maj+Entrée pour une nouvelle ligne)")} disabled={!!conv.pending}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
          <button className="btn primary icon" onClick={send} disabled={sending || !text.trim() || !!conv.pending} aria-label={tr("Envoyer")}><Icon name="send" /></button>
        </div>
      </div>
      {renaming && <RenameModal title={conv.title} onClose={() => setRenaming(false)} onSave={async (t) => { await patch(`/assistant/conversations/${id}`, { title: t }); await load(); onChange(); }} />}
      {deleting && <Confirm title={tr("Supprimer la conversation")} danger confirmLabel={tr("Supprimer")} text={tr("La conversation et son historique seront supprimés.")} onConfirm={async () => { await del(`/assistant/conversations/${id}`); onChange(); go("assistant"); }} onClose={() => setDeleting(false)} />}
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
      <div className="meta">{m.meta?.model && <span>{m.meta.model}</span>}{m.meta?.skills?.length > 0 && <span>{tr("Compétences : {0}", { 0: m.meta.skills.join(", ") })}</span>}<span>{dateTime(m.created_at)}</span></div>
    </div>
  );
  if (m.role === "tool") return (
    <div className="msg tool" title={c.preview}>
      <Icon name={c.error ? "alert" : c.approved === false ? "x" : "check"} size={14} />
      {TOOL_LABEL[c.name] || c.name}{c.approved === true && tr(" (confirmé)")}{c.approved === false && tr(" (refusé)")}{c.error && tr(" — erreur")}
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
      <div className="row"><Icon name="shield" /><strong>{active ? tr("Confirmation requise") : tr("Action soumise à confirmation")}</strong></div>
      {calls.map((c) => (
        <div key={c.id} className="call">
          <label className="check"><input type="checkbox" disabled={!active} checked={dec[c.id]} onChange={(e) => setDec({ ...dec, [c.id]: e.target.checked })} /><span>{c.summary}</span></label>
          {details && <pre className="mono small" style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>{c.name} {JSON.stringify(c.input, null, 1)}</pre>}
        </div>
      ))}
      {active && <div className="row" style={{ marginTop: 10 }}>
        <button className="btn ghost sm" onClick={() => setDetails(!details)}>{details ? tr("Masquer") : tr("Détails techniques")}</button><span className="spacer" />
        <button className="btn" disabled={busy} onClick={() => onDecide(Object.fromEntries(calls.map((c) => [c.id, false])))}>{tr("Tout refuser")}</button>
        <button className="btn primary" disabled={busy} onClick={() => onDecide(dec)}>{tr("Valider la sélection")}</button>
      </div>}
    </div>
  );
}

function RenameModal({ title, onClose, onSave }: { title: string; onClose: () => void; onSave: (t: string) => Promise<void> }) {
  const [t, setT] = useState(title);
  const { busy, run } = useAsync();
  return <Modal title={tr("Renommer")} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !t.trim()} onClick={() => run(async () => { await onSave(t); onClose(); })}>{tr("Enregistrer")}</button></>}><input value={t} onChange={(e) => setT(e.target.value)} autoFocus /></Modal>;
}

function MemoryPanel({ onClose }: { onClose: () => void }) {
  const { data, reload } = useLoad(() => get("/memory"));
  const [f, setF] = useState({ content: "", category: tr("général") });
  const [editing, setEditing] = useState<any>(null);
  const { busy, run } = useAsync();
  return (
    <Modal title={tr("Mémoire technique de l'atelier")} onClose={onClose} wide>
      <div className="callout small" style={{ marginBottom: 12 }}>{tr("Ces informations sont fournies à l'assistant à chaque conversation. L'assistant peut proposer d'en ajouter (avec votre confirmation) ; vous pouvez tout modifier ici.")}</div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <Field label={tr("Catégorie")}><input value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} style={{ width: 160 }} /></Field>
        <Field label={tr("Information")}><input value={f.content} onChange={(e) => setF({ ...f, content: e.target.value })} placeholder={tr("ex. La résine X demande 2,8 s d'exposition sur la Saturn")} /></Field>
        <button className="btn primary" disabled={busy || !f.content.trim()} onClick={() => run(async () => { await post("/memory", f); setF({ ...f, content: "" }); reload(); })}>{tr("Ajouter")}</button>
      </div>
      <div className="card" style={{ maxHeight: 420, overflowY: "auto" }}>
        {data?.length === 0 ? <Empty icon="brain" title={tr("Mémoire vide")} /> : data?.map((m: any) => (
          <div key={m.id} className="list-item">
            <button className="btn ghost icon sm" title={m.pinned ? tr("Désépingler") : tr("Épingler (prioritaire)")} onClick={() => run(async () => { await patch(`/memory/${m.id}`, { pinned: !m.pinned }); reload(); })}><Icon name={m.pinned ? "check" : "plus"} size={14} /></button>
            <Badge>{m.category}</Badge>
            {editing?.id === m.id ? <input value={editing.content} onChange={(e) => setEditing({ ...editing, content: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter") run(async () => { await patch(`/memory/${m.id}`, { content: editing.content }); setEditing(null); reload(); }); }} autoFocus />
              : <span style={{ flex: 1 }} onDoubleClick={() => setEditing(m)}>{m.content}</span>}
            <span className="faint small nowrap">{m.source === "assistant" ? tr("assistant") : tr("vous")}</span>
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
    <Modal title={tr("Compétences spécialisées")} onClose={onClose} wide>
      <div className="callout small" style={{ marginBottom: 12 }}>{tr("Sélectionnées automatiquement selon le sujet (mots-clés, photos jointes, fichiers 3D). Pour en ajouter ou en remplacer une, déposez un fichier")} <code>.md</code> {tr("au même format dans le dossier")} <code>skills</code> {tr("des données PRINT OS.")}</div>
      {data && <Tabs value={s?.name || ""} onChange={setSel} items={data.map((x: any) => [x.name, x.title])} />}
      {s && <div className="stack">{s.description && <div className="small">{s.description}</div>}<div className="faint small">{tr("Source : {0} · Mots-clés : {1}…", { 0: s.source === "builtin" ? tr("intégrée") : tr("utilisateur"), 1: s.keywords.slice(0, 18).join(", ") })}</div><Markdown text={s.body} /></div>}
    </Modal>
  );
}
