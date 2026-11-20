"""Self-contained HTML reports (stock, activity, 3D analysis, simulation)."""
from __future__ import annotations

import datetime as dt
import html
import time
from pathlib import Path
from typing import Any

from ..core.config import get_settings
from . import registry, services

CSS = """
body{font:14px/1.5 system-ui,Segoe UI,sans-serif;color:#1b1d21;margin:32px auto;max-width:900px;padding:0 16px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px;border-bottom:1px solid #ddd;padding-bottom:4px}
.meta{color:#666;font-size:12px}table{border-collapse:collapse;width:100%;margin:8px 0}
td,th{border-bottom:1px solid #eee;padding:6px 8px;text-align:left;font-variant-numeric:tabular-nums}
th{font-weight:600;color:#555;font-size:12px;text-transform:uppercase;letter-spacing:.03em}
.err{color:#b42318}.warn{color:#b54708}.ok{color:#067647}.pill{display:inline-block;padding:1px 8px;border-radius:9px;background:#f2f2f2;font-size:12px}
"""


def _e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def _fmt_ts(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else "—"


def _page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang=fr><meta charset=utf-8><title>{_e(title)}</title><style>{CSS}</style>"
            f"<h1>{_e(title)}</h1><div class=meta>Généré par PRINT OS le {_fmt_ts(time.time())}</div>{body}</html>")


def _save(kind: str, content: str) -> dict[str, Any]:
    name = f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}.html"
    path = get_settings().reports_dir / name
    path.write_text(content, encoding="utf-8")
    return {"name": name, "path": str(path), "size": path.stat().st_size}


def stock_report() -> dict[str, Any]:
    rows = []
    for m in registry.materials.list(limit=5000):
        unit = "ml" if m["kind"] == "resin" else "g"
        low = m.get("low_stock_threshold") is not None and m["quantity"] <= m["low_stock_threshold"]
        rows.append(f"<tr><td>{_e(m.get('brand'))} {_e(m['name'])}</td><td>{_e(m['kind'])}</td>"
                    f"<td>{_e(m.get('color'))}</td><td>{m['quantity']:.0f} {unit}</td>"
                    f"<td>{_e(m.get('low_stock_threshold'))}</td><td class={'err' if low else 'ok'}>"
                    f"{'Bas' if low else 'OK'}</td></tr>")
    crow = []
    for c in registry.consumables.list(limit=5000):
        low = c.get("low_stock_threshold") is not None and c["quantity"] <= c["low_stock_threshold"]
        crow.append(f"<tr><td>{_e(c['name'])}</td><td>{c['quantity']:g} {_e(c['unit'])}</td>"
                    f"<td>{_e(c.get('low_stock_threshold'))}</td><td class={'err' if low else 'ok'}>"
                    f"{'Bas' if low else 'OK'}</td></tr>")
    body = ("<h2>Matériaux</h2><table><tr><th>Matériau</th><th>Type</th><th>Couleur</th><th>Stock</th>"
            "<th>Seuil</th><th>État</th></tr>" + ("".join(rows) or "<tr><td colspan=6>Aucun matériau</td></tr>")
            + "</table><h2>Consommables</h2><table><tr><th>Consommable</th><th>Stock</th><th>Seuil</th>"
            "<th>État</th></tr>" + ("".join(crow) or "<tr><td colspan=4>Aucun consommable</td></tr>") + "</table>")
    return _save("stock", _page("Rapport de stock", body))


def activity_report(days: int = 7) -> dict[str, Any]:
    st = services.statistics(days)
    since = time.time() - days * 86400
    rows = []
    for p in registry.prints.list(extra_sql="COALESCE(started_at, created_at) >= ?", extra_params=[since], limit=2000):
        cls = {"success": "ok", "failed": "err", "cancelled": "warn"}.get(p["status"], "")
        dur = f"{p['duration_s'] / 3600:.2f} h" if p.get("duration_s") else "—"
        rows.append(f"<tr><td>{_fmt_ts(p.get('started_at') or p['created_at'])}</td><td>{_e(p['name'])}</td>"
                    f"<td class={cls}>{_e(p['status'])}</td><td>{dur}</td><td>{_e(p.get('material_used'))}</td></tr>")
    sr = f"{st['success_rate']:.0%}" if st["success_rate"] is not None else "—"
    body = (f"<h2>Synthèse ({days} jours)</h2><table>"
            f"<tr><td>Impressions</td><td>{sum(st['by_status'].values())}</td></tr>"
            f"<tr><td>Taux de réussite</td><td>{sr}</td></tr>"
            f"<tr><td>Heures d'impression</td><td>{st['print_hours']:.1f} h</td></tr>"
            f"<tr><td>Coût enregistré</td><td>{st['recorded_cost']:.2f}</td></tr></table>"
            "<h2>Impressions</h2><table><tr><th>Date</th><th>Nom</th><th>Statut</th><th>Durée</th>"
            "<th>Matériau utilisé</th></tr>" + ("".join(rows) or "<tr><td colspan=5>Aucune impression</td></tr>")
            + "</table>")
    return _save("activite", _page(f"Rapport d'activité — {days} jours", body))


