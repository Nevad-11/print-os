"""Print queue, maintenance tracking and post-processing timers."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from ..core import db
from ..modules import maintenance, planner, postprocess, printqueue, registry
from ..printers.adapters import AdapterError

router = APIRouter()


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ================================================================== queue

class QueueIn(_M):
    name: str = Field(min_length=1, max_length=200)
    printer_id: int | None = None
    kind: Literal["resin", "fdm"] | None = None
    model_id: int | None = None
    material_id: int | None = None
    quantity: int = Field(default=1, ge=1, le=1000)
    material_estimate: float | None = Field(default=None, ge=0)
    duration_estimate_s: float | None = Field(default=None, ge=0)
    urgent: bool = False
    due_at: float | None = None
    notes: str | None = None


class QueuePatch(_M):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    printer_id: int | None = None
    kind: Literal["resin", "fdm"] | None = None
    model_id: int | None = None
    material_id: int | None = None
    quantity: int | None = Field(default=None, ge=1, le=1000)
    material_estimate: float | None = Field(default=None, ge=0)
    duration_estimate_s: float | None = Field(default=None, ge=0)
    urgent: bool | None = None
    due_at: float | None = None
    notes: str | None = None


class ReorderIn(_M):
    ids: list[int] = Field(min_length=1, max_length=1000)


class LaunchIn(_M):
    printer_id: int
    mode: Literal["send", "printer_file", "manual"]


class SplitIn(_M):
    quantity: int = Field(default=1, ge=1, le=1000)


class FinishIn(_M):
    result: Literal["success", "failed", "cancelled"]
    notes: str | None = Field(default=None, max_length=2000)


@router.get("/queue")
def queue_list(include_finished: bool = False) -> list[dict[str, Any]]:
    with db.connect():           # one reading of the database
        return printqueue.list_items(include_finished)


@router.post("/queue", status_code=201)
def queue_create(body: QueueIn) -> dict[str, Any]:
    return printqueue.create(body.model_dump())


@router.get("/queue/next/{printer_id}")
def queue_next(printer_id: int) -> dict[str, Any] | None:
    return printqueue.next_for(printer_id)


@router.post("/queue/reorder")
def queue_reorder(body: ReorderIn) -> list[dict[str, Any]]:
    return printqueue.reorder(body.ids)


@router.patch("/queue/{item_id}")
def queue_update(item_id: int, body: QueuePatch) -> dict[str, Any]:
    return printqueue.update(item_id, body.model_dump(exclude_unset=True))


@router.delete("/queue/{item_id}")
def queue_delete(item_id: int) -> dict[str, Any]:
    printqueue.delete(item_id)
    return {"deleted": item_id}


@router.post("/queue/{item_id}/file")
def queue_attach(item_id: int, file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        return printqueue.attach_file(item_id, file.filename or "fichier", file.file)
    except AdapterError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/queue/{item_id}/file")
def queue_detach(item_id: int) -> dict[str, Any]:
    return printqueue.remove_file(item_id)


@router.post("/queue/{item_id}/launch")
def queue_launch(item_id: int, body: LaunchIn) -> dict[str, Any]:
    return printqueue.launch(item_id, body.printer_id, body.mode)


@router.post("/queue/{item_id}/split")
def queue_split(item_id: int, body: SplitIn) -> dict[str, Any]:
    return printqueue.split(item_id, body.quantity)


@router.post("/queue/{item_id}/reset")
def queue_reset(item_id: int) -> dict[str, Any]:
    return printqueue.reset(item_id)


@router.post("/queue/{item_id}/finish")
def queue_finish(item_id: int, body: FinishIn) -> dict[str, Any]:
    return printqueue.finish(item_id, body.result, body.notes)


# ================================================================== maintenance

class TaskIn(_M):
    printer_id: int
    name: str = Field(min_length=1, max_length=200)
    component: str | None = Field(default=None, max_length=40)
    metric: Literal["hours", "prints", "layers", "days"]
    interval: float = Field(gt=0)
    warn_pct: float = Field(default=90, gt=0, le=100)
    consumable_id: int | None = None
    notes: str | None = None
    used_since: float = Field(default=0, ge=0, description="Usage already accumulated since the last service")


class TaskPatch(_M):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    component: str | None = None
    metric: Literal["hours", "prints", "layers", "days"] | None = None
    interval: float | None = Field(default=None, gt=0)
    warn_pct: float | None = Field(default=None, gt=0, le=100)
    consumable_id: int | None = None
    enabled: bool | None = None
    notes: str | None = None
    used_since: float | None = Field(default=None, ge=0)


class DoneIn(_M):
    notes: str | None = Field(default=None, max_length=2000)
    cost: float | None = Field(default=None, ge=0)
    consume: bool = False


@router.get("/maintenance/templates")
def maint_templates() -> dict[str, Any]:
    return {"metrics": maintenance.metrics_public(), "templates": maintenance.templates_public()}


@router.get("/maintenance/tasks")
def maint_tasks(printer_id: int | None = None) -> list[dict[str, Any]]:
    return maintenance.list_tasks(printer_id)


@router.get("/maintenance/counters/{printer_id}")
def maint_counters(printer_id: int) -> dict[str, Any]:
    c = maintenance.counters(printer_id)
    return {"hours": c["hours"], "prints": c["prints"], "layers": c["layers"],
            "layer_prints": c["_layer_prints"]}


@router.post("/maintenance/tasks", status_code=201)
def maint_create(body: TaskIn) -> dict[str, Any]:
    registry.printers.get(body.printer_id)
    if body.consumable_id:
        registry.consumables.get(body.consumable_id)
    data = body.model_dump(exclude={"used_since"})
    return maintenance.create(data, body.used_since)


@router.patch("/maintenance/tasks/{task_id}")
def maint_update(task_id: int, body: TaskPatch) -> dict[str, Any]:
    data = body.model_dump(exclude_unset=True, exclude={"used_since"})
    return maintenance.update(task_id, data, body.used_since)


@router.delete("/maintenance/tasks/{task_id}")
def maint_delete(task_id: int) -> dict[str, Any]:
    registry.maintenance_tasks.delete(task_id)
    return {"deleted": task_id}


@router.post("/maintenance/tasks/{task_id}/done")
def maint_done(task_id: int, body: DoneIn) -> dict[str, Any]:
    return maintenance.mark_done(task_id, body.notes, body.cost, body.consume)


@router.get("/maintenance/log")
def maint_log(printer_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    return maintenance.log(printer_id, min(max(limit, 1), 2000))


# ================================================================== post-processing

class StepIn(_M):
    step: Literal["wash", "dry", "cure", "other"]
    duration_s: float = Field(gt=0, le=48 * 3600)
    label: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=500)


class GroupIn(_M):
    print_id: int | None = None
    label: str | None = Field(default=None, max_length=200)
    steps: list[StepIn] = Field(min_length=1, max_length=10)
    start_now: bool = True


class TimerAction(_M):
    action: Literal["start", "pause", "resume", "extend", "finish", "cancel"]
    seconds: float | None = None


class PresetIn(_M):
    name: str = Field(min_length=1, max_length=120)
    step: Literal["wash", "dry", "cure", "other"]
    duration_s: float = Field(gt=0, le=48 * 3600)
    material_id: int | None = None
    notes: str | None = None


class PresetPatch(_M):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    step: Literal["wash", "dry", "cure", "other"] | None = None
    duration_s: float | None = Field(default=None, gt=0, le=48 * 3600)
    material_id: int | None = None
    notes: str | None = None


@router.get("/postprocess/timers")
def pp_timers(active: bool = True, print_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    return postprocess.list_timers(active, print_id, min(max(limit, 1), 1000))


@router.post("/postprocess/timers", status_code=201)
def pp_start(body: GroupIn) -> list[dict[str, Any]]:
    return postprocess.start_group([s.model_dump() for s in body.steps], body.print_id, body.label, body.start_now)


@router.post("/postprocess/timers/{timer_id}")
def pp_action(timer_id: int, body: TimerAction) -> dict[str, Any]:
    return postprocess.action(timer_id, body.action, body.seconds)


@router.delete("/postprocess/groups/{group_id}")
def pp_delete_group(group_id: str) -> dict[str, Any]:
    return {"deleted": postprocess.delete_group(group_id)}


@router.get("/postprocess/todo")
def pp_todo(days: int = 7) -> list[dict[str, Any]]:
    return postprocess.todo(min(max(days, 1), 90))


@router.post("/postprocess/todo/{print_id}/dismiss")
def pp_dismiss(print_id: int) -> dict[str, Any]:
    postprocess.dismiss(print_id)
    return {"ok": True}


@router.get("/postprocess/presets")
def pp_presets(material_id: int | None = None) -> list[dict[str, Any]]:
    return postprocess.presets(material_id)


@router.post("/postprocess/presets", status_code=201)
def pp_preset_create(body: PresetIn) -> dict[str, Any]:
    if body.material_id:
        registry.materials.get(body.material_id)
    return registry.postprocess_presets.create(body.model_dump())


@router.patch("/postprocess/presets/{preset_id}")
def pp_preset_update(preset_id: int, body: PresetPatch) -> dict[str, Any]:
    return registry.postprocess_presets.update(preset_id, body.model_dump(exclude_unset=True))


@router.delete("/postprocess/presets/{preset_id}")
def pp_preset_delete(preset_id: int) -> dict[str, Any]:
    registry.postprocess_presets.delete(preset_id)
    return {"deleted": preset_id}


# ================================================================== workshop planner

class ApplyIn(_M):
    assign_printers: bool = False


@router.get("/planner/settings")
def planner_settings() -> dict[str, Any]:
    return planner.load_settings().model_dump(mode="json")


@router.put("/planner/settings")
def planner_settings_put(body: planner.PlannerSettings) -> dict[str, Any]:
    from ..core.db import audit
    from ..core.events import bus
    planner.save_settings(body)
    audit("user", "planner.settings", {})
    bus.emit("planner.changed", {})
    return body.model_dump(mode="json")


@router.get("/planner/plan")
def planner_plan() -> dict[str, Any]:
    return planner.compute()


@router.post("/planner/apply")
def planner_apply(body: ApplyIn) -> dict[str, Any]:
    return planner.apply(body.assign_printers)


class PinIn(_M):
    item_id: int
    printer_id: int
    start_at: float
    pin_id: str | None = None   # moves this pin instead of placing another copy


@router.post("/planner/pins")
def planner_pin(body: PinIn) -> dict[str, Any]:
    """A print dragged in the calendar: this copy keeps this printer and launch time; the rest of the plan
    is arranged around it."""
    return planner.set_pin(body.item_id, body.printer_id, body.start_at, body.pin_id)


@router.delete("/planner/pins/{pin_id}")
def planner_unpin(pin_id: str) -> dict[str, Any]:
    return {"removed": planner.remove_pin(pin_id)}


@router.delete("/planner/pins")
def planner_unpin_all() -> dict[str, Any]:
    return {"removed": planner.remove_pin(None)}


# ------------------------------------------------------------------ automatic launches
class AutoModeIn(_M):
    mode: Literal["off", "confirm", "auto"]


@router.put("/planner/autostart/printers/{printer_id}")
def autostart_mode(printer_id: int, body: AutoModeIn) -> dict[str, Any]:
    from ..modules import autostart
    try:
        return autostart.set_mode(printer_id, body.mode)
    except autostart.AutostartError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/planner/autostart")
def autostart_list() -> dict[str, Any]:
    from ..modules import autostart
    return {"modes": {str(k): v for k, v in autostart.modes().items()}, "programmed": autostart.schedule()}


class ProgramIn(_M):
    printer_id: int
    item_id: int
    start_at: float
    plate_confirmed: bool = False
    item_updated_at: float | None = None


@router.post("/planner/autostart", status_code=201)
def autostart_program(body: ProgramIn) -> dict[str, Any]:
    """Programs one automatic start (plate confirmed mode: the confirmation is required)."""
    from ..modules import autostart
    try:
        return autostart.program(body.printer_id, body.item_id, body.start_at, body.plate_confirmed,
                                 item_updated_at=body.item_updated_at)
    except autostart.AutostartError as e:
        raise HTTPException(409, str(e)) from e


@router.delete("/planner/autostart/{entry_id}")
def autostart_cancel(entry_id: str) -> dict[str, Any]:
    from ..modules import autostart
    e = autostart.cancel(entry_id, reason="user")
    if not e:
        raise HTTPException(404, "not found")
    return e
