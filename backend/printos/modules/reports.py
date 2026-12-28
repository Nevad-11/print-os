"""Self-contained HTML reports (stock, activity, 3D analysis, simulation)."""
from __future__ import annotations

import datetime as dt
import html
import re
import time
from typing import Any

from fastapi.responses import Response

from ..core import files, tenancy
from . import registry, services
from ..core.i18n import N_, tr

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
    return dt.datetime.fromtimestamp(ts, tenancy.zone()).strftime("%d/%m/%Y %H:%M") if ts else "—"


def _page(title: str, body: str) -> str:
    from ..core.i18n import get_lang
    return (f"<!doctype html><html lang={get_lang()}><meta charset=utf-8><title>{_e(title)}</title><style>{CSS}</style>"
            f"<h1>{_e(title)}</h1><div class=meta>{_e(tr('Généré par PRINT OS le {0}', _fmt_ts(time.time())))}</div>"
            f"{body}</html>")


def _save(kind: str, content: str) -> dict[str, Any]:
    base = name = f"{kind}-{dt.datetime.now(tenancy.zone()):%Y%m%d-%H%M%S}"
    n = 1
    while files.store().exists(f"reports/{name}.html"):      # two scenarios at the same time
        n += 1
        name = f"{base}-{n}"
    name += ".html"
    data = content.encode("utf-8")
    files.store().put(f"reports/{name}", data)
    return {"name": name, "size": len(data)}


def stock_report() -> dict[str, Any]:
    rows = []
    for m in registry.materials.list(limit=5000):
        unit = "ml" if m["kind"] == "resin" else "g"
        low = m.get("low_stock_threshold") is not None and m["quantity"] <= m["low_stock_threshold"]
        rows.append(f"<tr><td>{_e(m.get('brand'))} {_e(m['name'])}</td><td>{_e(m['kind'])}</td>"
                    f"<td>{_e(m.get('color'))}</td><td>{m['quantity']:.0f} {unit}</td>"
                    f"<td>{_e(m.get('low_stock_threshold'))}</td><td class={'err' if low else 'ok'}>"
                    f"{tr('Bas') if low else 'OK'}</td></tr>")
    crow = []
    for c in registry.consumables.list(limit=5000):
        low = c.get("low_stock_threshold") is not None and c["quantity"] <= c["low_stock_threshold"]
        crow.append(f"<tr><td>{_e(c['name'])}</td><td>{c['quantity']:g} {_e(c['unit'])}</td>"
                    f"<td>{_e(c.get('low_stock_threshold'))}</td><td class={'err' if low else 'ok'}>"
                    f"{tr('Bas') if low else 'OK'}</td></tr>")
    body = (tr("<h2>Matériaux</h2><table><tr><th>Matériau</th><th>Type</th><th>Couleur</th><th>Stock</th>"
            "<th>Seuil</th><th>État</th></tr>") + ("".join(rows) or tr("<tr><td colspan=6>Aucun matériau</td></tr>"))
            + tr("</table><h2>Consommables</h2><table><tr><th>Consommable</th><th>Stock</th><th>Seuil</th>"
            "<th>État</th></tr>") + ("".join(crow) or tr("<tr><td colspan=4>Aucun consommable</td></tr>")) + "</table>")
    return _save("stock", _page(tr("Rapport de stock"), body))


def activity_report(days: int = 7) -> dict[str, Any]:
    from .automation import STATUS_LABELS
    st = services.statistics(days)
    since = time.time() - days * 86400
    rows = []
    for p in registry.prints.list(extra_sql="COALESCE(started_at, created_at) >= ?", extra_params=[since], limit=2000):
        cls = {"success": "ok", "failed": "err", "cancelled": "warn"}.get(p["status"], "")
        dur = f"{p['duration_s'] / 3600:.2f} h" if p.get("duration_s") else "—"
        rows.append(f"<tr><td>{_fmt_ts(p.get('started_at') or p['created_at'])}</td><td>{_e(p['name'])}</td>"
                    f"<td class={cls}>{_e(tr(STATUS_LABELS[p['status']]))}</td><td>{dur}</td><td>{_e(p.get('material_used'))}</td></tr>")
    sr = f"{st['success_rate']:.0%}" if st["success_rate"] is not None else "—"
    body = (tr("<h2>Synthèse ({0} jours)</h2><table><tr><td>Impressions</td><td>{1}</td></tr><tr><td>Taux de réussite</td><td>{2}</td></tr><tr><td>Heures d'impression</td><td>{3:.1f} h</td></tr><tr><td>Coût enregistré</td><td>{4:.2f}</td></tr></table><h2>Impressions</h2><table><tr><th>Date</th><th>Nom</th><th>Statut</th><th>Durée</th><th>Matériau utilisé</th></tr>", days, sum(st['by_status'].values()), sr, st['print_hours'], st['recorded_cost']) + ("".join(rows) or tr("<tr><td colspan=5>Aucune impression</td></tr>"))
            + "</table>")
    return _save("activite", _page(tr("Rapport d'activité — {0} jours", days), body))


