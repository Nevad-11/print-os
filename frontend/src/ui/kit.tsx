import { usePageActive } from "../lib/active";
import React, { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { toast } from "../lib/store";
import { tr } from "../lib/i18n";
import { can, type Permission } from "../lib/features";

export function Card({ title, actions, children, className = "", pad = true }: { title?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; className?: string; pad?: boolean }) {
  return (
    <div className={`card ${className}`}>
      {title !== undefined && <div className="card-head"><h2>{title}</h2>{actions}</div>}
      {pad ? <div className="card-body">{children}</div> : children}
    </div>
  );
}

/** Shows its content to people allowed to do that (always, on the desktop). */
export function May({ do: permission = "workshop.write", children }: { do?: Permission; children: React.ReactNode }) {
  return can(permission) ? <>{children}</> : null;
}

export function Stat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return <div className="card stat"><div className="label">{label}</div><div className="value">{value}</div>{sub && <div className="sub">{sub}</div>}</div>;
}

export function Badge({ tone = "", children, dot }: { tone?: string; children: React.ReactNode; dot?: boolean }) {
  return <span className={`badge ${tone}`}>{dot && <span className={`dot ${tone}`} />}{children}</span>;
}

export function Empty({ icon = "box", title, text, action }: { icon?: string; title: string; text?: string; action?: React.ReactNode }) {
  return <div className="empty"><Icon name={icon} size={30} /><div><strong>{title}</strong></div>{text && <p>{text}</p>}{action}</div>;
}

export function Field({ label, hint, children, full }: { label: string; hint?: React.ReactNode; children: React.ReactNode; full?: boolean }) {
  return <label className={`field ${full ? "full" : ""}`}><span>{label}</span>{children}{hint && <span className="hint">{hint}</span>}</label>;
}

/** Without `onClose`, only its own buttons close it. */
export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose?: () => void; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean }) {
  const active = usePageActive();
  useEffect(() => {
    if (!active || !onClose) return undefined;  // a dialog left open on a hidden page ignores Escape
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose, active]);
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose?.()}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-head"><h2>{title}</h2>{onClose && <button className="btn ghost icon" onClick={onClose} aria-label={tr("Fermer")}><Icon name="x" /></button>}</div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Confirm({ title, text, danger, confirmLabel = tr("Confirmer"), onConfirm, onClose }: { title: string; text: React.ReactNode; danger?: boolean; confirmLabel?: string; onConfirm: () => Promise<unknown> | void; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={title} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className={`btn ${danger ? "danger" : "primary"}`} disabled={busy} onClick={async () => {
        setBusy(true);
        try { await onConfirm(); onClose(); } catch (e: any) { toast("error", tr("Échec"), e.message); } finally { setBusy(false); }
      }}>{busy && <span className="spinner" />}{confirmLabel}</button>
    </>}>
      <div>{text}</div>
    </Modal>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: [T, React.ReactNode][] }) {
  return <div className="tabs" role="tablist">{items.map(([k, l]) => <button key={k} role="tab" aria-selected={k === value} className={k === value ? "active" : ""} onClick={() => onChange(k)}>{l}</button>)}</div>;
}

export function Seg<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: [T, React.ReactNode][] }) {
  return <div className="seg">{items.map(([k, l]) => <button key={k} className={k === value ? "active" : ""} onClick={() => onChange(k)}>{l}</button>)}</div>;
}

export function Progress({ value, tone = "" }: { value: number | null | undefined; tone?: string }) {
  return <div className={`progress ${tone}`}><div style={{ width: `${Math.round(Math.min(1, Math.max(0, value || 0)) * 100)}%` }} /></div>;
}

/** Re-render every `ms` (live countdowns). */
export function useNow(ms = 1000) {
  const [t, setT] = useState(() => Date.now() / 1000);
  useEffect(() => { const i = setInterval(() => setT(Date.now() / 1000), ms); return () => clearInterval(i); }, [ms]);
  return t;
}

/** Duration editor in hours/minutes or minutes/seconds; null when empty. */
export function DurationInput({ value, onChange, unit = "hm" }: { value: number | null | undefined; onChange: (s: number | null) => void; unit?: "hm" | "ms" }) {
  const big = unit === "hm" ? 3600 : 60, small = unit === "hm" ? 60 : 1;
  const a = value == null ? null : Math.floor(value / big);
  const b = value == null ? null : Math.round((value % big) / small);
  const set = (na: number | null, nb: number | null) => onChange(na == null && nb == null ? null : (na || 0) * big + (nb || 0) * small);
  return (
    <div className="row" style={{ gap: 6 }}>
      <input type="number" min={0} value={a ?? ""} onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value), b)} style={{ width: 80 }} aria-label={unit === "hm" ? tr("heures") : tr("minutes")} />
      <span className="faint small">{unit === "hm" ? "h" : "min"}</span>
      <input type="number" min={0} max={59} value={b ?? ""} onChange={(e) => set(a, e.target.value === "" ? null : Number(e.target.value))} style={{ width: 80 }} aria-label={unit === "hm" ? tr("minutes") : tr("secondes")} />
      <span className="faint small">{unit === "hm" ? "min" : "s"}</span>
    </div>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="callout err" style={{ marginBottom: 12 }}>{error}</div>;
}

