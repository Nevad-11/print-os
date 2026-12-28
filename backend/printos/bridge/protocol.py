"""What a Bridge and PRINT OS Cloud say to each other (version 1). Both sides import this file and check what
they receive against it: an unknown message, command or field is refused, never interpreted.

The link is one WebSocket opened by the Bridge (nothing listens in the workshop). After a signed greeting:

    Bridge → cloud   printers (what is there, with its state), status (changes), events (numbered, resent until
                     acknowledged), result (of a command), print_progress, work_progress
    cloud → Bridge   welcome, pending, revoked, ack, command

Commands form a closed list. None carries code, a path, a URL, G-code or free text to run.

A print asked from the cloud (print.send) names a file by its size and SHA-256. The Bridge fetches it itself, from the
cloud it is associated with and nowhere else, checks it, sends it to the machine, then asks the cloud for the start:
until that answer, whoever asked can still cancel, and without it nothing starts. Both requests are signed with the
Bridge's key. Each print is asked once and carried out at most once.

A camera watched from the cloud (camera.watch) opens a second WebSocket, also from the Bridge, signed, for that camera
and that time only. There the cloud asks for one picture after another and the Bridge answers each request with a
picture (one binary message) or with the reason why there is none. The cloud stops asking when nobody watches.

A timelapse is recorded and encoded in the workshop. Its record travels in the journal ("film"); once the film is
finished and its size and SHA-256 are known to the cloud, the Bridge brings it up in pieces, with signed requests:
POST …/offer (how much is there already?), PUT …/poster, PUT …/parts/{offset}, POST …/end (whole: check and keep it).

The failure watch runs in the workshop. Its checks travel in the journal ("watch"); only the one that raised an alert
carries its picture. How a camera films and watches can be changed from the cloud (timelapse.setup, watch.setup); which
camera it is, and whether an AI provider looks at its pictures, are decided in the workshop.

The commands of the machine page (machine.control) are those the machine announces, with typed arguments: there is no
G-code console here. The files kept on a printer (files.*) are named as the machine itself lists them. What is only
read (READS) is asked often and changes nothing: it is neither recorded nor logged.

A computer of the workshop can compute for the workspace (permission "computing"): its engines are described
(compute.describe, slicer.catalog, slicer.resolve), and work.start gives it a work, slicing or simulation, as typed
values. The Bridge fetches the models itself (GET …/inputs/{n}, checked by their SHA-256), runs its own engine with
the settings PRINT OS allows, tells how far it is (work_progress), then brings up what came out: POST …/announce (names
from a closed list, sizes, SHA-256; how much is there already?), PUT …/outputs/{name}/{offset}, POST …/end (the result,
or why there is none). Nothing moves in the workshop, so a work that was cut short is simply taken up again.

What this computer has in its library, the photos of its prints and the notes of its assistant are copied to the
workspace when an administrator asks for it (library.copy) and the permission "library" was given here. The Bridge goes
through them one by one, in the order of the numbers it gave them: POST …/offer (what it is; here already, or how much
of its file is?), PUT …/parts/{offset}, PUT …/keep (whole: check and record it; with the thumbnail of a model), then
POST …/end. What stays here is offered too, as the reason why. Nothing is taken out of this computer.

The assistant of the workspace can ask the AI models of this computer (permission "assistant"). ai.models says what they
are, ai.ask announces a question by its size and SHA-256: the Bridge fetches it (GET …/question), asks the server that
was set in the workshop for this model, and brings the answer, or why there is none (POST …/answer).
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import zlib
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from ..camera.settings import TimelapseDefaults, WatchSettings

VERSION = 1
LINK_PATH = "/api/bridge/link"
PAIR_PATH = "/api/bridge/pair"
PRINT_PATH = "/api/bridge/prints/{job}/{step}"
CAMERA_PATH = "/api/bridge/cameras/{stream}"
FILM_PATH = "/api/bridge/films/{film}/{step}"
WORK_PATH = "/api/bridge/works/{job}/{step}"
COPY_PATH = "/api/bridge/copies/{job}/{step}"
ASK_PATH = "/api/bridge/asks/{job}/{step}"
MAX_PRINT_FILE = 4 * 1024 ** 3
START_WITHIN = 3600.0                 # seconds after which a print that has not started is given up
MAX_MESSAGE = 512 * 1024
MAX_PICTURE = 400 * 1024
MAX_WATCH_PICTURE = 120 * 1024         # of an alert, which travels with it in the journal
PICTURE_EVERY = 0.5                   # seconds between two pictures of a camera, at least (kept by both sides)
CAMERAS_AT_ONCE = 4                   # watched through one Bridge
MAX_FILM = 512 * 1024 ** 2
FILM_PART = 4 * 1024 ** 2             # largest piece of a film, or of what a work produced, in one request
MAX_SPEC = 300 * 1024                 # of a work, in its command
MAX_COPIED = 256 * 1024 ** 2          # a model copied from the library of this computer
MAX_PACKED = 440 * 1024               # of a compressed answer, in its message
MAX_QUESTION = 24 * 1024 ** 2         # to an AI model: the whole conversation, its pictures included
MAX_ANSWER = 3 * 1024 ** 2            # smaller than what one request may bring (FILM_PART)
MAX_MODELS = 500
# WebSocket close codes
CLOSE_BAD, CLOSE_REFUSED, CLOSE_PENDING, CLOSE_REPLACED = 4400, 4403, 4409, 4410


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ------------------------------------------------------------------ identity

def signed_text(audience: str, device_id: str, nonce: str) -> bytes:
    """What the Bridge signs to prove who it is. The audience (address of the cloud it dialled) keeps a dishonest
    server from replaying the signature elsewhere."""
    return "\n".join(("printos-bridge-link-v1", audience, device_id, nonce)).encode()


def signed_request(audience: str, device_id: str, job: str, step: str) -> bytes:
    """What the Bridge signs to fetch the file of a print (step "file") or to ask for its start (step "start")."""
    return "\n".join(("printos-bridge-print-v1", audience, device_id, job, step)).encode()


def signed_camera(audience: str, device_id: str, stream: str) -> bytes:
    """What the Bridge signs to open the link of one camera."""
    return "\n".join(("printos-bridge-camera-v1", audience, device_id, stream)).encode()


def signed_film(audience: str, device_id: str, film: str, step: str, sha256: str) -> bytes:
    """What the Bridge signs to bring up a film. `sha256`: of what this request carries, "" for nothing."""
    return "\n".join(("printos-bridge-film-v1", audience, device_id, film, step, sha256)).encode()


def signed_work(audience: str, device_id: str, job: str, step: str, sha256: str) -> bytes:
    """What the Bridge signs to fetch the models of a work and to bring up what came out of it, as for a film."""
    return "\n".join(("printos-bridge-work-v1", audience, device_id, job, step, sha256)).encode()


def signed_copy(audience: str, device_id: str, job: str, step: str, sha256: str) -> bytes:
    """What the Bridge signs to copy its library to the workspace, as for a film."""
    return "\n".join(("printos-bridge-copy-v1", audience, device_id, job, step, sha256)).encode()


def signed_ask(audience: str, device_id: str, job: str, step: str, sha256: str) -> bytes:
    """What the Bridge signs to fetch a question to its AI models and to bring the answer, as for a film."""
    return "\n".join(("printos-bridge-ask-v1", audience, device_id, job, step, sha256)).encode()


def fingerprint(public_key: str) -> str:
    """Shown on both sides when associating: same text, same key."""
    h = base64.b32encode(hashlib.sha256(base64.b64decode(public_key)).digest()).decode()[:20]
    return "-".join(h[i:i + 5] for i in range(0, 20, 5))


class PairIn(_M):
    code: str = Field(min_length=8, max_length=20)
    public_key: str = Field(min_length=44, max_length=44)          # Ed25519, base64
    name: str = Field(min_length=1, max_length=80)
    app_version: str = Field(max_length=40)
    platform: str = Field(max_length=80)


class PairCheckIn(_M):
    code: str = Field(min_length=8, max_length=20)


# ------------------------------------------------------------------ state

# What leaves the workshop about a machine. Not its address, serial number, camera URL, access code nor raw data.
LIVE_FIELDS = ("online", "state", "state_label", "progress", "layer_current", "layer_total", "elapsed_s",
               "remaining_s", "remaining_is_estimate", "filename", "error", "commands", "updated_at")


class Storage(_M):
    """What can be done with the files kept on a machine."""
    list: bool = False
    delete: bool = False
    start: bool = False
    locations: tuple[Annotated[str, Field(max_length=20)], ...] = Field(default=("local",), max_length=5)


class Live(_M):
    online: bool | None = None
    state: str = Field(max_length=40)
    state_label: str | None = Field(default=None, max_length=200)
    progress: float | None = None
    layer_current: int | None = None
    layer_total: int | None = None
    elapsed_s: float | None = None
    remaining_s: float | None = None
    remaining_is_estimate: bool | None = None
    filename: str | None = Field(default=None, max_length=500)
    temperatures: dict[Annotated[str, Field(max_length=60)], float | None] = Field(default_factory=dict, max_length=60)
    has_camera: bool = False
    tells_layers: bool = False
    error: str | None = Field(default=None, max_length=500)
    commands: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=20)
    accepts: list[Annotated[str, Field(max_length=20)]] | None = Field(default=None, max_length=40)
    storage: "Storage | None" = None
    updated_at: float | None = None


def public_live(status: dict[str, Any], unreachable: str, accepts: list[str] | None = None, layers: bool = False,
                storage: dict[str, Any] | None = None) -> dict[str, Any]:
    """The part of a printer's status that may be sent. `accepts`: extensions of the files it can receive and start,
    empty when it does not say; None when it cannot. `layers`: this kind of machine tells which layer it prints."""
    out = {k: status.get(k) for k in LIVE_FIELDS if status.get(k) is not None}
    out["online"] = status.get("online")
    out["temperatures"] = {str(k)[:60]: float(v) for k, v in list((status.get("temperatures") or {}).items())[:60]
                           if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
    out["has_camera"] = bool((status.get("camera") or {}).get("available"))
    out["tells_layers"] = layers
    if not status.get("online") and out.get("error"):
        out["error"] = unreachable                # a connection error quotes the printer's address
    for k in ("layer_current", "layer_total"):
        if out.get(k) is not None:
            out[k] = int(out[k])
    for k, n in (("state_label", 200), ("filename", 500), ("error", 500)):
        if out.get(k) is not None:
            out[k] = str(out[k])[:n]
    out["commands"] = [str(c)[:40] for c in (out.get("commands") or [])][:20]
    if accepts is not None:
        out["accepts"] = [str(x)[:20] for x in accepts][:40]
    if storage is not None:
        out["storage"] = storage
    return Live.model_validate(out).model_dump(exclude_none=True) | {"online": out["online"]}


# How a printer or a print of the Bridge is named. Its number alone is not enough: after a backup is restored, the
# same number can be given to something else.
Ref = Annotated[str, Field(pattern=r"^\d{1,15}-\d{1,16}$")]


def ref(row: dict[str, Any]) -> str:
    return f"{row['id']}-{round(row['created_at'] * 1000)}"


class CameraUse(_M):
    """How the camera of a printer is used, for what is shared with the workspace. Which camera it is never leaves."""
    timelapse: TimelapseDefaults | None = None
    watch: WatchSettings | None = None


class PrinterState(_M):
    id: Ref
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["resin", "fdm"]
    manufacturer: str | None = Field(default=None, max_length=120)
    model: str | None = Field(default=None, max_length=120)
    catalog_id: str | None = Field(default=None, max_length=120)
    build: tuple[float | None, float | None, float | None] = (None, None, None)
    camera: CameraUse | None = None
    live: Live


# ------------------------------------------------------------------ events

JobId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]


class PrintRecord(_M):
    """A print followed by the Bridge, as it stands now (sent again at each change)."""
    id: Ref
    job: JobId | None = None                                     # asked from the cloud (print.send)
    printer: Ref
    name: str = Field(min_length=1, max_length=500)
    status: Literal["printing", "success", "failed", "cancelled"]
    started_at: float | None = None
    ended_at: float | None = None
    duration_s: float | None = Field(default=None, ge=0)
    layers_printed: int | None = Field(default=None, ge=0)
    layer_total: int | None = Field(default=None, ge=0)
    failure_reason: str | None = Field(default=None, max_length=1000)


class PrinterLog(_M):
    """A line of a printer's log: connected, unreachable, error."""
    printer: Ref
    kind: Literal["printer.online", "printer.offline", "printer.error"]
    message: str = Field(max_length=500)


