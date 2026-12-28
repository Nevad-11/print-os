"""Every route of the engine, and what becomes of it in the cloud.

`SERVED` lists the engine routes open to a workspace, each with the permission it asks for. A route that is not
listed answers 404: adding one to the engine never opens it in the cloud by accident. `PENDING` says, module by
module, where the others stand (a test checks that no engine route is forgotten).

Execution classes: A cloud only · B needs the Bridge · C both · D desktop only.
"""
from __future__ import annotations

import re

from .access import ASSISTANT, AUTOMATIONS, CAMERAS, COMMAND, PRINTERS, READ, WORKSPACE, WRITE

R, W = READ, WRITE

SERVED: dict[str, dict[str, str]] = {
    "dashboard": {"GET /dashboard": R, "GET /stats": R},
    "search": {"GET /search": R},
    "notifications": {"GET /notifications": R, "POST /notifications/{nid}/read": W,
                      "POST /notifications/read-all": W, "DELETE /notifications": W},
    "printers": {"GET /printers": R, "GET /printers/{pid}": R, "GET /printers/catalog": R,
                 "GET /printers/{pid}/events": R, "POST /printers/{pid}/events": W,
                 "POST /printers/commands": COMMAND, "POST /printers/{pid}/command/{name}": COMMAND,
                 "POST /printers/{pid}/reconnect": COMMAND},
    "inventory": {"GET /materials": R, "POST /materials": W, "GET /materials/{mid}": R, "PATCH /materials/{mid}": W,
                  "POST /materials/{mid}/stock": W, "DELETE /materials/{mid}": W,
                  "GET /consumables": R, "POST /consumables": W, "PATCH /consumables/{cid}": W, "DELETE /consumables/{cid}": W,
                  "GET /profiles": R, "POST /profiles": W, "PATCH /profiles/{pid}": W, "DELETE /profiles/{pid}": W},
    "prints": {"GET /prints": R, "POST /prints": W, "GET /prints/{pid}": R, "PATCH /prints/{pid}": W,
               "DELETE /prints/{pid}": W, "POST /prints/{pid}/cost": W},
    "library": {"GET /models": R, "GET /models/categories": R, "POST /models": W, "GET /models/{mid}": R, "PATCH /models/{mid}": W,
                "DELETE /models/{mid}": W, "GET /models/{mid}/file": R, "PUT /models/{mid}/thumbnail": W, "GET /models/{mid}/thumbnail": R,
                "POST /prints/{pid}/photos": W, "GET /photos/{phid}": R, "DELETE /photos/{phid}": W},
    "analysis": {"POST /models/{mid}/analyze": W, "POST /models/{mid}/repair": W, "GET /analysis/{key}/overlays": R, "POST /models/{mid}/report": W},
    "reports": {"GET /reports": R, "POST /reports/{kind}": W, "GET /reports/file/{name}": R, "DELETE /reports/file/{name}": W},
    "queue": {"GET /queue": R, "POST /queue": W, "GET /queue/next/{printer_id}": R, "POST /queue/reorder": W, "PATCH /queue/{item_id}": W,
              "DELETE /queue/{item_id}": W, "POST /queue/{item_id}/file": W, "DELETE /queue/{item_id}/file": W, "POST /queue/{item_id}/split": W,
              "POST /queue/{item_id}/finish": W, "POST /queue/{item_id}/launch": COMMAND, "POST /queue/{item_id}/reset": COMMAND},
    # computed by a Bridge whose owner allowed it (works.py, computing.py)
    "slicing": {"GET /slicing/engines": R, "POST /slicing/refresh": W, "GET /slicing/{engine}/catalog": R, "GET /slicing/{engine}/keys": R,
                "GET /slicing/{engine}/settings-catalog": R, "GET /slicing/{engine}/suggest": R, "POST /slicing/{engine}/compatible-process": W,
                "POST /slicing/{engine}/resolve": W, "POST /slicing/{engine}/materials/from-preset": W, "POST /slicing/{engine}/materials/{mid}/fill": W,
                "GET /slicing/{engine}/presets": R, "POST /slicing/{engine}/presets": W, "GET /slicing/{engine}/presets/{pid}": R,
                "PATCH /slicing/{engine}/presets/{pid}": W, "DELETE /slicing/{engine}/presets/{pid}": W, "GET /slicing/{engine}/presets/{pid}/export": R,
                "POST /slicing/{engine}/presets/import": W, "GET /slicing/{engine}/links/{entity}/{entity_id}": R, "PUT /slicing/{engine}/links/{entity}/{entity_id}": W,
                "GET /slicing/jobs": R, "POST /slicing/jobs": W, "GET /slicing/jobs/{jid}": R, "PATCH /slicing/jobs/{jid}": W, "DELETE /slicing/jobs/{jid}": W,
                "POST /slicing/jobs/{jid}/start": W, "POST /slicing/jobs/{jid}/cancel": W, "GET /slicing/jobs/{jid}/files/{name}": R,
                "GET /slicing/jobs/{jid}/plates/{index}/statistics": R, "GET /slicing/jobs/{jid}/plates/{index}/preview": R, "POST /slicing/jobs/{jid}/queue": W},
    "simulation": {"GET /simulation/status": R, "GET /simulation/presets": R, "POST /models/{mid}/simulate": W, "GET /simulation/runs": R, "GET /simulation/runs/{run_id}": R,
                   "DELETE /simulation/runs/{run_id}": W, "POST /simulation/runs/{run_id}/report": W},
    "machine": {"GET /printers/{pid}/controls": COMMAND},                    # and its commands, answered by machines.py
    "storage": {},                                                          # files kept on the printers: the same
    "planner": {"GET /planner/settings": R, "PUT /planner/settings": W, "POST /planner/apply": W,
                "POST /planner/pins": W, "DELETE /planner/pins/{pin_id}": W, "DELETE /planner/pins": W},
    "costs": {"POST /costs/calculate": R, "PUT /settings/costs": W},
    "maintenance": {"GET /maintenance/templates": R, "GET /maintenance/tasks": R, "GET /maintenance/counters/{printer_id}": R,
                    "POST /maintenance/tasks": W, "PATCH /maintenance/tasks/{task_id}": W,
                    "DELETE /maintenance/tasks/{task_id}": W, "POST /maintenance/tasks/{task_id}/done": W,
                    "GET /maintenance/log": R},
    "postprocess": {"GET /postprocess/timers": R, "POST /postprocess/timers": W, "POST /postprocess/timers/{timer_id}": W,
                    "DELETE /postprocess/groups/{group_id}": W, "GET /postprocess/todo": R,
                    "POST /postprocess/todo/{print_id}/dismiss": W, "GET /postprocess/presets": R,
                    "POST /postprocess/presets": W, "PATCH /postprocess/presets/{preset_id}": W,
                    "DELETE /postprocess/presets/{preset_id}": W},
    "cameras": {"GET /printers/{pid}/camera": CAMERAS, "GET /printers/{pid}/camera/snapshot": CAMERAS,
                "POST /printers/{pid}/camera/snapshot/save": W},           # and CAMERAS, for the whole module (workshop.py)
    "timelapses": {"POST /printers/{pid}/timelapses": W, "GET /timelapses": CAMERAS, "POST /timelapses/{tid}/stop": W, "DELETE /timelapses/{tid}": W,
                   "GET /timelapses/{tid}/video": CAMERAS, "GET /timelapses/{tid}/poster": CAMERAS},      # the same
    "failure watch": {"GET /printers/{pid}/watch": CAMERAS, "POST /printers/{pid}/watch/test": W, "POST /watch/checks/{cid}/dismiss": W,
                      "GET /watch/checks/{cid}/image": CAMERAS},                                                              # the same
    "camera setup": {},                                                     # PUT /printers/{pid}/camera, answered by workshop.py
    "automations": {"POST /automations/{aid}/run": AUTOMATIONS, "GET /automations/{aid}/runs": R},
    "assistant": {"GET /assistant/conversations": ASSISTANT, "POST /assistant/conversations": ASSISTANT, "GET /assistant/conversations/{cid}": ASSISTANT,
                  "PATCH /assistant/conversations/{cid}": ASSISTANT, "DELETE /assistant/conversations/{cid}": ASSISTANT,
                  "POST /assistant/conversations/{cid}/messages": ASSISTANT, "POST /assistant/conversations/{cid}/decide": ASSISTANT,
                  "POST /assistant/attachments": ASSISTANT, "GET /assistant/attachments/{aid}": ASSISTANT, "GET /assistant/skills": ASSISTANT,
                  "GET /memory": ASSISTANT, "POST /memory": ASSISTANT, "PATCH /memory/{mid}": ASSISTANT, "DELETE /memory/{mid}": ASSISTANT},
}