def analysis_report(name: str, report: dict[str, Any]) -> dict[str, Any]:
    m, c = report["metrics"], report["checks"]
    dims = " × ".join(f"{d:.2f}" for d in m["dimensions_mm"])
    issues = "".join(f"<tr><td class={ {'error': 'err', 'warning': 'warn'}.get(i['severity'], '') }>"
                     f"{_e(i['severity'])}</td><td>{_e(i['message'])}</td></tr>" for i in report["issues"])
    si = c["self_intersections"]
    tw = c["thin_walls"]
    body = (tr("<p><span class=pill>Score {0}/100</span> <span class=pill>{1}</span></p><h2>Métriques</h2><table><tr><td>Triangles</td><td>{2:,}</td></tr><tr><td>Dimensions (mm)</td><td>{3}</td></tr><tr><td>Volume</td><td>{4:.3f} cm³{5}</td></tr><tr><td>Surface</td><td>{6:.2f} cm²</td></tr><tr><td>Coques</td><td>{7}</td></tr></table><h2>Contrôles</h2><table><tr><td>Maillage fermé</td><td>{8}</td></tr><tr><td>Orientation cohérente</td><td>{9}</td></tr><tr><td>Arêtes ouvertes / non-manifold</td><td>{10} / {11}</td></tr><tr><td>Auto-intersections</td><td>{12}{13}</td></tr><tr><td>Parois &lt; {14} mm</td><td>{15}</td></tr></table><h2>Anomalies</h2><table>", report['score'], 'Imprimable' if report['printable'] else 'Corrections nécessaires', m['triangles'], dims, m['volume_cm3'], '' if m['volume_reliable'] else ' (non fiable : maillage ouvert)', m['surface_area_mm2'] / 100, m['shells'], 'oui' if c['watertight'] else 'non', 'oui' if c['consistent_orientation'] else 'non', c['open_edges'], c['non_manifold_edges'], si.get('faces', '—'), '' if si.get('complete', True) else ' (partiel)', tw['min_wall_mm'], tw.get('thin_faces', '—') if tw.get('checked') else _e(tw.get('skipped_reason'))) + (issues or tr("<tr><td colspan=2 class=ok>Aucune anomalie détectée</td></tr>"))
            + "</table>")
    return _save("analyse", _page(tr("Analyse 3D — {0}", name), body))


def simulation_report(name: str, r: dict[str, Any]) -> dict[str, Any]:
    res, p = r["results"], r["params"]
    sf = f"{res['safety_factor']:.2f}" if res.get("safety_factor") else tr("— (résistance non fournie)")
    body = (tr("<h2>Paramètres</h2><table><tr><td>Matériau</td><td>{0} E={1} MPa, ν={2}</td></tr><tr><td>Encastrement / charge</td><td>{3} / {4}, F={5} N</td></tr><tr><td>Maillage</td><td>{6:,} {7}, {8:,} nœuds</td></tr></table><h2>Résultats</h2><table><tr><td>Von Mises max</td><td>{9:.3f} MPa</td></tr><tr><td>Von Mises (99e centile)</td><td>{10:.3f} MPa</td></tr><tr><td>Déplacement max</td><td>{11:.4f} mm</td></tr><tr><td>Facteur de sécurité</td><td>{12}</td></tr></table><h2>Hypothèses</h2><ul>", _e(p.get('material_label')), p['youngs_modulus_mpa'], p['poisson_ratio'], p['fixed_side'], p['load_side'], p['force_n'], r['mesh']['elements'], r['mesh']['element_type'], r['mesh']['nodes'], res['von_mises_max_mpa'], res['von_mises_p99_mpa'], res['displacement_max_mm'], sf) + "".join(f"<li>{_e(a)}</li>" for a in r["assumptions"]) + "</ul>")
    return _save("simulation", _page(tr("Simulation — {0}", name), body))


def list_reports() -> list[dict[str, Any]]:
    return [{"name": name, "size": f["size"], "created_at": f["created_at"]} for f in files.store().list("reports")
            if (name := f["key"].partition("/")[2]).endswith(".html")]


def _key(name: str) -> str:
    if not re.fullmatch(r"[\w-]+\.html", name):
        raise FileNotFoundError(name)
    return f"reports/{name}"


def report_file(name: str) -> Response:
    return files.store().response(_key(name), "text/html")


def delete_report(name: str) -> None:
    key = _key(name)
    if not files.store().exists(key):
        raise FileNotFoundError(name)
    files.store().delete(key)