class PrintJob(_M):
    """How a print asked from the cloud ended up. "unknown": the Bridge stopped while the machine was being started."""
    job: JobId
    status: Literal["started", "failed", "cancelled", "unknown"]
    message: str | None = Field(default=None, max_length=1000)


class FilmRecord(_M):
    """A timelapse of the workshop, as it stands now (sent again at each change).

    done with a SHA-256   the film is about to be brought up
    done without          it stays in the workshop, `error` says why
    left                  nothing more will come, whatever its state was"""
    id: Ref
    printer: Ref
    print: Ref | None = None
    name: str = Field(default="", max_length=500)
    status: Literal["recording", "encoding", "done", "failed", "cancelled", "left"]
    mode: Literal["interval", "layer"] = "interval"
    interval_s: float | None = Field(default=None, ge=0)
    every_n_layers: int | None = Field(default=None, ge=1)
    fps: int = Field(default=30, ge=1, le=240)
    frames: int = Field(default=0, ge=0)
    started_at: float | None = None
    ended_at: float | None = None
    duration_s: float | None = Field(default=None, ge=0)
    size: int | None = Field(default=None, ge=1, le=MAX_FILM)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    error: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _whole(self) -> "FilmRecord":
        if (self.sha256 is None) != (self.size is None) or (self.sha256 and self.status != "done"):
            raise ValueError("size and sha256 go together, with a finished film")
        return self


