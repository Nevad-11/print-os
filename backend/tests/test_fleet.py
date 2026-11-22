"""Commands sent to several printers at once."""


def test_bulk_command(client, monkeypatch):
    from printos.printers.adapters import AdapterError
    from printos.printers.monitor import monitor
    a = client.post("/api/printers", json={"name": "Saturn", "kind": "resin"}).json()
    b = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm"}).json()
    sent = []

    def fake(pid, name, args=None):
        if pid == b["id"]:
            raise AdapterError("Commande « pause » indisponible dans l'état actuel")
        sent.append((pid, name))
        return {"ok": True}

    monkeypatch.setattr(monitor, "command", fake)
    r = client.post("/api/printers/commands", json={"command": "pause", "printer_ids": [a["id"], b["id"], a["id"], 999]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert sent == [(a["id"], "pause")]                     # duplicates sent once
    assert out["ok"] == 1 and out["failed"] == 2
    res = {x["printer_id"]: x for x in out["results"]}
    assert res[a["id"]]["ok"] and not res[b["id"]]["ok"] and "indisponible" in res[b["id"]]["error"]
    assert res[999]["error"] == "Imprimante introuvable"
    log = client.get("/api/audit?limit=20").json()
    entries = log["items"] if isinstance(log, dict) else log
    assert any(e["action"] == "printer.command" and '"bulk": true' in str(e.get("details", "")).lower() or
               (isinstance(e.get("details"), dict) and e["details"].get("bulk")) for e in entries)
    # only documented commands, at least one printer
    assert client.post("/api/printers/commands", json={"command": "home", "printer_ids": [a["id"]]}).status_code == 422
    assert client.post("/api/printers/commands", json={"command": "pause", "printer_ids": []}).status_code == 422


def test_bulk_command_without_connection(client):
    p = client.post("/api/printers", json={"name": "Manuelle", "kind": "fdm"}).json()
    out = client.post("/api/printers/commands", json={"command": "stop", "printer_ids": [p["id"]]}).json()
    assert out["failed"] == 1 and "non connectée" in out["results"][0]["error"]