def analysis_report(name: str, report: dict[str, Any]) -> dict[str, Any]:
    m, c = report["metrics"], report["checks"]
    dims = " × ".join(f"{d:.2f}" for d in m["dimensions_mm"])
    issues = "".join(f"<tr><td class={ {'error': 'err', 'warning': 'warn'}.get(i['severity'], '') }>"
                     f"{_e(i['severity'])}</td><td>{_e(i['message'])}</td></tr>" for i in report["issues"])
    si = c["self_intersections"]
    tw = c["thin_walls"]
    body = (f"<p><span class=pill>Score {report['score']}/100</span> "
            f"<span class=pill>{'Imprimable' if report['printable'] else 'Corrections nécessaires'}</span></p>"
            "<h2>Métriques</h2><table>"
            f"<tr><td>Triangles</td><td>{m['triangles']:,}</td></tr>"
            f"<tr><td>Dimensions (mm)</td><td>{dims}</td></tr>"
            f"<tr><td>Volume</td><td>{m['volume_cm3']:.3f} cm³{'' if m['volume_reliable'] else ' (non fiable : maillage ouvert)'}</td></tr>"
            f"<tr><td>Surface</td><td>{m['surface_area_mm2'] / 100:.2f} cm²</td></tr>"
            f"<tr><td>Coques</td><td>{m['shells']}</td></tr></table>"
            "<h2>Contrôles</h2><table>"
            f"<tr><td>Maillage fermé</td><td>{'oui' if c['watertight'] else 'non'}</td></tr>"
            f"<tr><td>Orientation cohérente</td><td>{'oui' if c['consistent_orientation'] else 'non'}</td></tr>"
            f"<tr><td>Arêtes ouvertes / non-manifold</td><td>{c['open_edges']} / {c['non_manifold_edges']}</td></tr>"
            f"<tr><td>Auto-intersections</td><td>{si.get('faces', '—')}{'' if si.get('complete', True) else ' (partiel)'}</td></tr>"
            f"<tr><td>Parois &lt; {tw['min_wall_mm']} mm</td><td>"
            f"{tw.get('thin_faces', '—') if tw.get('checked') else _e(tw.get('skipped_reason'))}</td></tr></table>"
            "<h2>Anomalies</h2><table>" + (issues or "<tr><td colspan=2 class=ok>Aucune anomalie détectée</td></tr>")
            + "</table>")
    return _save("analyse", _page(f"Analyse 3D — {name}", body))


def simulation_report(name: str, r: dict[str, Any]) -> dict[str, Any]:
    res, p = r["results"], r["params"]
    sf = f"{res['safety_factor']:.2f}" if res.get("safety_factor") else "— (résistance non fournie)"
    body = ("<h2>Paramètres</h2><table>"
            f"<tr><td>Matériau</td><td>{_e(p.get('material_label'))} E={p['youngs_modulus_mpa']} MPa, ν={p['poisson_ratio']}</td></tr>"
            f"<tr><td>Encastrement / charge</td><td>{p['fixed_side']} / {p['load_side']}, F={p['force_n']} N</td></tr>"
            f"<tr><td>Maillage</td><td>{r['mesh']['elements']:,} {r['mesh']['element_type']}, {r['mesh']['nodes']:,} nœuds</td></tr></table>"
            "<h2>Résultats</h2><table>"
            f"<tr><td>Von Mises max</td><td>{res['von_mises_max_mpa']:.3f} MPa</td></tr>"
            f"<tr><td>Von Mises (99e centile)</td><td>{res['von_mises_p99_mpa']:.3f} MPa</td></tr>"
            f"<tr><td>Déplacement max</td><td>{res['displacement_max_mm']:.4f} mm</td></tr>"
            f"<tr><td>Facteur de sécurité</td><td>{sf}</td></tr></table>"
            "<h2>Hypothèses</h2><ul>" + "".join(f"<li>{_e(a)}</li>" for a in r["assumptions"]) + "</ul>")
    return _save("simulation", _page(f"Simulation — {name}", body))


def list_reports() -> list[dict[str, Any]]:
    d = get_settings().reports_dir
    return [{"name": f.name, "size": f.stat().st_size, "created_at": f.stat().st_mtime}
            for f in sorted(d.glob("*.html"), key=lambda f: f.stat().st_mtime, reverse=True)]


def report_path(name: str) -> Path:
    d = get_settings().reports_dir.resolve()
    p = (d / name).resolve()
    if p.parent != d or not p.exists():
        raise FileNotFoundError(name)
    return p