class WatchRecord(_M):
    """A check of the failure watch. `kind`: of the alert it raised, whose picture (JPEG, base64) comes with it.
    `dismissed`: someone in the workshop said that this alert was a false alarm (without its kind if it was told before)."""
    id: Ref
    printer: Ref
    print: Ref | None = None
    layer: int | None = Field(default=None, ge=0)
    method: Literal["local", "ai"]
    verdict: Literal["ok", "suspect", "failed", "unclear", "error"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    reason: str = Field(default="", max_length=500)
    still: int = Field(default=0, ge=0)                          # checks in a row without a visible change
    kind: Literal["frozen", "black", "still", "ai_failed", "ai_suspect"] | None = None
    dismissed: bool = False
    picture: str | None = Field(default=None, max_length=MAX_WATCH_PICTURE * 4 // 3 + 4)


class PrintEvent(_M):
    seq: int = Field(ge=1)
    ts: float
    type: Literal["print"]
    data: PrintRecord


class LogEvent(_M):
    seq: int = Field(ge=1)
    ts: float
    type: Literal["printer_log"]
    data: PrinterLog


class JobEvent(_M):
    seq: int = Field(ge=1)
    ts: float
    type: Literal["print_job"]
    data: PrintJob


class FilmEvent(_M):
    seq: int = Field(ge=1)
    ts: float
    type: Literal["film"]
    data: FilmRecord


class WatchEvent(_M):
    seq: int = Field(ge=1)
    ts: float
    type: Literal["watch"]
    data: WatchRecord


Event = Annotated[Union[PrintEvent, LogEvent, JobEvent, FilmEvent, WatchEvent], Field(discriminator="type")]


# ------------------------------------------------------------------ commands

class ScanArgs(_M):
    pass


class AddArgs(_M):
    found: str = Field(min_length=8, max_length=64)              # reference given by the last scan of this Bridge
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["resin", "fdm"]


class PrinterArgs(_M):
    printer: Ref


class MachineArgs(_M):
    printer: Ref
    action: Literal["pause", "resume", "stop"]


class SendArgs(_M):
    printer: Ref
    job: JobId
    name: str = Field(min_length=1, max_length=300)              # of the print, shown in the workshop
    file: str = Field(pattern=r'^[^/\\:*?"<>|\x00-\x1f]{1,200}$')     # a name, never a path
    size: int = Field(ge=1, le=MAX_PRINT_FILE)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CancelArgs(_M):
    job: JobId


class CameraArgs(_M):
    printer: Ref
    stream: JobId


class StartFilmArgs(_M):
    """What is not said is taken from the settings of this printer's camera, in the workshop."""
    printer: Ref
    mode: Literal["interval", "layer"] | None = None
    interval_s: float | None = Field(default=None, ge=1, le=3600)
    every_n_layers: int | None = Field(default=None, ge=1, le=1000)
    delay_s: float | None = Field(default=None, ge=0, le=30)
    fps: int | None = Field(default=None, ge=1, le=60)


class StopFilmArgs(_M):
    film: Ref
    cancel: bool = False


class FilmSetupArgs(_M):
    printer: Ref
    settings: TimelapseDefaults


class WatchSetupArgs(_M):
    printer: Ref
    settings: WatchSettings


class WatchTestArgs(_M):
    printer: Ref


class DismissArgs(_M):
    check: Ref


class ControlArgs(_M):
    """One command of the machine page. No free text: names are those the machine announced (machine.describe)."""
    printer: Ref
    action: Literal["jog", "home", "motors_off", "set_temp", "set_fan", "set_light", "calibrate", "macro", "save_config", "emergency_stop"]
    axis: Literal["x", "y", "z"] | None = None
    axes: list[Literal["x", "y", "z"]] | None = Field(default=None, max_length=3)
    distance: float | None = Field(default=None, ge=-100, le=100)
    heater: str | None = Field(default=None, max_length=100)
    target: float | None = Field(default=None, ge=0, le=500)
    fan: str | None = Field(default=None, max_length=100)
    speed: float | None = Field(default=None, ge=0, le=1)
    light: str | None = Field(default=None, max_length=100)
    value: float | None = Field(default=None, ge=0, le=1)
    id: str | None = Field(default=None, max_length=120)             # of a calibration
    name: str | None = Field(default=None, max_length=120)           # of a macro


class TaskArgs(_M):
    printer: Ref
    task: str = Field(min_length=1, max_length=40)


FilePath = Annotated[str, Field(min_length=1, max_length=500)]


class ListFilesArgs(_M):
    printer: Ref
    location: Literal["local", "usb"] = "local"


class DeleteFilesArgs(_M):
    printer: Ref
    paths: list[FilePath] = Field(min_length=1, max_length=200)


class StartFileArgs(_M):
    printer: Ref
    job: JobId                                                       # comes back with the print (PrintRecord.job)
    path: FilePath
    name: str = Field(min_length=1, max_length=300)


# ---- works: what a computer of the workshop computes for the workspace

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ModelFormat = Literal["stl", "obj", "3mf", "step", "stp", "amf", "ply", "off"]
PresetName = Annotated[str, Field(min_length=1, max_length=300)]


class WorkFile(_M):
    """A model, fetched by its place in the list."""
    name: str = Field(max_length=200)                                # for the messages
    format: ModelFormat
    size: int = Field(ge=1, le=MAX_PRINT_FILE)
    sha256: Sha256
    copies: int = Field(default=1, ge=1, le=50)


class WorkPreset(_M):
    """A system preset of the engine, and the values changed on top. They are checked by the Bridge as the workshop's own."""
    name: PresetName
    inherits: PresetName | None = None
    values: dict[Annotated[str, Field(max_length=80)], Any] = Field(default_factory=dict, max_length=700)


class PresetsArgs(_M):
    machine: WorkPreset
    process: WorkPreset
    filament: WorkPreset


class SliceSpec(PresetsArgs):
    kind: Literal["slice"] = "slice"
    models: list[WorkFile] = Field(min_length=1, max_length=20)
    orient: bool = False
    allow_rotations: bool = False
    export_3mf: bool = True


Side = Literal["x-", "x+", "y-", "y+", "z-", "z+"]
Force = Annotated[float, Field(ge=-1e9, le=1e9)]


class SimulateParams(_M):
    """As the engine's own (simulation/fea.py), within what a part can be."""
    youngs_modulus_mpa: float = Field(gt=0, le=1e7)
    poisson_ratio: float = Field(gt=-1, lt=0.5)
    strength_mpa: float | None = Field(default=None, gt=0, le=1e7)
    fixed_side: Side
    load_side: Side
    force_n: list[Force] = Field(min_length=3, max_length=3)
    side_tolerance_pct: float = Field(default=1.0, gt=0, le=20)
    mesh_size_mm: float | None = Field(default=None, gt=0, le=1e4)
    quality: Literal["fast", "balanced", "precise"] = "balanced"
    solver: Literal["auto", "iterative", "direct"] = "auto"
    element_order: Literal[1, 2] = 2


class SimulateSpec(_M):
    kind: Literal["simulate"] = "simulate"
    models: list[WorkFile] = Field(min_length=1, max_length=1)
    params: SimulateParams


class WorkArgs(_M):
    job: JobId
    label: str = Field(max_length=200)                               # shown in the workshop
    spec: SliceSpec | SimulateSpec = Field(discriminator="kind")


class RefreshArgs(_M):
    refresh: bool = False                                            # look again rather than say what is known


# ---- the library of this computer, copied to the workspace
CopyKind = Literal["model", "photo", "memory"]
Left = Literal["missing", "large", "unreadable", "damaged"]          # why something stays on this computer only


class CopyArgs(_M):
    job: JobId
    what: list[CopyKind] = Field(min_length=1, max_length=3)


class CopiedStats(_M):
    """What the analysis of a model found, in a few numbers."""
    dimensions_mm: list[float] | None = Field(default=None, min_length=3, max_length=3)
    volume_cm3: float | None = None
    triangles: int | None = Field(default=None, ge=0)
    score: float | None = None
    printable: bool | None = None


class CopiedModel(_M):
    kind: Literal["model"] = "model"
    ref: Ref
    name: str = Field(max_length=500)
    category: str | None = Field(default=None, max_length=200)
    source: str | None = Field(default=None, max_length=500)
    source_url: str | None = Field(default=None, max_length=2000)
    license: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=20_000)
    tags: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=100)
    stats: CopiedStats | None = None
    file_name: str = Field(max_length=300)
    format: Literal["stl", "obj", "3mf"]
    size: int = Field(ge=1, le=MAX_COPIED)
    sha256: Sha256
    prints: list[Ref] = Field(default_factory=list, max_length=2000)   # made from it
    created_at: float