export function Loading() {
  return <div className="row muted" style={{ padding: 20 }}><span className="spinner" /> {tr("Chargement…")}</div>;
}

/** Number input that keeps "" as null instead of 0 (no invented values). */
export function NumInput({ value, onChange, step = "any", min, placeholder }: { value: number | null | undefined; onChange: (v: number | null) => void; step?: string; min?: number; placeholder?: string }) {
  return <input type="number" step={step} min={min} placeholder={placeholder} value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />;
}

export function useAsync() {
  const [busy, setBusy] = useState(false);
  const run = async <T,>(fn: () => Promise<T>, okMsg?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const r = await fn();
      if (okMsg) toast("success", okMsg);
      return r;
    } catch (e: any) {
      toast("error", tr("Erreur"), e.message || String(e));
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

export function FilePick({ accept, onFiles, children, multiple, className = "btn" }: { accept?: string; onFiles: (f: File[]) => void; children: React.ReactNode; multiple?: boolean; className?: string }) {
  const ref = useRef<HTMLInputElement>(null);
  return <>
    <button type="button" className={className} onClick={() => ref.current?.click()}>{children}</button>
    <input ref={ref} type="file" hidden accept={accept} multiple={multiple} onChange={(e) => { const f = Array.from(e.target.files || []); e.target.value = ""; if (f.length) onFiles(f); }} />
  </>;
}

/** Tiny dependency-free bar chart (daily successes vs failures). */
export function BarChart({ data }: { data: { label: string; ok: number; ko: number }[] }) {
  if (!data.length || data.every((d) => d.ok + d.ko === 0)) return <div className="faint small" style={{ padding: "30px 0", textAlign: "center" }}>{tr("Aucune impression sur la période")}</div>;
  const max = Math.max(1, ...data.map((d) => d.ok + d.ko));
  const w = 100 / data.length;
  return (
    <svg className="chart" viewBox="0 0 100 60" preserveAspectRatio="none" role="img" aria-label={tr("Impressions par jour")}>
      {data.map((d, i) => {
        const hOk = (d.ok / max) * 50, hKo = (d.ko / max) * 50;
        return <g key={d.label}>
          <title>{tr("{0} : {1} OK · {2} en échec", { 0: d.label, 1: d.ok, 2: d.ko })}</title>
          <rect x={i * w + w * 0.15} y={55 - hOk} width={w * 0.7} height={hOk} fill="var(--ok)" rx="0.6" />
          <rect x={i * w + w * 0.15} y={55 - hOk - hKo} width={w * 0.7} height={hKo} fill="var(--err)" rx="0.6" />
        </g>;
      })}
      <line x1="0" x2="100" y1="55.2" y2="55.2" stroke="var(--border-strong)" strokeWidth="0.3" />
    </svg>
  );
}

export function Markdown({ text }: { text: string }) {
  // Small, safe markdown renderer (no raw HTML): paragraphs, lists, bold, code, tables, headings.
  const blocks: React.ReactNode[] = [];
  const lines = text.split("\n");
  let i = 0, key = 0;
  const inline = (s: string): React.ReactNode[] => {
    const out: React.ReactNode[] = [];
    const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
    let last = 0, m: RegExpExecArray | null;
    while ((m = re.exec(s))) {
      if (m.index > last) out.push(s.slice(last, m.index));
      const t = m[0];
      if (t.startsWith("**")) out.push(<strong key={out.length}>{t.slice(2, -2)}</strong>);
      else if (t.startsWith("`")) out.push(<code key={out.length}>{t.slice(1, -1)}</code>);
      else out.push(<em key={out.length}>{t.slice(1, -1)}</em>);
      last = m.index + t.length;
    }
    if (last < s.length) out.push(s.slice(last));
    return out;
  };
  while (i < lines.length) {
    const l = lines[i];
    if (l.startsWith("```")) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]);
      i++;
      blocks.push(<pre key={key++}><code>{buf.join("\n")}</code></pre>);
    } else if (/^\s*[-*] /.test(l)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*] /.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*] /, ""));
      blocks.push(<ul key={key++}>{items.map((t, j) => <li key={j}>{inline(t)}</li>)}</ul>);
    } else if (/^\s*\d+[.)] /.test(l)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)] /.test(lines[i])) items.push(lines[i++].replace(/^\s*\d+[.)] /, ""));
      blocks.push(<ol key={key++}>{items.map((t, j) => <li key={j}>{inline(t)}</li>)}</ol>);
    } else if (/^\|.*\|\s*$/.test(l)) {
      const rows: string[][] = [];
      while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) {
        const r = lines[i++].trim().slice(1, -1).split("|").map((c) => c.trim());
        if (!r.every((c) => /^:?-+:?$/.test(c))) rows.push(r);
      }
      blocks.push(<table key={key++}><tbody>{rows.map((r, j) => <tr key={j}>{r.map((c, k) => j === 0 ? <th key={k}>{inline(c)}</th> : <td key={k}>{inline(c)}</td>)}</tr>)}</tbody></table>);
    } else if (/^#{1,4} /.test(l)) {
      blocks.push(<p key={key++}><strong>{inline(l.replace(/^#+ /, ""))}</strong></p>);
      i++;
    } else if (l.trim() === "") {
      i++;
    } else {
      const buf: string[] = [];
      while (i < lines.length && lines[i].trim() !== "" && !/^(```|\s*[-*] |\s*\d+[.)] |\||#{1,4} )/.test(lines[i])) buf.push(lines[i++]);
      blocks.push(<p key={key++}>{buf.map((b, j) => <React.Fragment key={j}>{j > 0 && <br />}{inline(b)}</React.Fragment>)}</p>);
    }
  }
  return <div className="body">{blocks}</div>;
}

export function Snippet({ text }: { text: string }) {
  // FTS5 snippet() marks matches with [ ]; render them as <mark> (no raw HTML).
  const parts = text.split(/(\[[^\]]*\])/g);
  return <>{parts.map((p, i) => (p.startsWith("[") && p.endsWith("]") ? <mark key={i}>{p.slice(1, -1)}</mark> : p))}</>;
}

export interface MenuItem { label: string; icon?: string; onClick: () => void; danger?: boolean; disabled?: boolean; hidden?: boolean; hint?: string }

/**
 * Secondary actions behind one button ("…" by default, or a labelled button with a chevron).
 * Keeps rows and headers to their main action; every other action stays one click away.
 */
export function Menu({ items, label, icon, className = "btn ghost icon sm", title }: { items: MenuItem[]; label?: string; icon?: string; className?: string; title?: string }) {
  const [pos, setPos] = useState<{ top?: number; bottom?: number; right: number } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const shown = items.filter((i) => !i.hidden);
  useEffect(() => {
    if (!pos) return;
    const close = (e: Event) => { if (e.type !== "mousedown" || (!pop.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node))) setPos(null); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setPos(null); btn.current?.focus(); } };
    document.addEventListener("mousedown", close);
    window.addEventListener("resize", close);
    window.addEventListener("scroll", close, true);
    window.addEventListener("keydown", key, true);
    pop.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
    return () => { document.removeEventListener("mousedown", close); window.removeEventListener("resize", close); window.removeEventListener("scroll", close, true); window.removeEventListener("keydown", key, true); };
  }, [pos]);
  if (!shown.length) return null;
  const open = () => {
    if (pos) { setPos(null); return; }
    const r = btn.current!.getBoundingClientRect();
    const right = Math.max(8, window.innerWidth - r.right);
    // opens upwards when there is not enough room below
    setPos(window.innerHeight - r.bottom < 40 + shown.length * 36 ? { bottom: window.innerHeight - r.top + 4, right } : { top: r.bottom + 4, right });
  };
  const arrows = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const all = [...(pop.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") || [])];
    const i = all.indexOf(document.activeElement as HTMLButtonElement);
    all[(i + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length]?.focus();
  };
  const name = title || label || tr("Plus d'actions");
  return (
    <>
      <button ref={btn} type="button" className={label ? "btn" : className} onClick={(e) => { e.stopPropagation(); open(); }} aria-haspopup="menu" aria-expanded={!!pos} title={label ? undefined : name} aria-label={name}>
        {label ? <>{icon && <Icon name={icon} size={14} />}{label}<Icon name="chevron" size={14} /></> : <Icon name={icon || "more"} size={18} />}
      </button>
      {pos && <div ref={pop} className="menu-pop" role="menu" style={pos} onKeyDown={arrows} onClick={(e) => e.stopPropagation()}>
        {shown.map((i) => (
          <button key={i.label} type="button" role="menuitem" className={i.danger ? "danger" : ""} disabled={i.disabled} title={i.hint}
            onClick={() => { setPos(null); i.onClick(); }}>
            <Icon name={i.icon || "right"} size={15} /><span>{i.label}</span>
          </button>
        ))}
      </div>}
    </>
  );
}
