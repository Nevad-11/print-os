"""A workshop to try PRINT OS Cloud without a printer, or to photograph it:

    docker compose -f deploy/cloud/demo.yaml up --build                     (from the root of the repository, nothing else to install)
    PRINTOS_CLOUD_TEST_URL=postgresql://… python -m tests.cloud.demo        (from backend/, on a PostgreSQL where it may create a database)

The service, the Bridge and what they exchange are the real ones. The four printers, their cameras and the two months of
history are made up. All of it is in a database and a folder of its own, removed when it stops: it never touches another
one, and the service itself creates nothing of the sort.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import random
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import numpy as np
import psycopg
import trimesh
from PIL import Image, ImageDraw, ImageFilter

from printos_cloud.database import migrate
from tests.cloud.fake_moonraker import FakeMoonraker
from tests.fake_webcam import FakeWebcam

BACKEND = Path(__file__).resolve().parents[2]
EMAIL, PASSWORD = "demo@example.org", "une phrase pour essayer"
HOUR, DAY = 3600, 86400

WORDS = {
    "fr": {"person": "Camille Renard", "space": "Atelier des Quais", "computer": "Ordinateur de l'atelier",
           "fan": "Carter de ventilateur", "gear": "Engrenage 24 dents", "vase": "Vase ondulé", "stand": "Support de casque", "bracket": "Équerre renforcée", "case": "Boîtier Raspberry Pi",
           "mechanical": "Mécanique", "decor": "Décoration", "desk": "Bureau", "electronics": "Électronique",
           "black": "PETG noir", "white": "PLA blanc mat", "orange": "PLA orange", "grey": "ASA gris", "blue": "PLA bleu nuit", "clear": "TPU 95A transparent",
           "nozzle": "Buse acier 0,4 mm", "plate": "Plaque PEI texturée", "belt": "Courroie GT2 (1 m)",
           "peeled": "Première couche décollée", "clogged": "Buse bouchée", "shifted": "Décalage de couches",
           "change": "Changer la buse", "grease": "Graisser les axes", "tighten": "Tendre les courroies", "clean": "Nettoyer le plateau"},
    "en": {"person": "Camille Renard", "space": "Quayside Workshop", "computer": "Workshop computer",
           "fan": "Fan housing", "gear": "24-tooth gear", "vase": "Wavy vase", "stand": "Headphone stand", "bracket": "Reinforced bracket", "case": "Raspberry Pi case",
           "mechanical": "Mechanical", "decor": "Decoration", "desk": "Desk", "electronics": "Electronics",
           "black": "PETG black", "white": "PLA matte white", "orange": "PLA orange", "grey": "ASA grey", "blue": "PLA midnight blue", "clear": "TPU 95A clear",
           "nozzle": "Steel nozzle 0.4 mm", "plate": "Textured PEI plate", "belt": "GT2 belt (1 m)",
           "peeled": "First layer came off", "clogged": "Clogged nozzle", "shifted": "Layer shift",
           "change": "Change the nozzle", "grease": "Grease the axes", "tighten": "Tighten the belts", "clean": "Clean the plate"},
    "es": {"person": "Camille Renard", "space": "Taller del Muelle", "computer": "Ordenador del taller",
           "fan": "Carcasa de ventilador", "gear": "Engranaje de 24 dientes", "vase": "Jarrón ondulado", "stand": "Soporte de auriculares", "bracket": "Escuadra reforzada", "case": "Caja Raspberry Pi",
           "mechanical": "Mecánica", "decor": "Decoración", "desk": "Escritorio", "electronics": "Electrónica",
           "black": "PETG negro", "white": "PLA blanco mate", "orange": "PLA naranja", "grey": "ASA gris", "blue": "PLA azul noche", "clear": "TPU 95A transparente",
           "nozzle": "Boquilla de acero 0,4 mm", "plate": "Placa PEI texturizada", "belt": "Correa GT2 (1 m)",
           "peeled": "Primera capa despegada", "clogged": "Boquilla atascada", "shifted": "Desplazamiento de capas",
           "change": "Cambiar la boquilla", "grease": "Engrasar los ejes", "tighten": "Tensar las correas", "clean": "Limpiar la placa"},
}
# name, maker, volume, watts, price, colour of what it prints, part done, seconds of the print, model
MACHINES = [("Neptune 4 Max", "Elegoo", (420, 420, 480), 450, 469, (242, 140, 40), .62, 14200, "vase"), ("Voron 2.4", "Voron", (350, 350, 340), 400, 1450, (70, 125, 235), .31, 9800, "gear"),
            ("Ender 3 V3", "Creality", (220, 220, 250), 300, 219, (70, 170, 110), 0, 0, ""), ("Sovol SV08", "Sovol", (350, 350, 345), 420, 579, (170, 90, 210), 0, 0, "")]
# name, maker, colour, type, price, grams left, alert below
MATERIALS = [("black", "Prusament", "#22252b", "PETG", 27.9, 640, 250), ("white", "Polymaker", "#f2f2ee", "PLA", 21.5, 1820, 300), ("orange", "eSun", "#f28c28", "PLA", 18.9, 180, 250),
             ("grey", "Polymaker", "#8d939c", "ASA", 31.0, 930, 250), ("blue", "Sunlu", "#27408b", "PLA", 16.5, 2400, 300), ("clear", "Overture", "#d7e6ea", "TPU", 29.5, 410, 200)]
# model, material, seconds, grams
PARTS = [("vase", 4, 14600, 92), ("gear", 0, 5400, 31), ("stand", 1, 21800, 168), ("bracket", 3, 7600, 48), ("case", 0, 9100, 57), ("fan", 0, 6300, 39)]


# ------------------------------------------------------------------ what the cameras show, and the parts

def picture(n: int, colour: tuple[int, int, int], done: float, label: str, size: tuple[int, int] = (1280, 720)) -> bytes:
    """A printer seen from the front: the part as far as it is printed, the head moving from side to side."""
    w, h = size
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im, "RGBA")
    for y in range(h):
        d.line((0, y, w, y), fill=(28 + y * 22 // h, 30 + y * 22 // h, 38 + y * 26 // h))
    for x in (.08, .885):
        d.rectangle((w * x, h * .05, w * (x + .035), h * .9), fill=(60, 64, 74))
    d.polygon([(w * .2, h * .72), (w * .8, h * .72), (w * .93, h * .93), (w * .07, h * .93)], fill=(46, 48, 56))
    for i in range(1, 9):
        d.line((w * (.2 + .6 * i / 9), h * .72, w * (.07 + .86 * i / 9), h * .93), fill=(70, 74, 86), width=2)
    top, layers = h * .8 - h * .42 * done, int(42 * done)
    for i in range(layers):
        y, half = h * .8 - (h * .8 - top) * i / layers, (.13 + .035 * math.sin(i / 6)) * (1 - .25 * i / layers) + .02
        d.rounded_rectangle((w * (.5 - half), y - h * .013, w * (.5 + half), y + h * .004), 6, fill=tuple(int(v * (.72 + .28 * i / layers)) for v in colour))
        d.line((w * (.5 - half), y + h * .003, w * (.5 + half), y + h * .003), fill=(0, 0, 0, 60), width=2)
    x, y = w * (.4 + .2 * abs(((n * 3) % 20) / 10 - 1)), top - h * .02
    d.rectangle((w * .1, y - h * .16, w * .9, y - h * .13), fill=(92, 98, 112))
    d.rounded_rectangle((x - w * .045, y - h * .2, x + w * .045, y - h * .05), 12, fill=(116, 122, 138))
    d.polygon([(x - w * .014, y - h * .05), (x + w * .014, y - h * .05), (x + w * .004, y), (x - w * .004, y)], fill=(212, 170, 90))
    d.text((w * .02, h * .02), label, fill=(150, 156, 170), font_size=int(h * .03))
    out = io.BytesIO()
    im.filter(ImageFilter.GaussianBlur(.6)).save(out, "JPEG", quality=88)
    return out.getvalue()


def parts() -> dict[str, tuple[trimesh.Trimesh, str]]:
    def box(size, at=(0, 0, 0)):
        m = trimesh.creation.box(size)
        m.apply_translation(at)
        return m

    def rod(r, h, at=(0, 0, 0), n=64):
        m = trimesh.creation.cylinder(r, h, sections=n)
        m.apply_translation(at)
        return m

    def turned(m, angle, axis):
        return m.apply_transform(trimesh.transformations.rotation_matrix(angle, axis))

    def cut(a, *b):
        return trimesh.boolean.difference([a, *b], engine="manifold")

    def join(*b):
        return trimesh.boolean.union(list(b), engine="manifold")
    teeth = [turned(box((5.2, 4.2, 10), (31.6, 0, 0)), 2 * math.pi * i / 24, (0, 0, 1)) for i in range(24)]
    wave = [(30 + 9 * math.sin(z / 22) + z * .05, z) for z in range(2, 141, 2)]
    rib = trimesh.creation.extrude_triangulation(np.array([(0, 0), (52, 0), (0, 52)]), np.array([(0, 1, 2)]), 5)
    ribs = [turned(rib.copy(), math.pi / 2, (1, 0, 0)).apply_translation((5, y, 5)) for y in (18, -13)]
    cradle = turned(cut(rod(23, 80), box((60, 60, 90), (0, -32, 0))), math.pi / 2, (1, 0, 0)).apply_translation((0, 12, 232))
    return {
        "fan": (cut(box((60, 60, 22)), rod(26, 30, (0, 0, 3)), box((20, 20, 12), (30, 0, 4)), *[rod(2.2, 60, (x, y, 0)) for x in (-24, 24) for y in (-24, 24)]), "mechanical"),
        "gear": (cut(join(rod(30, 10, n=128), *teeth), rod(5, 20), *[rod(5.5, 20, (17 * math.cos(a), 17 * math.sin(a), 0)) for a in np.linspace(0, 2 * math.pi, 6)[:-1]]), "mechanical"),
        "vase": (trimesh.creation.revolve(np.array([(0, 0), (30, 0), *wave, *[(r - 3, z) for r, z in reversed(wave[1:])], (0, 4)]), sections=96), "decor"),
        "stand": (join(box((90, 110, 6), (0, 0, 3)), box((22, 14, 230), (0, 40, 118)), box((46, 80, 12), (0, 12, 232)), cradle), "desk"),
        "bracket": (cut(join(box((80, 40, 6), (40, 0, 3)), box((6, 40, 80), (3, 0, 40)), *ribs), *[rod(2.6, 40, (x, 0, 0)) for x in (30, 62)]), "mechanical"),
        "case": (cut(box((92, 64, 28)), box((86, 58, 26), (0, 0, 3)), box((60, 80, 12), (6, 0, 4)), *[box((3, 34, 40), (x, 0, 0)) for x in range(-26, 30, 9)]), "electronics"),
    }


# ------------------------------------------------------------------ the programs

class Demo:
    def __init__(self, server: str, port: int, host: str, lang: str, ai: str | None) -> None:
        self.server, self.port, self.lang, self.w, self.ai = server, port, lang, WORDS[lang], ai
        self.url, self.ws = f"http://127.0.0.1:{port}", ""
        self.dir, self.name = Path(tempfile.mkdtemp(prefix="printos-demo-")), f"printos_demo_{secrets.token_hex(4)}"
        self.programs: list[subprocess.Popen] = []
        self.http = httpx.Client(base_url=self.url, headers={"Origin": self.url, "X-PrintOS-Request": "web", "X-PrintOS-Lang": lang}, timeout=60, limits=httpx.Limits(keepalive_expiry=2))
        self.env = os.environ | {"PRINTOS_LANG": lang, "PRINTOS_DISABLE_KEYRING": "1"}
        self.host, self.random = host, random.Random(7)

    def database(self, user: str | None = None, secret: str = "") -> str:
        u = urlsplit(self.server)
        return urlunsplit((u.scheme, f"{user}:{secret}@{u.netloc.rsplit('@', 1)[-1]}" if user else u.netloc, "/" + self.name, "", ""))

    def start(self) -> None:
        owner, service, secret = self.name + "_owner", self.name + "_service", secrets.token_hex(16)
        with psycopg.connect(self.server, autocommit=True) as c:
            for role in (owner, service):
                c.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{secret}'")
            c.execute(f"CREATE DATABASE {self.name} OWNER {owner}")
        migrate(self.database(owner, secret), service)
        self.run("printos_cloud", "serve", log="service", PRINTOS_CLOUD_ENV="development", PRINTOS_CLOUD_DATABASE_URL=self.database(service, secret), PRINTOS_CLOUD_PUBLIC_URL=self.url,
                 PRINTOS_CLOUD_HOST=self.host, PRINTOS_CLOUD_PORT=str(self.port), PRINTOS_CLOUD_DATA_DIR=str(self.dir / "cloud"), PRINTOS_CLOUD_SIGNUP="open", PRINTOS_CLOUD_DEFAULT_PLAN="pro",
                 PRINTOS_CLOUD_PRIVATE_WEBHOOKS="true", PRINTOS_CLOUD_SECRET_KEY=base64.b64encode(secrets.token_bytes(32)).decode())
        self.wait(lambda: self.http.get("/api/health").status_code == 200, "the service")

    def stop(self) -> None:
        for p in reversed(self.programs):
            p.terminate()
        for p in self.programs:
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
        with psycopg.connect(self.server, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {self.name} WITH (FORCE)")
            for role in ("_owner", "_service"):
                c.execute(f"DROP ROLE IF EXISTS {self.name}{role}")
        shutil.rmtree(self.dir, ignore_errors=True)

    def run(self, *command: str, log: str, **env: str) -> None:
        with (self.dir / f"{log}.log").open("w") as f:
            self.programs.append(subprocess.Popen([sys.executable, "-m", *command], cwd=BACKEND, env=self.env | env, stdout=f, stderr=subprocess.STDOUT))

    def bridge(self, *command: str) -> None:
        r = subprocess.run([sys.executable, "-m", "printos.bridge", "--data-dir", str(self.dir / "bridge"), *command], cwd=BACKEND, env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode:
            raise SystemExit(f"printos.bridge {command[0]}: {r.stdout}{r.stderr}")

    def wait(self, check, what: str, seconds: float = 60) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if check():
                    return
            except httpx.TransportError:
                pass
            if any(p.poll() is not None for p in self.programs):
                break
            time.sleep(.2)
        raise SystemExit(f"{what}: not ready.\n" + "\n".join(f.read_text()[-2000:] for f in self.dir.glob("*.log")))

    def ask(self, method: str, path: str, **kw):
        r = self.http.request(method, path if path.startswith("/api") else self.ws + path, **kw)
        if r.status_code >= 300:
            raise SystemExit(f"{method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    # -------------------------------------------------------------- what is in the workshop

    def fill(self) -> None:
        w = self.w
        self.ask("POST", "/api/auth/signup", json={"email": EMAIL, "password": PASSWORD, "name": w["person"]})
        org = self.ask("GET", "/api/me")["organizations"][0]["id"]
        self.ws = "/api/w/" + self.ask("POST", "/api/workspaces", json={"organization_id": org, "name": w["space"], "timezone": "Europe/Paris"})["id"]
        machines = self.machines()
        self.ask("PUT", "/settings/costs", json={"currency": "EUR", "electricity_price_kwh": 0.21, "labor_rate_hour": 18, "failure_rate_pct": 4, "margin_pct": 30})
        self.ask("PUT", "/planner/settings", json={"presence": {str(d): [{"start": "08:30", "end": "18:30"}] for d in range(5)} | {"5": [{"start": "10:00", "end": "13:00"}]}})
        materials = [self.ask("POST", "/materials", json={"kind": "filament", "name": w[n], "brand": b, "color_hex": h, "material_type": t, "price": p, "package_size": 1000, "quantity": 9000, "low_stock_threshold": low,
                                                          "diameter_mm": 1.75, "density_g_cm3": 1.24})["id"] for n, b, h, t, p, _, low in MATERIALS]
        spare = {n: self.ask("POST", "/consumables", json={"name": w[n], "unit": "u", "unit_cost": c, "quantity": q, "low_stock_threshold": low})["id"] for n, c, q, low in (("nozzle", 8.9, 6, 2), ("plate", 24, 1, 1), ("belt", 3.2, 4, 1))}
        models = self.models()
        self.history(machines, models, materials)
        for i, m in enumerate(MATERIALS):
            self.ask("PATCH", f"/materials/{materials[i]}", json={"quantity": m[5]})                # what is left after all that
        for n, copies, due, urgent in (("stand", 2, 2, True), ("vase", 3, 5, False), ("case", 4, 3, False), ("bracket", 6, None, False)):
            _, m, seconds, grams = next(p for p in PARTS if p[0] == n)
            self.ask("POST", "/queue", json={"name": w[n], "kind": "fdm", "model_id": models[n], "material_id": materials[m], "quantity": copies, "material_estimate": grams, "duration_estimate_s": seconds,
                                             "urgent": urgent, "due_at": time.time() + due * DAY if due else None})
        neptune, voron, ender, sovol = machines
        for printer, name, metric, every, used, part in ((neptune, "change", "hours", 400, 372, "nozzle"), (neptune, "grease", "hours", 200, 60, None), (voron, "tighten", "days", 90, 41, "belt"),
                                                         (ender, "clean", "prints", 25, 26, None), (sovol, "change", "hours", 400, 120, "nozzle")):
            self.ask("POST", "/maintenance/tasks", json={"printer_id": printer, "name": w[name], "metric": metric, "interval": every, "used_since": used, "consumable_id": spare.get(part)})
        self.ask("POST", "/notifications/read-all")
        for (*_, done, seconds, model), printer in zip(MACHINES, self.printers):
            if done:
                printer.print(self.w[model] + ".gcode")
                printer._since -= seconds * done
        self.wait(lambda: sum((p.get("live") or {}).get("state") == "printing" for p in self.ask("GET", "/printers")) == 2, "the two prints")

    def machines(self) -> list[int]:
        self.printers = []
        self.bridge("pair", self.ask("POST", "/cloud/bridges/codes")["code"], "--cloud", self.url, "--name", self.w["computer"], "--yes")
        for name, _, _, _, _, colour, done, seconds, _ in MACHINES:
            camera, printer = FakeWebcam(size=(64, 36)), FakeMoonraker(seconds=seconds or 9000)
            camera.images = [picture(n, colour, done, "SIMULATION") for n in range(20)]
            printer.webcam = camera.url
            self.printers.append(printer)
            self.bridge("printers", "add", "--name", name, "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
        for right in ("discovery", "machine_control", "manual_control", "remote_prints", "printer_files", "cameras", "timelapses", "failure_watch", "computing", "library", *(["assistant"] if self.ai else [])):
            self.bridge("allow", right)
        if self.ai:
            self.bridge("ai", self.ai)
        self.ask("POST", f"/cloud/bridges/{self.ask('GET', '/cloud/bridges')[0]['id']}/approve")
        self.run("printos.bridge", "--data-dir", str(self.dir / "bridge"), "run", log="bridge")
        self.wait(lambda: sum((p.get("live") or {}).get("state") == "idle" for p in self.ask("GET", "/printers")) == len(MACHINES), "the printers")
        ids = {p["name"]: p["id"] for p in self.ask("GET", "/printers")}
        for name, maker, (x, y, z), watts, price, *_ in MACHINES:
            self.ask("PATCH", f"/printers/{ids[name]}", json={"manufacturer": maker, "build_x": x, "build_y": y, "build_z": z, "power_w": watts, "purchase_price": price, "lifetime_hours": 5000})
        return [ids[m[0]] for m in MACHINES]

    def models(self) -> dict[str, int]:
        ids = {}
        for n, (mesh, category) in parts().items():
            mesh.apply_translation(-mesh.bounds[0])
            ids[n] = self.ask("POST", "/models", files={"file": (self.w[n] + ".stl", mesh.export(file_type="stl"))}, data={"name": self.w[n], "category": self.w[category]})["id"]
        return ids

    def history(self, machines: list[int], models: dict[str, int], materials: list[int]) -> None:
        r, now = self.random, time.time()
        for printer in machines:
            at = now - 58 * DAY + r.uniform(0, DAY)
            while True:
                n, m, seconds, grams = r.choice(PARTS)
                seconds *= r.uniform(.9, 1.15)
                failed = r.random() < .08
                ran = seconds * r.uniform(.1, .5) if failed else seconds
                if at + ran > now - 5 * HOUR:
                    break
                job = self.ask("POST", "/prints", json={"name": self.w[n], "status": "failed" if failed else "success", "printer_id": printer, "model_id": models[n], "material_id": materials[m], "started_at": at, "ended_at": at + ran,
                                                        "duration_s": ran, "material_used": round(grams * ran / seconds, 1), "failure_reason": self.w[r.choice(("peeled", "clogged", "shifted"))] if failed else None})
                self.ask("POST", f"/prints/{job['id']}/cost", json={})
                at += ran + r.uniform(8, 60) * HOUR


def main() -> None:
    ap = argparse.ArgumentParser(description="A sample workshop on PRINT OS Cloud: real service and Bridge, simulated printers.")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--host", default="127.0.0.1", help="where the service listens (0.0.0.0 in a container)")
    ap.add_argument("--lang", choices=sorted(WORDS), default="fr", help="language of what is in the workshop")
    ap.add_argument("--ai", metavar="URL", help="an AI server of this computer for the assistant (Ollama, LM Studio…: http://127.0.0.1:11434/v1)")
    a = ap.parse_args()
    server = os.environ.get("PRINTOS_CLOUD_TEST_URL") or ap.error("PRINTOS_CLOUD_TEST_URL: a PostgreSQL where a database may be created")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    demo = Demo(server, a.port, a.host, a.lang, a.ai)
    try:
        print("Preparing the workshop…", flush=True)
        demo.start()
        demo.fill()
        print(f"\n  {demo.url}\n  {EMAIL}\n  {PASSWORD}\n\nSimulated printers. Ctrl+C removes everything.", flush=True)
        (demo.dir / "ready.json").write_text(json.dumps({"url": demo.url, "ws": demo.ws, "email": EMAIL, "password": PASSWORD}))
        signal.pause() if hasattr(signal, "pause") else input()
    except KeyboardInterrupt:
        pass
    finally:
        demo.stop()


if __name__ == "__main__":
    main()