class CopiedPhoto(_M):
    kind: Literal["photo"] = "photo"
    ref: Ref
    print: Ref
    caption: str | None = Field(default=None, max_length=2000)
    size: int = Field(ge=1, le=2 * FILM_PART)                         # rebuilt here: a JPEG and nothing else
    sha256: Sha256
    created_at: float


class CopiedNote(_M):
    kind: Literal["memory"] = "memory"
    ref: Ref
    category: str = Field(default="general", max_length=200)
    content: str = Field(min_length=1, max_length=20_000)
    source: str = Field(default="user", max_length=100)
    pinned: bool = False
    created_at: float


class LeftHere(_M):
    kind: Literal["left"] = "left"
    of: CopyKind
    why: Left


class CopyOffer(_M):
    number: int = Field(ge=1)                                         # its place among all that this copy goes through
    item: CopiedModel | CopiedPhoto | CopiedNote | LeftHere = Field(discriminator="kind")


class CopyEnd(_M):
    error: str | None = Field(default=None, max_length=1000)         # stopped here, and why


# ---- the AI models of this computer
class AskArgs(_M):
    job: JobId
    size: int = Field(ge=1, le=MAX_QUESTION)
    sha256: Sha256
    seconds: float = Field(ge=1, le=900)                             # for the model to answer


