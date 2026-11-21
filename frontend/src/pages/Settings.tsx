import { useEffect, useState } from "react";
import { del, fileUrl, get, post, put, upload, waitJob } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { go } from "../lib/router";
import { setDesktopNotifications, toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Field, FilePick, Loading, NumInput, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { FfmpegSettings } from "./Camera";

type Tab = "general" | "ai" | "costs" | "backups" | "simulation" | "security";

export default function SettingsPage({ tab = "general" }: { tab?: string }) {
  const t = (["general", "ai", "costs", "backups", "simulation", "security"].includes(tab) ? tab : "general") as Tab;
  const { data, loading, reload } = useLoad(() => get("/settings"), [], false);
  if (loading && !data) return <Loading />;
  if (!data) return null;
  return (
    <>
      <div className="page-head"><h1>Paramètres</h1></div>
      <Tabs value={t} onChange={(v) => go(`settings/${v}`)} items={[["general", "Général"], ["ai", "Intelligence artificielle"], ["costs", "Coûts"], ["backups", "Sauvegardes"], ["simulation", "Simulation & vidéo"], ["security", "Sécurité & journal"]]} />
      {t === "general" && <General s={data} reload={reload} />}
      {t === "ai" && <AI s={data} reload={reload} />}
      {t === "costs" && <CostSettings s={data} reload={reload} />}
      {t === "backups" && <Backups s={data} reload={reload} />}
      {t === "simulation" && <div className="grid cols-2"><Simulation s={data} reload={reload} /><FfmpegSettings /></div>}
      {t === "security" && <Security s={data} />}
    </>
  );
}

function General({ s, reload }: { s: any; reload: () => void }) {
  const [f, setF] = useState(s.general);
  const { busy, run } = useAsync();
  return (
    <div className="grid cols-2">
      <Card title="Préférences">
        <div className="stack">
          <label className="check"><input type="checkbox" checked={f.desktop_notifications} onChange={(e) => setF({ ...f, desktop_notifications: e.target.checked })} />Notifications système Windows (application de bureau)</label>
          <Field label="Thème par défaut" hint="Le bouton de la barre supérieure change le thème localement."><select value={f.theme} onChange={(e) => setF({ ...f, theme: e.target.value })}><option value="system">Système</option><option value="light">Clair</option><option value="dark">Sombre</option></select></Field>
          <Field label="Épaisseur de paroi minimale par défaut (mm)"><NumInput value={f.default_min_wall_mm} onChange={(v) => setF({ ...f, default_min_wall_mm: v || 0.8 })} /></Field>
          <button className="btn primary" disabled={busy} onClick={() => run(async () => { await put("/settings/general", f); setDesktopNotifications(f.desktop_notifications); reload(); }, "Préférences enregistrées")}>Enregistrer</button>
        </div>
      </Card>
      <Card title="À propos">
        <dl className="kv small">
          <dt>Version</dt><dd>{s.about.version}</dd>
          <dt>Schéma de données</dt><dd>v{s.about.schema}</dd>
          <dt>Dossier de données</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{s.about.data_dir}</dd>
        </dl>
      </Card>
    </div>
  );
}

function AI({ s, reload }: { s: any; reload: () => void }) {
  const [cfg, setCfg] = useState<any>({ default_provider: s.ai.default_provider, max_steps: s.ai.max_steps, providers: s.ai.providers.map(({ api_key, ...p }: any) => p) });
  const keys: Record<string, any> = Object.fromEntries(s.ai.providers.map((p: any) => [p.id, p.api_key]));
  const [keyInput, setKeyInput] = useState<Record<string, string>>({});
  const [models, setModels] = useState<Record<string, string[]>>({});
  const [test, setTest] = useState<Record<string, any>>({});
  const { busy, run } = useAsync();
  const setP = (i: number, patch_: any) => setCfg((c: any) => ({ ...c, providers: c.providers.map((p: any, j: number) => (j === i ? { ...p, ...patch_ } : p)) }));
  const save = () => run(async () => { await put("/settings/ai", cfg); reload(); }, "Configuration IA enregistrée");
  return (
    <div className="stack">
      <div className="callout small">Les clés API sont stockées dans le trousseau du système (Gestionnaire d'identification Windows), jamais dans la base de données ni dans les sauvegardes. Les modèles locaux (Ollama, LM Studio…) n'ont pas besoin de clé et les données ne quittent pas la machine.</div>
      <Card title="Général">
        <div className="form-grid">
          <Field label="Fournisseur par défaut"><select value={cfg.default_provider} onChange={(e) => setCfg({ ...cfg, default_provider: e.target.value })}>{cfg.providers.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Étapes d'outils max. par réponse"><NumInput value={cfg.max_steps} onChange={(v) => setCfg({ ...cfg, max_steps: Math.max(1, Math.min(30, v || 10)) })} /></Field>
        </div>
      </Card>
      {cfg.providers.map((p: any, i: number) => (
        <Card key={p.id} title={<span className="row">{p.name}<Badge tone={p.enabled ? "ok" : ""}>{p.enabled ? "activé" : "désactivé"}</Badge>{p.type !== "openai_compatible" && <Badge tone={keys[p.id]?.configured ? "ok" : "warn"}>{keys[p.id]?.configured ? `clé ${keys[p.id].hint}` : "clé manquante"}</Badge>}</span>}
          actions={cfg.providers.length > 1 && !["anthropic", "openai", "ollama"].includes(p.id) ? <button className="btn ghost sm" onClick={() => setCfg({ ...cfg, providers: cfg.providers.filter((_: any, j: number) => j !== i) })}><Icon name="trash" size={14} /></button> : undefined}>
          <div className="form-grid">
            <label className="check full"><input type="checkbox" checked={p.enabled} onChange={(e) => setP(i, { enabled: e.target.checked })} />Activer ce fournisseur</label>
            <Field label="Nom affiché"><input value={p.name} onChange={(e) => setP(i, { name: e.target.value })} /></Field>
            <Field label="Type"><select value={p.type} onChange={(e) => setP(i, { type: e.target.value })}><option value="anthropic">Anthropic (Claude)</option><option value="openai">OpenAI</option><option value="openai_compatible">Compatible OpenAI (local / auto-hébergé)</option></select></Field>
            <Field label="Modèle" hint={p.type === "anthropic" ? "Par défaut : claude-opus-5-5" : "Choisissez dans la liste ou saisissez l'identifiant exact"}>
              <div className="row"><input value={p.model} onChange={(e) => setP(i, { model: e.target.value })} list={`models-${p.id}`} />
                <button className="btn sm" disabled={busy} onClick={() => run(async () => { const m = await get(`/settings/ai/${p.id}/models`); setModels({ ...models, [p.id]: m }); toast("info", `${m.length} modèle(s) disponible(s)`); })}>Lister</button></div>
              <datalist id={`models-${p.id}`}>{(models[p.id] || []).map((m) => <option key={m} value={m} />)}</datalist>
            </Field>
            {p.type !== "anthropic" && <Field label="URL de base" hint={p.type === "openai_compatible" ? "Ollama : http://localhost:11434/v1 · LM Studio : http://localhost:1234/v1" : "Vide = api.openai.com"}><input value={p.base_url || ""} onChange={(e) => setP(i, { base_url: e.target.value || null })} /></Field>}
            {p.type === "anthropic" && <Field label="Effort de raisonnement" hint="Plus élevé = plus approfondi mais plus lent et coûteux"><select value={p.effort || "medium"} onChange={(e) => setP(i, { effort: e.target.value })}><option value="low">Faible</option><option value="medium">Moyen</option><option value="high">Élevé</option><option value="xhigh">Très élevé</option><option value="max">Maximal</option></select></Field>}
            <Field label="Clé API" hint={keys[p.id]?.configured ? "Une clé est enregistrée. Saisir une nouvelle valeur pour la remplacer." : p.type === "openai_compatible" ? "Optionnelle pour un serveur local" : "Requise"}>
              <div className="row"><input type="password" autoComplete="off" value={keyInput[p.id] || ""} onChange={(e) => setKeyInput({ ...keyInput, [p.id]: e.target.value })} />
                <button className="btn sm" disabled={!keyInput[p.id]} onClick={() => run(async () => { await put(`/settings/ai/${p.id}/api-key`, { value: keyInput[p.id] }); setKeyInput({ ...keyInput, [p.id]: "" }); reload(); }, "Clé enregistrée dans le trousseau")}>Enregistrer</button>
                {keys[p.id]?.configured && <button className="btn sm danger" onClick={() => run(async () => { await del(`/settings/ai/${p.id}/api-key`); reload(); }, "Clé supprimée")}><Icon name="trash" size={14} /></button>}</div>
            </Field>
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn sm" disabled={busy} onClick={() => run(async () => { await put("/settings/ai", cfg); const r = await post(`/settings/ai/${p.id}/test`); setTest({ ...test, [p.id]: r }); })}><Icon name="activity" size={14} />Tester la connexion</button>
            {test[p.id] && (test[p.id].ok ? <Badge tone="ok">OK — {test[p.id].model} ({test[p.id].latency_s} s)</Badge> : <span className="small" style={{ color: "var(--err)" }}>{test[p.id].error}</span>)}
          </div>
        </Card>
      ))}
      <div className="row">
        <button className="btn" onClick={() => { const n = cfg.providers.length + 1; setCfg({ ...cfg, providers: [...cfg.providers, { id: `local${n}`, type: "openai_compatible", name: `Serveur local ${n}`, model: "", base_url: "http://localhost:1234/v1", enabled: true }] }); }}><Icon name="plus" />Ajouter un fournisseur</button>
        <span className="spacer" /><button className="btn primary" disabled={busy} onClick={save}>Enregistrer la configuration</button>
      </div>
    </div>
  );
}

function CostSettings({ s, reload }: { s: any; reload: () => void }) {
  const [f, setF] = useState(s.costs);
  const { busy, run } = useAsync();
  return (
    <Card title="Tarifs par défaut">
      <div className="form-grid">
        <Field label="Devise (code ISO)"><input value={f.currency} onChange={(e) => setF({ ...f, currency: e.target.value.toUpperCase().slice(0, 3) })} /></Field>
        <Field label="Prix du kWh" hint="Voir votre facture d'électricité"><NumInput value={f.electricity_price_kwh} onChange={(v) => setF({ ...f, electricity_price_kwh: v })} /></Field>
        <Field label="Taux horaire main-d'œuvre"><NumInput value={f.labor_rate_hour} onChange={(v) => setF({ ...f, labor_rate_hour: v })} /></Field>
        <Field label="Provision pour échecs (%)" hint="Majoration couvrant les impressions ratées"><NumInput value={f.failure_rate_pct} onChange={(v) => setF({ ...f, failure_rate_pct: v ?? 0 })} /></Field>
        <Field label="Marge commerciale (%)"><NumInput value={f.margin_pct} onChange={(v) => setF({ ...f, margin_pct: v ?? 0 })} /></Field>
      </div>
      <button className="btn primary" style={{ marginTop: 14 }} disabled={busy} onClick={() => run(async () => { await put("/settings/costs", f); reload(); }, "Tarifs enregistrés")}>Enregistrer</button>
    </Card>
  );
}

function Backups({ s, reload }: { s: any; reload: () => void }) {
  const { data: list, reload: reloadList } = useLoad(() => get("/backups"), [], false);
  const [f, setF] = useState(s.backup);
  const [restore, setRestore] = useState<string | null>(null);
  const [verify, setVerify] = useState<Record<string, any>>({});
  const [prog, setProg] = useState(false);
  const { busy, run } = useAsync();
  return (
    <div className="grid cols-3">
      <Card title="Sauvegarde">
        <div className="stack">
          <div className="muted small">Base de données (instantané cohérent), fichiers 3D, miniatures, photos, pièces jointes, rapports et compétences. Les clés API ne sont jamais incluses.</div>
          <button className="btn primary" disabled={prog} onClick={() => run(async () => { setProg(true); try { const j = await post("/backups"); await waitJob(j.id); reloadList(); } finally { setProg(false); } }, "Sauvegarde créée")}>{prog ? <span className="spinner" /> : <Icon name="database" />}Sauvegarder maintenant</button>
          <Field label="Sauvegardes automatiques conservées"><NumInput value={f.keep} onChange={(v) => setF({ ...f, keep: Math.max(1, v || 10) })} /></Field>
          <label className="check small"><input type="checkbox" checked={f.include_simulations} onChange={(e) => setF({ ...f, include_simulations: e.target.checked })} />Inclure les résultats de simulation</label>
          <label className="check small"><input type="checkbox" checked={!!f.include_timelapses} onChange={(e) => setF({ ...f, include_timelapses: e.target.checked })} />Inclure les vidéos de timelapse (volumineux)</label>
          <button className="btn" disabled={busy} onClick={() => run(async () => { await put("/settings/backup", f); reload(); }, "Enregistré")}>Enregistrer</button>
          <div className="faint small">Planification : activez le scénario « Sauvegarde quotidienne » dans <a href="#/automations">Automatisations</a>.</div>
          <FilePick accept=".zip" onFiles={(fs) => run(async () => { await upload("/backups/import", fs[0]); reloadList(); }, "Archive importée et vérifiée")}><Icon name="upload" />Importer une archive</FilePick>
        </div>
      </Card>
      <Card title="Archives" pad={false} className="span-2">
        {list?.length === 0 ? <div className="card-body faint">Aucune sauvegarde.</div> : list?.map((b: any) => (
          <div key={b.name} className="list-item">
            <Icon name="database" />
            <div style={{ flex: 1, minWidth: 0 }}><div className="truncate mono small">{b.name}</div><div className="faint small">{dateTime(b.created_at)} · {bytes(b.size)}{verify[b.name] && (verify[b.name].ok ? ` · intègre (${verify[b.name].entries} fichiers)` : ` · ${verify[b.name].error}`)}</div></div>
            <button className="btn sm" onClick={() => run(async () => setVerify({ ...verify, [b.name]: await post(`/backups/${b.name}/verify`) }))}>Vérifier</button>
            <a className="btn sm" href={fileUrl(`/backups/${b.name}/download`)} download><Icon name="download" size={14} /></a>
            <button className="btn sm" onClick={() => setRestore(b.name)}>Restaurer</button>
            <button className="btn ghost sm" onClick={() => run(async () => { await del(`/backups/${b.name}`); reloadList(); })}><Icon name="trash" size={14} /></button>
          </div>
        ))}
      </Card>
      {restore && <Confirm title="Restaurer la sauvegarde" danger confirmLabel="Restaurer" text={<>Toutes les données actuelles seront remplacées par <code>{restore}</code>. Une sauvegarde de sécurité de l'état actuel est créée automatiquement avant la restauration.</>}
        onConfirm={async () => { const r = await post(`/backups/${restore}/restore`); toast("success", "Restauration terminée", `Sauvegarde de sécurité : ${r.safety_backup}`); setTimeout(() => window.location.reload(), 800); }} onClose={() => setRestore(null)} />}
    </div>
  );
}

function Simulation({ s, reload }: { s: any; reload: () => void }) {
  const [path, setPath] = useState(s.simulation.ccx_path || "");
  const st = s.simulation.tools;
  const { busy, run } = useAsync();
  return (
    <Card title="Outils de simulation mécanique">
      <div className="stack">
        <dl className="kv">
          <dt>gmsh (maillage)</dt><dd>{st.gmsh.available ? <Badge tone="ok">disponible {st.gmsh.version}</Badge> : <Badge tone="err">absent</Badge>} {st.gmsh.error && <span className="faint small">{st.gmsh.error}</span>}</dd>
          <dt>CalculiX ccx (solveur)</dt><dd>{st.ccx.available ? <Badge tone="ok">{st.ccx.path}</Badge> : <Badge tone="err">introuvable</Badge>}</dd>
        </dl>
        <div className="callout small">CalculiX est un logiciel libre externe. Sous Windows, installez-le (par exemple via PrePoMax ou les binaires de calculix.de) puis indiquez le chemin de <code>ccx.exe</code>. Sans lui, la simulation reste désactivée : aucun résultat n'est estimé.</div>
        <Field label="Chemin de ccx (optionnel si dans le PATH)"><input value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\\Program Files\\PrePoMax\\Solver\\ccx_dynamic.exe" /></Field>
        <button className="btn primary" disabled={busy} style={{ alignSelf: "flex-start" }} onClick={() => run(async () => { await put("/settings/simulation", { ccx_path: path || null }); reload(); }, "Enregistré")}>Enregistrer</button>
      </div>
    </Card>
  );
}

function Security({ s }: { s: any }) {
  const [audit, setAudit] = useState<any[]>([]);
  useEffect(() => { get("/audit?limit=300").then(setAudit).catch(() => {}); }, []);
  const ss = s.security.secret_store;
  return (
    <div className="grid cols-3">
      <Card title="Protection des données">
        <dl className="kv small">
          <dt>Stockage des secrets</dt><dd>{ss.secure ? <Badge tone="ok">Trousseau système</Badge> : <Badge tone="warn">Fichier chiffré local</Badge>}</dd>
          <dt>Détail</dt><dd>{ss.detail}</dd>
          <dt>API locale</dt><dd className="mono">{s.security.api_bind}</dd>
          <dt>Authentification</dt><dd>{s.security.auth}</dd>
          <dt>Données</dt><dd>Stockées localement (SQLite + fichiers). Seules les requêtes vers un fournisseur d'IA en ligne, un webhook configuré ou vos imprimantes sortent de la machine.</dd>
        </dl>
      </Card>
      <Card title="Journal d'audit" pad={false} className="span-2">
        <div style={{ maxHeight: 520, overflowY: "auto" }}>
          {audit.length === 0 ? <div className="card-body faint">Vide.</div> : audit.map((a) => (
            <div key={a.id} className="list-item small"><span className="faint nowrap">{dateTime(a.ts)}</span><Badge tone={a.actor === "assistant" ? "info" : ""}>{a.actor}</Badge><span className="mono">{a.action}</span><span className="faint truncate">{JSON.stringify(a.details)}</span></div>
          ))}
        </div>
      </Card>
    </div>
  );
}