# Same path as the engine, but the cloud answers itself (it adds a limit or a check, see workshop.py).
REPLACED = {"POST /printers": PRINTERS, "PATCH /printers/{pid}": PRINTERS, "DELETE /printers/{pid}": PRINTERS, "PUT /printers/{pid}/camera": PRINTERS, "GET /settings": R, "GET /events": R,
            "GET /health": "", "GET /planner/plan": R, "GET /jobs": R, "GET /jobs/{job_id}": R, "POST /jobs/{job_id}/cancel": W,
            "GET /printers/{pid}/camera/stream": CAMERAS,
            "POST /printers/{pid}/control": COMMAND, "GET /printers/{pid}/files/capabilities": R, "GET /printers/{pid}/files": COMMAND,
            "POST /printers/{pid}/files/delete": COMMAND, "POST /printers/{pid}/print": COMMAND,
            "GET /automations": R, "POST /automations": AUTOMATIONS, "PATCH /automations/{aid}": AUTOMATIONS, "DELETE /automations/{aid}": AUTOMATIONS,
            "PUT /settings/ai": WORKSPACE, "PUT /settings/ai/{provider_id}/api-key": WORKSPACE, "DELETE /settings/ai/{provider_id}/api-key": WORKSPACE,
            "GET /settings/ai/{provider_id}/models": WORKSPACE, "POST /settings/ai/{provider_id}/test": WORKSPACE}