class AiQuestion(_M):
    """What a model is asked, in the protocol of OpenAI (Chat Completions), and nothing more of it."""
    model: str = Field(min_length=1, max_length=200)
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=5000)
    tools: list[dict[str, Any]] | None = Field(default=None, max_length=200)


class AiAnswer(_M):
    body: dict[str, Any] | None = None                               # as the server gave it
    problem: str | None = Field(default=None, max_length=500)        # or why there is none


class AiModels(_M):
    models: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=MAX_MODELS)
    servers: int = Field(default=0, ge=0)                            # set in the workshop
    silent: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=20)      # those that do not answer, by name


# What the Bridge's owner decides on the Bridge itself.
Permission = Literal["discovery", "machine_control", "remote_prints", "cameras", "timelapses", "failure_watch", "manual_control", "printer_files", "computing", "library", "assistant"]
# name -> (arguments, what must have been allowed)
COMMANDS: dict[str, tuple[type[_M], Permission | None]] = {
    "printers.scan": (ScanArgs, "discovery"),
    "printers.add": (AddArgs, "discovery"),
    "printer.reconnect": (PrinterArgs, None),
    "printer.command": (MachineArgs, "machine_control"),
    "print.send": (SendArgs, "remote_prints"),
    "print.cancel": (CancelArgs, None),
    "timelapse.start": (StartFilmArgs, "timelapses"),
    "timelapse.stop": (StopFilmArgs, "timelapses"),
    "timelapse.setup": (FilmSetupArgs, "timelapses"),
    "watch.setup": (WatchSetupArgs, "failure_watch"),
    "watch.test": (WatchTestArgs, "failure_watch"),
    "watch.dismiss": (DismissArgs, "failure_watch"),
    "camera.watch": (CameraArgs, "cameras"),
    "machine.describe": (PrinterArgs, "manual_control"),
    "machine.control": (ControlArgs, "manual_control"),
    "machine.task": (TaskArgs, "manual_control"),
    "files.list": (ListFilesArgs, "printer_files"),
    "files.delete": (DeleteFilesArgs, "printer_files"),
    "files.start": (StartFileArgs, "remote_prints"),
    "compute.describe": (RefreshArgs, "computing"),
    "slicer.catalog": (RefreshArgs, "computing"),
    "slicer.resolve": (PresetsArgs, "computing"),
    "work.start": (WorkArgs, "computing"),
    "work.cancel": (CancelArgs, None),
    "library.copy": (CopyArgs, "library"),
    "library.stop": (CancelArgs, None),
    "ai.models": (RefreshArgs, "assistant"),
    "ai.ask": (AskArgs, "assistant"),
}
READS = {"machine.describe", "machine.task", "files.list", "compute.describe", "slicer.catalog", "slicer.resolve", "ai.models"}


