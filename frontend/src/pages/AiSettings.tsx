// AI assistant: providers, models, keys. In PRINT OS Cloud, also what the workspace spends.
import { useState } from "react";
import { del, get, post, put } from "../lib/api";
import { inCloud } from "../lib/features";
import { tr, trn } from "../lib/i18n";
import { toast, useLoad } from "../lib/store";
import { Icon } from "../ui/Icon";
import { Badge, Card, Field, NumInput, Progress, useAsync } from "../ui/kit";

/** Providers of the assistant, with the account of the person (desktop) or of the workspace (PRINT OS Cloud). */
export function AiSettings({ s, reload }: { s: any; reload: () => void }) {
  const cloud = inCloud();
  const [cfg, setCfg] = useState<any>({ default_provider: s.ai.default_provider, max_steps: s.ai.max_steps, ...(cloud ? { monthly_tokens: s.ai.monthly_tokens } : {}), providers: s.ai.providers.map(({ api_key, ...p }: any) => p) });
  const keys: Record<string, any> = Object.fromEntries(s.ai.providers.map((p: any) => [p.id, p.api_key]));
  const [keyInput, setKeyInput] = useState<Record<string, string>>({});
  const [models, setModels] = useState<Record<string, string[]>>({});
  const [test, setTest] = useState<Record<string, any>>({});
  const { busy, run } = useAsync();
  const setP = (i: number, patch_: any) => setCfg((c: any) => ({ ...c, providers: c.providers.map((p: any, j: number) => (j === i ? { ...p, ...patch_ } : p)) }));
  /** What is asked next is about what is on screen, so it is saved first. */
  const record = async (typed = false) => {
    const r = await put("/settings/ai", cloud ? { ...cfg, monthly_tokens: cfg.monthly_tokens ? Math.max(1000, Math.round(cfg.monthly_tokens)) : null } : cfg);
    if (r.forgotten?.length && !typed) toast("info", tr("Clé à ressaisir"), tr("Le serveur a changé : la clé enregistrée ne lui a pas été donnée."));
    reload();
  };
  const save = () => run(() => record(), tr("Configuration IA enregistrée"));
  return (
    <div className="stack">
      <div className="callout small">{cloud ? tr("L'assistant utilise le compte de l'espace chez le fournisseur choisi, à ses frais. Vos questions, les pièces jointes et les données de l'atelier utiles à la réponse lui sont envoyées. La clé est chiffrée et n'est plus jamais affichée.") : tr("Les clés API sont stockées dans le trousseau du système (Gestionnaire d'identification Windows, Trousseau macOS, trousseau de la session Linux), jamais dans la base de données ni dans les sauvegardes. Les modèles locaux (Ollama, LM Studio…) n'ont pas besoin de clé et les données ne quittent pas la machine.")}</div>
      <Card title={tr("Général")}>
        <div className="form-grid">
          <Field label={tr("Fournisseur par défaut")}><select value={cfg.default_provider} onChange={(e) => setCfg({ ...cfg, default_provider: e.target.value })}>{cfg.providers.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label={tr("Étapes d'outils max. par réponse")}><NumInput value={cfg.max_steps} onChange={(v) => setCfg({ ...cfg, max_steps: Math.max(1, Math.min(30, v || 10)) })} /></Field>
          {cloud && <Field label={tr("Plafond de jetons par mois")} hint={tr("Vide : aucun plafond. Une fois atteint, l'assistant s'arrête jusqu'au mois suivant.")}><NumInput value={cfg.monthly_tokens} placeholder={tr("aucun")} onChange={(v) => setCfg({ ...cfg, monthly_tokens: v })} /></Field>}
        </div>
      </Card>
      {cloud && <Usage />}
      {cfg.providers.map((p: any, i: number) => (
        <Card key={p.id} title={<span className="row">{p.name}<Badge tone={p.enabled ? "ok" : ""}>{p.enabled ? tr("activé") : tr("désactivé")}</Badge>{!["openai_compatible", "workshop"].includes(p.type) && <Badge tone={keys[p.id]?.configured ? "ok" : "warn"}>{keys[p.id]?.configured ? tr("clé {0}", { 0: keys[p.id].hint }) : tr("clé manquante")}</Badge>}</span>}
          actions={cfg.providers.length > 1 && !["anthropic", "openai", "ollama"].includes(p.id) ? <button className="btn ghost sm" onClick={() => setCfg({ ...cfg, providers: cfg.providers.filter((_: any, j: number) => j !== i) })}><Icon name="trash" size={14} /></button> : undefined}>
          <div className="form-grid">
            <label className="check full"><input type="checkbox" checked={p.enabled} onChange={(e) => setP(i, { enabled: e.target.checked })} />{tr("Activer ce fournisseur")}</label>
            <Field label={tr("Nom affiché")}><input value={p.name} onChange={(e) => setP(i, { name: e.target.value })} /></Field>
            <Field label={tr("Type")}><select value={p.type} onChange={(e) => setP(i, { type: e.target.value })}><option value="anthropic">{tr("Anthropic (Claude)")}</option><option value="openai">OpenAI</option><option value="openai_compatible">{cloud ? tr("Compatible OpenAI (autre serveur)") : tr("Compatible OpenAI (local / auto-hébergé)")}</option>{cloud && <option value="workshop">{tr("Modèles d'un ordinateur de l'atelier")}</option>}</select></Field>
            <Field label={tr("Modèle")} hint={p.type === "anthropic" ? tr("Par défaut : claude-opus-5-5") : tr("Choisissez dans la liste ou saisissez l'identifiant exact")}>
              <div className="row"><input value={p.model} onChange={(e) => setP(i, { model: e.target.value })} list={`models-${p.id}`} />
                <button className="btn sm" disabled={busy} onClick={() => run(async () => { await record(); const m = await get(`/settings/ai/${p.id}/models`); setModels({ ...models, [p.id]: m }); toast("info", trn("{0} modèle disponible", "{0} modèles disponibles", m.length)); })}>{tr("Lister")}</button></div>
              <datalist id={`models-${p.id}`}>{(models[p.id] || []).map((m) => <option key={m} value={m} />)}</datalist>
            </Field>
            {(cloud ? p.type === "openai_compatible" : p.type !== "anthropic") && <Field label={tr("URL de base")} hint={cloud ? tr("https://…, joignable depuis Internet") : p.type === "openai_compatible" ? tr("Ollama : http://localhost:11434/v1 · LM Studio : http://localhost:1234/v1") : tr("Vide = api.openai.com")}><input value={p.base_url || ""} onChange={(e) => setP(i, { base_url: e.target.value || null })} /></Field>}
            {p.type === "anthropic" && <Field label={tr("Effort de raisonnement")} hint={tr("Plus élevé = plus approfondi mais plus lent et coûteux")}><select value={p.effort || "medium"} onChange={(e) => setP(i, { effort: e.target.value })}><option value="low">{tr("Faible")}</option><option value="medium">{tr("Moyen")}</option><option value="high">{tr("Élevé")}</option><option value="xhigh">{tr("Très élevé")}</option><option value="max">{tr("Maximal")}</option></select></Field>}
            {p.type === "workshop" ? <div className="muted small full">{tr("Les questions et les données utiles à la réponse vont à un ordinateur de l'atelier (Ollama, LM Studio…) par son Bridge, et à aucun fournisseur. À autoriser sur cet ordinateur : Paramètres › PRINT OS Cloud.")}</div>
            : <Field label={tr("Clé API")} hint={keys[p.id]?.configured ? tr("Une clé est enregistrée. Saisir une nouvelle valeur pour la remplacer.") : p.type === "openai_compatible" ? (cloud ? tr("Si le serveur en demande une") : tr("Optionnelle pour un serveur local")) : tr("Requise")}>
              <div className="row"><input type="password" autoComplete="off" value={keyInput[p.id] || ""} onChange={(e) => setKeyInput({ ...keyInput, [p.id]: e.target.value })} />
                <button className="btn sm" disabled={!keyInput[p.id]} onClick={() => run(async () => { if (cloud) await record(true); await put(`/settings/ai/${p.id}/api-key`, { value: keyInput[p.id] }); setKeyInput({ ...keyInput, [p.id]: "" }); reload(); }, cloud ? tr("Clé enregistrée") : tr("Clé enregistrée dans le trousseau"))}>{tr("Enregistrer")}</button>
                {keys[p.id]?.configured && <button className="btn sm danger" onClick={() => run(async () => { await del(`/settings/ai/${p.id}/api-key`); reload(); }, tr("Clé supprimée"))}><Icon name="trash" size={14} /></button>}</div>
            </Field>}
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn sm" disabled={busy} onClick={() => run(async () => { await record(); const r = await post(`/settings/ai/${p.id}/test`); setTest({ ...test, [p.id]: r }); })}><Icon name="activity" size={14} />{tr("Tester la connexion")}</button>
            {test[p.id] && (test[p.id].ok ? <Badge tone="ok">{tr("OK — {0} ({1} s)", { 0: test[p.id].model, 1: test[p.id].latency_s })}</Badge> : <span className="small" style={{ color: "var(--err)" }}>{test[p.id].error}</span>)}
          </div>
        </Card>
      ))}
      <div className="row wrap">
        <button className="btn" onClick={() => { let n = cfg.providers.length + 1; while (cfg.providers.some((p: any) => /\d+$/.exec(p.id)?.[0] === `${n}`)) n++; setCfg({ ...cfg, providers: [...cfg.providers, cloud ? { id: `server${n}`, type: "openai_compatible", name: tr("Serveur {0}", { 0: n }), model: "", base_url: "", enabled: true }
          : { id: `local${n}`, type: "openai_compatible", name: tr("Serveur local {0}", { 0: n }), model: "", base_url: "http://localhost:1234/v1", enabled: true }] }); }}><Icon name="plus" />{tr("Ajouter un fournisseur")}</button>
        <span className="spacer" /><button className="btn primary" disabled={busy} onClick={save}>{tr("Enregistrer la configuration")}</button>
      </div>
    </div>
  );
}

/** This month, for the whole workspace. The conversations themselves belong to each person and are not shown to anyone else. */
function Usage() {
  const { data: u } = useLoad(() => get("/cloud/assistant/usage"), [], false);
  if (!u) return null;
  return (
    <Card title={tr("Ce mois-ci")}>
      <div className="stack" style={{ gap: 12 }}>
        <div className="meter small"><span>{tr("Messages à l'assistant")}</span><span className="num muted">{u.messages} / {u.limit ?? tr("illimité")}</span>
          {u.limit != null && <Progress value={u.messages / Math.max(1, u.limit)} tone={u.messages >= u.limit ? "warn" : ""} />}</div>
        {u.people.length > 0 && <table className="table small"><thead><tr><th>{tr("Personne")}</th><th className="num">{tr("Messages")}</th><th className="num">{tr("Jetons lus")}</th><th className="num">{tr("Jetons écrits")}</th></tr></thead>
          <tbody>{u.people.map((p: any) => <tr key={p.id}><td>{p.name || tr("Compte supprimé")}</td><td className="num">{p.messages}</td><td className="num">{p.tokens_in.toLocaleString()}</td><td className="num">{p.tokens_out.toLocaleString()}</td></tr>)}</tbody></table>}
        <div className="faint small">{tr("Les conversations sont privées : chaque personne ne voit que les siennes, même en administrant l'espace.")}</div>
      </div>
    </Card>
  );
}
