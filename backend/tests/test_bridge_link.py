"""What the Bridge says of the printers, and how fast."""
import json
import threading
import time


def test_the_cloud_comes_back_from_a_backup(client, data_dir, monkeypatch):
    from printos.bridge import store as module
    from printos.bridge.store import BridgeStore
    store = BridgeStore()
    store.associate({"cloud": "http://127.0.0.1:9", "device_id": "d"})
    for i in range(4):
        store.add_print({"id": f"{i}-1", "status": "printing"})
        store.add_print({"id": f"{i}-1", "status": "success"})             # only the latest state was still waiting
    store.add_check({"id": "c1", "kind": None, "dismissed": False})
    store.add_check({"id": "c2", "kind": "spaghetti", "dismissed": False})
    store.follow_film("7-1", 7)
    store.tell_film({"id": "7-1", "sha256": "ab"}, "ready")
    store.follow_film("8-1", 8)
    store.tell_film({"id": "8-1", "status": "failed"}, "over")
    sent = store.waiting()
    store.acknowledged(sent[-1]["seq"])
    store.end_film("7-1")                                                   # brought up
    assert store.count() == 0 and store.resume(sent[-1]["seq"]) == 0 and store.waiting() == [] and store.films("ready") == []
    # a day later, it only knows the first two
    store.add_print({"id": "9-1", "status": "success"})
    assert store.resume(sent[1]["seq"]) > 0
    again = store.waiting(sent[1]["seq"])
    assert [(e["seq"], e["data"]) for e in again[:-1]] == [(e["seq"], e["data"]) for e in sent[2:] if e["data"].get("id") != "c1"]     # same numbers, same order
    assert again[-1]["data"]["id"] == "9-1" and store.films("ready") == [("7-1", 7)] and store.films_to_bring() == []       # the film once it is told
    store.acknowledged(again[-1]["seq"])
    assert store.films_to_bring() == [("7-1", 7)]
    # not for ever, nor for another association, nor what the workshop shares no more
    store.allow("failure_watch", True)
    store.allow("failure_watch", False)
    store.resume(sent[1]["seq"])
    assert "c2" not in [e["data"]["id"] for e in store.waiting()]
    store.acknowledged(again[-1]["seq"])
    now = time.time()
    monkeypatch.setattr(module.time, "time", lambda: now + 36 * 86400)
    store.acknowledged(again[-1]["seq"])
    assert store.resume(0) == 0
    monkeypatch.undo()
    store.add_print({"id": "10-1", "status": "success"})
    store.acknowledged(10 ** 6)
    store.associate({"cloud": "http://127.0.0.1:9", "device_id": "e"})
    assert store.resume(0) == 0


def test_a_large_workshop_takes_turns(client, data_dir):
    from printos.bridge.link import STATUSES_PER_S, BridgeLink
    from printos.bridge.store import BridgeStore
    from printos.modules import registry
    ids = [registry.printers.create({"name": f"P{i}", "kind": "fdm", "connection": {"type": "simulation"}})["id"] for i in range(90)]
    store = BridgeStore()
    store.associate({"cloud": "http://127.0.0.1:9", "device_id": "d"})
    link = BridgeLink(store, alone=False)
    link.state, sent = "online", []

    class Socket:
        def send(self, text):
            sent.append((time.monotonic(), json.loads(text)))

        def recv(self, timeout=None, **_):
            time.sleep(0.02)
            raise TimeoutError
    exchange = threading.Thread(target=link._exchange, args=(Socket(), 0, "d", dict(store.policy)))
    began = time.monotonic()
    exchange.start()
    try:
        while (t := time.monotonic()) - began < 5:                 # all of them change several times a second
            for pid in ids:
                state = "error" if pid == ids[0] and t - began > 4 else "printing"
                link.put_nowait({"type": "printer", "printer_id": pid, "status": {"online": True, "state": state, "progress": (t - began) / 10}})
            time.sleep(0.2)
    finally:
        link._stop.set()
        exchange.join(5)
    said = [(at - began, m) for at, m in sent if m["type"] == "status"]
    in_turn = [m["printer"] for _, m in said if m["live"]["state"] == "printing"]
    first = set(in_turn[:90])
    assert len(first) == 90 and len(in_turn) - 90 <= STATUSES_PER_S * 5          # each has its turn, and the cloud's limit is far
    # what matters does not wait for it
    assert next(at for at, m in said if m["live"]["state"] == "error") < 4.6