def stops(name: str, args: dict[str, Any]) -> bool:
    """What must reach the machine however many commands are waiting."""
    return (name, args.get("action")) in (("printer.command", "stop"), ("printer.command", "pause"), ("machine.control", "emergency_stop"))


def logged(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """What is written down of a command. The settings of a work are long, and nobody will read them there."""
    return {"job": args["job"], "label": args["label"], "kind": args["spec"]["kind"]} if name == "work.start" else args


# Only declared to the cloud. Acting on a machine from afar, and seeing the workshop, are off until allowed there.
DEFAULT_POLICY: dict[Permission, bool] = {"discovery": True, "machine_control": False, "remote_prints": False, "cameras": False, "timelapses": False,
                                       "failure_watch": False, "manual_control": False, "printer_files": False, "computing": False, "library": False, "assistant": False}


class Found(_M):
    """A printer seen on the workshop's network."""
    ref: str
    name: str = Field(max_length=200)
    driver: str = Field(max_length=64)
    driver_name: str = Field(max_length=200)
    kinds: list[Literal["resin", "fdm"]]
    model: str | None = Field(default=None, max_length=200)
    known: bool = False
    needs_code: bool = False                      # its access code must be typed on the Bridge


Name = Annotated[str, Field(max_length=200)]


class Heater(_M):
    id: Name
    label: Name
    current: float | None = None
    target: float | None = None
    max: float
    off_in: int | None = None                     # seconds before it is switched off, for what was heated from the cloud


class Fan(_M):
    id: Name
    label: Name
    speed: float | None = None


class Light(_M):
    id: Name
    label: Name
    kind: Literal["pwm", "switch"]
    value: float | None = None


class Calibration(_M):
    id: Name
    label: Name
    command: Name
    needs_home: bool = False
    target: bool = False
    heater: Name | None = None
    max: float | None = None


class Macro(_M):
    name: Name
    description: str | None = Field(default=None, max_length=200)


class Machine(_M):
    """What a machine offers now (printers/control.py), without its console."""
    available: bool
    reason: str | None = Field(default=None, max_length=500)
    protocol: str | None = Field(default=None, max_length=40)
    state: str | None = Field(default=None, max_length=40)
    busy: bool = False
    axes: list[Literal["x", "y", "z"]] = []
    jog_steps: list[float] = Field(default=[], max_length=10)
    homed: str | None = Field(default=None, max_length=10)
    position: list[float] | None = Field(default=None, max_length=3)
    home: bool = False
    motors_off: bool = False
    heaters: list[Heater] = Field(default=[], max_length=40)
    fans: list[Fan] = Field(default=[], max_length=40)
    lights: list[Light] = Field(default=[], max_length=40)
    calibrations: list[Calibration] = Field(default=[], max_length=60)
    macros: list[Macro] = Field(default=[], max_length=200)
    emergency_stop: bool = False
    save_config: bool = False
    notes: list[Annotated[str, Field(max_length=500)]] = Field(default=[], max_length=10)


def _only(model: type[_M], rows: Any, most: int) -> list[dict[str, Any]]:
    return [{k: v[:200] if isinstance(v, str) else v for k, v in r.items() if k in model.model_fields} for r in (rows or [])[:most]]


def public_machine(d: dict[str, Any]) -> Machine:
    out = {k: d[k] for k in ("available", "protocol", "state", "busy", "axes", "jog_steps", "homed", "position", "home", "motors_off", "emergency_stop",
                             "save_config") if d.get(k) is not None}
    return Machine.model_validate(out | {
        "heaters": _only(Heater, d.get("heaters"), 40), "fans": _only(Fan, d.get("fans"), 40), "lights": _only(Light, d.get("lights"), 40),
        "calibrations": _only(Calibration, d.get("calibrations"), 60), "macros": _only(Macro, d.get("macros"), 200), "notes": [str(n)[:500] for n in d.get("notes") or []][:10]})


class Task(_M):
    """A long command of a machine (homing, calibration, macro), which goes on after its answer."""
    status: Literal["running", "done", "failed", "unknown"]
    message: str | None = Field(default=None, max_length=500)
    responses: list[Annotated[str, Field(max_length=300)]] = Field(default=[], max_length=20)


MAX_FILES = 1000


class StoredFile(_M):
    path: FilePath
    name: str = Field(max_length=300)
    kind: Literal["file", "folder"] = "file"
    size: int | None = Field(default=None, ge=0)
    modified: float | None = None
    location: str = Field(default="local", max_length=20)


# ------------------------------------------------------------------ messages

class Hello(_M):
    type: Literal["hello"] = "hello"
    v: int
    device_id: str = Field(min_length=36, max_length=36)
    app_version: str = Field(max_length=40)
    platform: str = Field(max_length=80)


class Proof(_M):
    type: Literal["proof"] = "proof"
    signature: str = Field(max_length=128)
    epoch: str = Field(min_length=8, max_length=64)              # changes when the Bridge starts a new event journal
    policy: dict[Permission, bool]


class Printers(_M):
    type: Literal["printers"] = "printers"
    items: list[PrinterState] = Field(max_length=500)


class Status(_M):
    type: Literal["status"] = "status"
    printer: Ref
    live: Live


class Events(_M):
    type: Literal["events"] = "events"
    items: list[Event] = Field(min_length=1, max_length=100)


class PrintProgress(_M):
    """Where a print asked from the cloud stands, while it is being prepared. Lost messages do not matter."""
    type: Literal["print_progress"] = "print_progress"
    job: JobId
    step: Literal["fetch", "send", "start"]
    progress: float = Field(ge=0, le=1)


# ---- what a computer can compute, and what came out

Line = Annotated[str, Field(max_length=500)]


class Slicer(_M):
    """OrcaSlicer on this computer. Where it is installed is not said."""
    available: bool = False
    compatible: bool = False
    version: str | None = Field(default=None, max_length=40)
    min_version: str | None = Field(default=None, max_length=40)
    tested_versions: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=20)
    problems: list[Line] = Field(default_factory=list, max_length=10)
    warnings: list[Line] = Field(default_factory=list, max_length=10)


