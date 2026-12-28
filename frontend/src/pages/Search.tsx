import { useState } from "react";
import { get } from "../lib/api";
import { go } from "../lib/router";
import { useLoad } from "../lib/store";
import { Badge, Card, Empty, Loading, Snippet } from "../ui/kit";
import { dateTime, PRINT_STATUS } from "../lib/format";
import { KIND_LABEL, KIND_LINK } from "../lib/links";
import { tr } from "../lib/i18n";

export default function SearchPage({ q }: { q: string }) {
  const [query, setQuery] = useState(q);
  const [kind, setKind] = useState("");
  const { data, loading } = useLoad(() => (q.trim() ? get(`/search?q=${encodeURIComponent(q)}&limit=200${kind ? `&kinds=${kind}` : ""}`) : Promise.resolve([])), [q, kind], false);
  const counts: Record<string, number> = {};
  data?.forEach((r: any) => { counts[r.kind] = (counts[r.kind] || 0) + 1; });
  return (
    <>
      <div className="page-head"><h1>{tr("Recherche")}</h1></div>
      <div className="row wrap" style={{ marginBottom: 14 }}>
        <input style={{ maxWidth: 420 }} value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go(`search?q=${encodeURIComponent(query)}`)} placeholder={tr("Machines, fichiers, matériaux, impressions, conversations…")} autoFocus />
        <select style={{ maxWidth: 200 }} value={kind} onChange={(e) => setKind(e.target.value)}><option value="">{tr("Tous les types")}</option>{Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
      </div>
      {loading ? <Loading /> : <Card pad={false}>
        {!q.trim() ? <Empty icon="search" title={tr("Saisissez une recherche")} /> : data?.length === 0 ? <Empty icon="search" title={tr("Aucun résultat")} text={tr("La recherche porte sur les mots entiers et leurs débuts (préfixes).")} /> : data?.map((r: any) => (
          <a key={`${r.kind}-${r.id}`} className="list-item" href={`#/${KIND_LINK[r.kind]?.(r.id)}`} style={{ color: "inherit", textDecoration: "none" }}>
            <span className="badge" style={{ minWidth: 100, justifyContent: "center" }}>{KIND_LABEL[r.kind]}</span>
            <div style={{ minWidth: 0, flex: 1 }}><div>{r.title}</div>
              {r.print && <div className="faint small truncate">{[r.print.printer, dateTime(r.print.at)].filter(Boolean).join(" · ")}</div>}
              {/* the marks say what was found beside the title; without one, the title says it all */}
              {r.snippet?.includes("[") && <div className="faint small truncate"><Snippet text={r.snippet} /></div>}</div>
            {r.print && <Badge tone={PRINT_STATUS[r.print.status]?.tone}>{PRINT_STATUS[r.print.status]?.label}</Badge>}
          </a>
        ))}
      </Card>}
      {data && data.length > 0 && <div className="faint small" style={{ marginTop: 8 }}>{Object.entries(counts).map(([k, n]) => `${KIND_LABEL[k]} : ${n}`).join(" · ")}</div>}
    </>
  );
}
