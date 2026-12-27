"""Request schemas (validation at the API boundary)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Connection(BaseModel):
    """Driver id + the fields that driver declares (checked against the driver registry)."""
    model_config = ConfigDict(extra="allow")
    type: str = Field(default="none", max_length=64)

    @model_validator(mode="after")
    def _known_driver(self) -> "Connection":
        from ..printers.drivers import validate_connection
        cleaned = validate_connection(self.model_dump())
        for k in list((self.__pydantic_extra__ or {}).keys()):
            if k not in cleaned:
                del self.__pydantic_extra__[k]
            else:
                self.__pydantic_extra__[k] = cleaned[k]
        return self


class PrinterIn(_M):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["resin", "fdm"]
    manufacturer: str | None = None
    model: str | None = None
    catalog_id: str | None = None
    serial: str | None = None
    build_x: float | None = Field(default=None, gt=0)
    build_y: float | None = Field(default=None, gt=0)
    build_z: float | None = Field(default=None, gt=0)
    specs: dict[str, Any] = Field(default_factory=dict)
    connection: Connection = Field(default_factory=Connection)
    power_w: float | None = Field(default=None, ge=0)
    purchase_price: float | None = Field(default=None, ge=0)
    lifetime_hours: float | None = Field(default=None, gt=0)
    hours_used: float | None = Field(default=None, ge=0)
    notes: str | None = None


class PrinterPatch(PrinterIn):
    name: str | None = Field(default=None, min_length=1, max_length=120)  # type: ignore[assignment]
    kind: Literal["resin", "fdm"] | None = None  # type: ignore[assignment]
    connection: Connection | None = None  # type: ignore[assignment]
    specs: dict[str, Any] | None = None  # type: ignore[assignment]


class PrinterEventIn(_M):
    kind: Literal["maintenance", "note", "incident", "part_change"]
    message: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=dict)


class MaterialIn(_M):
    kind: Literal["resin", "filament"]
    name: str = Field(min_length=1, max_length=120)
    brand: str | None = None
    color: str | None = None
    color_hex: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    material_type: str | None = None
    diameter_mm: float | None = Field(default=None, gt=0)
    density_g_cm3: float | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, ge=0)
    package_size: float | None = Field(default=None, gt=0)
    quantity: float = Field(default=0, ge=0)
    low_stock_threshold: float | None = Field(default=None, ge=0)
    properties: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class MaterialPatch(MaterialIn):
    kind: Literal["resin", "filament"] | None = None  # type: ignore[assignment]
    name: str | None = Field(default=None, min_length=1, max_length=120)  # type: ignore[assignment]
    quantity: float | None = Field(default=None, ge=0)  # type: ignore[assignment]
    properties: dict[str, Any] | None = None  # type: ignore[assignment]


class StockAdjust(_M):
    delta: float
    reason: str = Field(min_length=1, max_length=300)


class ProfileIn(_M):
    name: str = Field(min_length=1)
    printer_id: int | None = None
    material_id: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class ProfilePatch(ProfileIn):
    name: str | None = None  # type: ignore[assignment]
    params: dict[str, Any] | None = None  # type: ignore[assignment]


class ConsumableIn(_M):
    name: str = Field(min_length=1)
    unit: str = "u"
    unit_cost: float = Field(default=0, ge=0)
    quantity: float = Field(default=0, ge=0)
    per_print_resin: float = Field(default=0, ge=0)
    per_print_fdm: float = Field(default=0, ge=0)
    low_stock_threshold: float | None = Field(default=None, ge=0)
    notes: str | None = None


class ConsumablePatch(ConsumableIn):
    name: str | None = None  # type: ignore[assignment]
    unit: str | None = None  # type: ignore[assignment]
    unit_cost: float | None = Field(default=None, ge=0)  # type: ignore[assignment]
    quantity: float | None = Field(default=None, ge=0)  # type: ignore[assignment]
    per_print_resin: float | None = Field(default=None, ge=0)  # type: ignore[assignment]
    per_print_fdm: float | None = Field(default=None, ge=0)  # type: ignore[assignment]


Status = Literal["planned", "printing", "success", "failed", "cancelled"]


class PrintIn(_M):
    name: str = Field(min_length=1)
    status: Status = "planned"
    printer_id: int | None = None
    model_id: int | None = None
    material_id: int | None = None
    profile_id: int | None = None
    started_at: float | None = None
    ended_at: float | None = None
    duration_s: float | None = Field(default=None, ge=0)
    material_used: float | None = Field(default=None, ge=0)
    params: dict[str, Any] = Field(default_factory=dict)
    cost: dict[str, Any] | None = None
    result_notes: str | None = None
    failure_reason: str | None = None


class PrintPatch(PrintIn):
    name: str | None = None  # type: ignore[assignment]
    status: Status | None = None  # type: ignore[assignment]
    params: dict[str, Any] | None = None  # type: ignore[assignment]


class ModelPatch(_M):
    name: str | None = None
    category: str | None = None
    source: str | None = None
    source_url: str | None = None
    license: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class AutomationIn(_M):
    name: str = Field(min_length=1)
    enabled: bool = True
    trigger: dict[str, Any]
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]]


class AutomationPatch(_M):
    name: str | None = None
    enabled: bool | None = None
    trigger: dict[str, Any] | None = None
    conditions: list[dict[str, Any]] | None = None
    actions: list[dict[str, Any]] | None = None


class MemoryIn(_M):
    content: str = Field(min_length=1, max_length=4000)
    category: str = "general"
    pinned: bool = False


class MemoryPatch(_M):
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    category: str | None = None
    pinned: bool | None = None


class ChatIn(_M):
    text: str = Field(min_length=1, max_length=50_000)
    attachment_ids: list[int] = Field(default_factory=list)
    provider_id: str | None = None


class DecisionIn(_M):
    decisions: dict[str, bool]


class SecretIn(_M):
    value: str = Field(min_length=1, max_length=4000)


class ProviderCfg(_M):
    id: str = Field(pattern=r"^[a-z0-9_\-]{1,40}$")
    type: Literal["anthropic", "openai", "openai_compatible"]
    name: str
    model: str = ""
    base_url: str | None = None
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    enabled: bool = True


class AiSettings(_M):
    default_provider: str
    providers: list[ProviderCfg]
    max_steps: int = Field(default=10, ge=1, le=30)


class CostSettings(_M):
    currency: str = "EUR"
    electricity_price_kwh: float | None = Field(default=None, ge=0)
    labor_rate_hour: float | None = Field(default=None, ge=0)
    failure_rate_pct: float = Field(default=0, ge=0, le=100)
    margin_pct: float = Field(default=0, ge=0, le=1000)


class GeneralSettings(_M):
    desktop_notifications: bool = True
    theme: Literal["system", "light", "dark"] = "system"
    glass: Literal["off", "light", "strong"] = "light"
    accent: Literal["blue", "violet", "pink", "red", "orange", "green", "teal"] = "blue"   # main colour   # translucent panels: none, light, strong ("liquid glass")
    default_min_wall_mm: float = Field(default=0.8, gt=0, le=20)


class BackupSettings(_M):
    keep: int = Field(default=10, ge=1, le=200)
    include_simulations: bool = False
    include_timelapses: bool = False


class SimulationSettings(_M):
    ccx_path: str | None = None


class AnalyzeIn(_M):
    min_wall_mm: float = Field(default=0.8, gt=0, le=20)