class Simulator(_M):
    """gmsh and CalculiX on this computer."""
    gmsh: str | None = Field(default=None, max_length=40)            # its version, when it is there
    ccx: bool = False
    threads: int = Field(default=1, ge=1, le=1024)

    @property
    def ready(self) -> bool:
        return self.gmsh is not None and self.ccx


class Computer(_M):
    slicer: Slicer
    simulator: Simulator = Field(default_factory=Simulator)


class CatalogPreset(_M):
    type: Literal["machine", "process", "filament"]
    name: PresetName
    vendor: str = Field(max_length=200)
    group: str | None = Field(default=None, max_length=300)


class Catalog(_M):
    """The system presets of the slicer (packed)."""
    version: str | None = Field(default=None, max_length=40)
    presets: list[CatalogPreset] = Field(max_length=80_000)
    vendors: list[Annotated[str, Field(max_length=200)]] = Field(max_length=2000)
    keytypes: dict[Annotated[str, Field(max_length=80)], bool] = Field(max_length=3000)


def pack(value: Any) -> str:
    """A large answer, compressed to go in one message."""
    text = base64.b64encode(zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), 9)).decode()
    if len(text) > MAX_PACKED:
        raise ValueError(f"answer too large: {len(text)}")
    return text


def unpack(text: str, room: int) -> Any:
    """`room`: in bytes, once it is read. ValueError when it is anything else than what `pack` makes."""
    d = zlib.decompressobj()
    try:
        raw = d.decompress(base64.b64decode(text, validate=True), room)
        if not d.eof or d.unused_data:
            raise ValueError("too large or cut")
        return json.loads(raw)
    except (zlib.error, RecursionError) as e:
        raise ValueError(str(e)) from None


class PlateFeature(_M):
    time_s: float | None = None
    weight_g: float | None = None


class PlateSummary(_M):
    time_s: float | None = Field(default=None, ge=0)
    prepare_time_s: float | None = Field(default=None, ge=0)
    layers: int | None = Field(default=None, ge=0)
    weight_g: float | None = Field(default=None, ge=0)
    volume_mm3: float | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0)
    length_mm: float | None = Field(default=None, ge=0)
    features: dict[Annotated[str, Field(max_length=80)], PlateFeature] = Field(default_factory=dict, max_length=80)
    source: Literal["statistics", "gcode"] = "gcode"


class Plate(_M):
    index: int = Field(ge=1, le=100)
    summary: PlateSummary


class SliceOutcome(_M):
    kind: Literal["slice"] = "slice"
    engine_version: str | None = Field(default=None, max_length=40)
    plates: list[Plate] = Field(min_length=1, max_length=100)
    warnings: list[Line] = Field(default_factory=list, max_length=100)


class MeshOfRun(_M):
    nodes: int = Field(ge=1)
    elements: int = Field(ge=1)
    element_type: Literal["C3D10", "C3D4"]
    mesh_size_mm: float = Field(gt=0)
    sizing: dict[Annotated[str, Field(max_length=40)], Annotated[str, Field(max_length=40)] | float | int] = Field(max_length=10)
    algorithm: str = Field(max_length=40)
    fixed_nodes: int = Field(ge=1)
    loaded_nodes: int = Field(ge=1)
    loaded_area_mm2: float = Field(ge=0)


class ValuesOfRun(_M):
    von_mises_max_mpa: float = Field(ge=0)
    von_mises_p99_mpa: float = Field(ge=0)
    displacement_max_mm: float = Field(ge=0)
    safety_factor: float | None = Field(default=None, ge=0)
    safety_factor_p99: float | None = Field(default=None, ge=0)
    max_stress_location: list[float] = Field(min_length=3, max_length=3)


class SolverOfRun(_M):
    name: str | None = Field(default=None, max_length=40)
    threads: int = Field(ge=1, le=1024)


class ReuseOfRun(_M):
    mesh: bool
    solution: Literal["scaled"] | None = None


class SimulateOutcome(_M):
    """A run as the engine gives it, without what the viewer draws (field.bin, simulation/field.py)."""
    kind: Literal["simulate"] = "simulate"
    mesh: MeshOfRun
    results: ValuesOfRun
    solver: SolverOfRun
    reuse: ReuseOfRun
    timings: dict[Annotated[str, Field(max_length=20)], Annotated[float, Field(ge=0)]] = Field(max_length=20)
    elapsed_s: float = Field(ge=0)