# Size of a request, checked before it is received. Only these routes accept more than BODY.
BODY = 1 << 20
MAX_MODEL = 256 << 20
MAX_PRESETS = 50 << 20       # exported by OrcaSlicer
MAX_ATTACHMENT = 10 << 20    # sent to the assistant, then again to the model at each step
MAX_PRINT = 1 << 30         # a sliced file; resin files are the large ones
_FORM = 64 << 10            # what surrounds a file in a form
UPLOADS = {"POST /models": MAX_MODEL + _FORM, "POST /queue/{item_id}/file": MAX_PRINT + _FORM, "PUT /models/{mid}/thumbnail": 2 << 20, "POST /prints/{pid}/photos": (25 << 20) + _FORM,
           "POST /slicing/{engine}/presets/import": MAX_PRESETS + _FORM, "POST /assistant/attachments": MAX_ATTACHMENT + _FORM}
_UPLOADS = [(m, re.compile(re.sub(r"\{\w+\}", "[^/]+", path)), n) for (m, path), n in ((k.split(" ", 1), n) for k, n in UPLOADS.items())]

# (class, prefixes of the routes, what is missing)
PENDING: dict[str, tuple[str, tuple[str, ...], str]] = {
    "simulator of a computer": ("D", ("/settings/simulation",), "where CalculiX is installed is said in the workshop"),
    "slicer of a computer": ("D", ("/slicing/settings", "/slicing/{engine}/local-presets", "/slicing/jobs/{jid}/send"),
                             "where OrcaSlicer is and its own presets are chosen in the workshop; from the cloud, a sliced file goes through the queue"),
    "automatic starts": ("D", ("/planner/autostart",), "a print never starts without someone from the cloud: programmed in the workshop"),
    "machine details": ("D", ("/printers/{pid}/raw",), "everything the machine says, addresses included: read in the workshop, like its G-code console"),
    "files": ("D", ("/printers/{pid}/files",), "a file sent without the queue: from the cloud, sending goes through it"),
    "camera source": ("D", ("/camera/", "/timelapses/{tid}/frame"), "which camera it is and how it is read are chosen in the workshop"),
    "discovery": ("B", ("/printers/discover", "/printers/drivers", "/discovery/"), "replaced by the search of each Bridge"),
    "printer secrets": ("B", ("/printers/{pid}/api-key",), "typed on the Bridge, never in the cloud"),
    "audit": ("A", ("/audit",), "to be merged with the security log"),
    "local settings": ("D", ("/settings/language", "/settings/general", "/settings/backup", "/backups", "/remote", "/bridge"),
                       "phone access, backups, preferences and Bridge of one computer"),
}


def upload_size(method: str, path: str) -> int | None:
    """The most this engine route may receive, for those that receive files."""
    return next((n for m, r, n in _UPLOADS if m == method and r.fullmatch(path)), None)


def policy() -> dict[tuple[str, str], tuple[str, str]]:
    """(method, engine path) -> (module, permission)"""
    return {tuple(k.split(" ", 1)): (m, p) for m, routes in SERVED.items() for k, p in routes.items()}  # type: ignore[misc]
