"""Print cost calculator.

All inputs are explicit; nothing is guessed. Missing inputs produce a
warning and are excluded from the total rather than replaced by a default.

Units
  resin:     price per bottle / package_size in ml  -> cost per ml
  filament:  price per spool  / package_size in g   -> cost per g
  quantity:  ml (resin) or g (filament). It can be derived from a mesh
             volume: resin ml = cm³ ; filament g = cm³ × density.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from . import registry
from ..core.i18n import tr


class ConsumableUse(BaseModel):
    consumable_id: int
    quantity: float = Field(ge=0)


class CostInput(BaseModel):
    printer_id: int | None = None
    material_id: int | None = None
    # material
    material_quantity: float | None = Field(default=None, ge=0, description="ml (résine) ou g (filament)")
    model_volume_cm3: float | None = Field(default=None, ge=0)
    support_overhead_pct: float = Field(default=0, ge=0, le=500)
    material_unit_cost: float | None = Field(default=None, ge=0, description="surcharge du coût unitaire")
    # time & energy
    print_hours: float | None = Field(default=None, ge=0)
    power_w: float | None = Field(default=None, ge=0, description="surcharge de la puissance machine")
    electricity_price_kwh: float | None = Field(default=None, ge=0)
    post_processing_kwh: float = Field(default=0, ge=0, description="lavage/cuisson UV, kWh")
    # machine wear
    include_amortization: bool = True
    # consumables
    consumables: list[ConsumableUse] | None = None
    use_default_consumables: bool = True
    # labour & business
    labor_minutes: float = Field(default=0, ge=0)
    labor_rate_hour: float | None = Field(default=None, ge=0)
    failure_rate_pct: float | None = Field(default=None, ge=0, le=100)
    margin_pct: float | None = Field(default=None, ge=0, le=1000)
    quantity: int = Field(default=1, ge=1)


def defaults() -> dict[str, Any]:
    from ..core.db import get_setting
    return get_setting("costs", {"currency": "EUR", "electricity_price_kwh": None, "labor_rate_hour": None,
                                  "failure_rate_pct": 0, "margin_pct": 0})


def compute(inp: CostInput) -> dict[str, Any]:
    d = defaults()
    warnings: list[str] = []
    lines: list[dict[str, Any]] = []
    printer = registry.printers.find(inp.printer_id) if inp.printer_id else None
    material = registry.materials.find(inp.material_id) if inp.material_id else None
    kind = (printer or {}).get("kind") or ({"resin": "resin", "filament": "fdm"}.get((material or {}).get("kind", "")))

    # ---- material
    qty = inp.material_quantity
    unit = "ml" if kind == "resin" else "g"
    if qty is None and inp.model_volume_cm3 is not None:
        if kind == "resin":
            qty = inp.model_volume_cm3
        elif material and material.get("density_g_cm3"):
            qty = inp.model_volume_cm3 * material["density_g_cm3"]
        else:
            warnings.append(tr("Densité du filament inconnue : impossible de convertir le volume en grammes."))
        if qty is not None and inp.support_overhead_pct:
            qty *= 1 + inp.support_overhead_pct / 100
    unit_cost = inp.material_unit_cost
    if unit_cost is None and material:
        if material.get("price") is not None and material.get("package_size"):
            unit_cost = material["price"] / material["package_size"]
        else:
            warnings.append(tr("Prix ou contenance du matériau non renseigné."))
    if qty is not None and unit_cost is not None:
        lines.append({"key": "material", "label": tr("Matériau ({0:.1f} {1})", qty, unit), "amount": qty * unit_cost,
                      "detail": {"quantity": qty, "unit": unit, "unit_cost": unit_cost}})
    elif qty is None:
        warnings.append(tr("Quantité de matériau non renseignée."))

    # ---- electricity
    price_kwh = inp.electricity_price_kwh if inp.electricity_price_kwh is not None else d.get("electricity_price_kwh")
    power = inp.power_w if inp.power_w is not None else (printer or {}).get("power_w")
    kwh = 0.0
    if inp.print_hours is not None and power is not None:
        kwh += power / 1000 * inp.print_hours
    elif inp.print_hours is not None:
        warnings.append(tr("Puissance de l'imprimante inconnue : renseignez une valeur mesurée."))
    kwh += inp.post_processing_kwh
    if kwh and price_kwh is not None:
        lines.append({"key": "electricity", "label": tr("Électricité ({0:.3f} kWh)", kwh), "amount": kwh * price_kwh,
                      "detail": {"kwh": kwh, "price_kwh": price_kwh}})
    elif kwh and price_kwh is None:
        warnings.append(tr("Prix du kWh non configuré (Paramètres › Coûts)."))

    # ---- amortisation
    if inp.include_amortization and printer and inp.print_hours:
        if printer.get("purchase_price") and printer.get("lifetime_hours"):
            rate = printer["purchase_price"] / printer["lifetime_hours"]
            lines.append({"key": "amortization", "label": tr("Amortissement machine"),
                          "amount": rate * inp.print_hours, "detail": {"rate_hour": rate}})
        else:
            warnings.append(tr("Prix d'achat ou durée de vie de la machine non renseignés : amortissement ignoré."))

    # ---- consumables
    uses: list[tuple[dict[str, Any], float]] = []
    if inp.consumables:
        for u in inp.consumables:
            c = registry.consumables.find(u.consumable_id)
            if c:
                uses.append((c, u.quantity))
    elif inp.use_default_consumables and kind in ("resin", "fdm"):
        field = "per_print_resin" if kind == "resin" else "per_print_fdm"
        for c in registry.consumables.list(limit=500):
            if c.get(field):
                uses.append((c, c[field]))
    for c, q in uses:
        lines.append({"key": "consumable", "label": f"{c['name']} ({q:g} {c['unit']})",
                      "amount": q * (c.get("unit_cost") or 0),
                      "detail": {"consumable_id": c["id"], "quantity": q}})

    # ---- labour
    rate = inp.labor_rate_hour if inp.labor_rate_hour is not None else d.get("labor_rate_hour")
    if inp.labor_minutes:
        if rate is not None:
            lines.append({"key": "labor", "label": tr("Main-d'œuvre ({0:g} min)", inp.labor_minutes),
                          "amount": inp.labor_minutes / 60 * rate})
        else:
            warnings.append(tr("Taux horaire non configuré : main-d'œuvre ignorée."))

    subtotal = sum(l["amount"] for l in lines)
    fail = inp.failure_rate_pct if inp.failure_rate_pct is not None else (d.get("failure_rate_pct") or 0)
    fail_amount = subtotal * fail / 100 if fail else 0.0
    cost_unit = subtotal + fail_amount
    margin = inp.margin_pct if inp.margin_pct is not None else (d.get("margin_pct") or 0)
    price_unit = cost_unit * (1 + margin / 100)
    return {
        "currency": d.get("currency", "EUR"),
        "lines": lines,
        "subtotal": subtotal,
        "failure_overhead": fail_amount,
        "cost_per_unit": cost_unit,
        "margin_pct": margin,
        "price_per_unit": price_unit,
        "quantity": inp.quantity,
        "total_cost": cost_unit * inp.quantity,
        "total_price": price_unit * inp.quantity,
        "material_quantity": qty, "material_unit": unit,
        "warnings": warnings,
        "complete": not warnings,
    }