# what a work may bring up: the names PRINT OS gives itself, and the largest size of each
OUTPUTS: dict[str, tuple[tuple[str, int], ...]] = {"slice": (
    (r"plate_([1-9]\d?|100)\.gcode", MAX_PRINT_FILE), (r"plate_([1-9]\d?|100)\.statistics\.json", 16 << 20),
    (r"preview_plate_([1-9]\d?|100)\.bin", 2 << 30), (r"project\.3mf", MAX_PRINT_FILE), (r"settings\.json", 16 << 20)),
    "simulate": ((r"field\.bin", 16 << 20),)}


def output_room(kind: str, name: str) -> int:
    """The largest size of this output, 0 when a work of this kind has none of that name."""
    return next((room for pattern, room in OUTPUTS[kind] if re.fullmatch(pattern, name)), 0)


class OutputFile(_M):
    name: str = Field(max_length=60)
    size: int = Field(ge=1, le=MAX_PRINT_FILE)
    sha256: Sha256


class Outputs(_M):
    files: list[OutputFile] = Field(min_length=1, max_length=400)


class WorkEnd(_M):
    """How a work ended: with its outcome, or with the reason why there is none."""
    outcome: SliceOutcome | SimulateOutcome | None = Field(default=None, discriminator="kind")
    error: str | None = Field(default=None, max_length=1000)
    code: int | None = Field(default=None, ge=-2 ** 31, le=2 ** 32)   # given by the engine
    details: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _one(self) -> "WorkEnd":
        if (self.outcome is None) == (self.error is None):
            raise ValueError("either an outcome or an error")
        return self


class WorkProgress(_M):
    """Where a work stands. Lost messages do not matter."""
    type: Literal["work_progress"] = "work_progress"
    job: JobId
    step: Literal["wait", "fetch", "run", "send"]
    progress: float = Field(ge=0, le=1)
    message: str | None = Field(default=None, max_length=200)


class Result(_M):
    type: Literal["result"] = "result"
    id: str = Field(max_length=36)
    status: Literal["ok", "error", "refused"]
    message: str | None = Field(default=None, max_length=1000)
    found: list[Found] | None = Field(default=None, max_length=200)
    printer: Ref | None = None
    film: FilmRecord | None = None                # just started
    machine: Machine | None = None
    started: str | None = Field(default=None, max_length=40)         # a long command: its reference for machine.task
    task: Task | None = None
    files: list[StoredFile] | None = Field(default=None, max_length=MAX_FILES)
    failed: list[FilePath] | None = Field(default=None, max_length=200)
    computer: Computer | None = None
    packed: str | None = Field(default=None, max_length=MAX_PACKED)
    code: int | None = None                                          # of the engine, with an error of slicer.resolve
    total: int | None = Field(default=None, ge=0)                    # what a copy of the library will go through
    ai: AiModels | None = None


class Challenge(_M):
    type: Literal["challenge"] = "challenge"
    nonce: str


class Welcome(_M):
    type: Literal["welcome"] = "welcome"
    workspace: str
    organization: str
    acked: int                                    # last event received for this journal


class Notice(_M):
    type: Literal["pending", "revoked", "refused"]
    message: str = ""


class Ack(_M):
    type: Literal["ack"] = "ack"
    seq: int


class Command(_M):
    type: Literal["command"] = "command"
    id: str
    name: Literal["printers.scan", "printers.add", "printer.reconnect", "printer.command", "print.send", "print.cancel", "camera.watch",
                  "timelapse.start", "timelapse.stop", "timelapse.setup", "watch.setup", "watch.test", "watch.dismiss", "machine.describe", "machine.control", "machine.task",
                  "files.list", "files.delete", "files.start", "compute.describe", "slicer.catalog", "slicer.resolve", "work.start", "work.cancel", "library.copy", "library.stop",
                  "ai.models", "ai.ask"]
    args: dict[str, Any]
    by: str = Field(max_length=200)               # who asked, for the Bridge's own log
    expires_in: float = Field(gt=0, le=120)       # seconds: clocks of both sides are not compared


# on the link of a camera, whose pictures are binary messages
class PictureAsk(_M):
    type: Literal["picture"] = "picture"


class NoPicture(_M):
    """No new picture for now, and why if the Bridge knows. `over`: it stops trying."""
    type: Literal["no_picture"] = "no_picture"
    message: str | None = Field(default=None, max_length=500)
    over: bool = False


FROM_BRIDGE: TypeAdapter[Any] = TypeAdapter(Annotated[Union[Printers, Status, Events, PrintProgress, WorkProgress, Result], Field(discriminator="type")])
FROM_CLOUD: TypeAdapter[Any] = TypeAdapter(Annotated[Union[Challenge, Welcome, Notice, Ack, Command], Field(discriminator="type")])


_NUL = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


def plain(data: str | bytes) -> str | bytes:
    """The JSON that was received, without the null characters some machines leave in a name: no database keeps a text with one."""
    if isinstance(data, bytes):
        return plain(data.decode("latin-1")).encode("latin-1") if b"\\u0000" in data else data  # type: ignore[union-attr]
    return _NUL.sub(r"\1\\ufffd", data) if "\\u0000" in data else data


def dump(m: BaseModel) -> str:
    return json.dumps(m.model_dump(mode="json", exclude_none=True), ensure_ascii=False, separators=(",", ":"))
