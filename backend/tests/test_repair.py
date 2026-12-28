"""Mesh repair: each defect, volumes checked against exact values, API end to end."""
import io
import time

import numpy as np
import pytest
import trimesh

from printos.mesh.repair import RepairOptions, boundary_loops, repair_arrays


def _fix(m, **kw):
    v, f, ops, warnings = repair_arrays(np.asarray(m.vertices, float), np.asarray(m.faces), RepairOptions(**kw))
    r = trimesh.Trimesh(v, f, process=False)
    return r, {o["step"]: o for o in ops}, warnings


def box(size=20, at=(0, 0, 0)):
    b = trimesh.creation.box((size, size, size))
    b.apply_translation(at)
    return b


def test_holes_closed_with_consistent_winding():
    m = box()
    m.update_faces(np.arange(12) > 2)            # three faces removed: one 5-edge hole
    assert len(boundary_loops(np.asarray(m.faces))) == 1
    r, ops, _ = _fix(m)
    assert r.is_watertight and r.is_winding_consistent
    assert r.volume == pytest.approx(8000)
    assert ops["holes"]["count"] == 1


def test_large_curved_hole_is_closed_flat_and_reported():
    s = trimesh.creation.icosphere(4, radius=10)
    s.update_faces(s.triangles_center[:, 2] < 8)
    s.remove_unreferenced_vertices()
    r, ops, _ = _fix(s)
    assert r.is_watertight and r.is_winding_consistent
    # the cap is closed flat: volume of the sphere minus the cut cap, not the full sphere
    assert 4000 < r.volume < 4189


def test_orientation_local_and_global():
    m = box()
    f = m.faces.copy()
    f[:4] = f[:4, ::-1]
    r, ops, _ = _fix(trimesh.Trimesh(m.vertices, f, process=False))
    assert r.is_winding_consistent and r.volume == pytest.approx(8000)
    assert ops["normals"]["count"] == 4
    r, ops, _ = _fix(trimesh.Trimesh(m.vertices, m.faces[:, ::-1], process=False))
    assert r.volume == pytest.approx(8000) and ops["normals"]["count"] == 12


def test_duplicates_degenerate_and_fin():
    m = box()
    faces = np.vstack([m.faces, m.faces[:5], [[0, 3, 5]], [[1, 1, 2]]])
    r, ops, _ = _fix(trimesh.Trimesh(m.vertices, faces, process=False))
    assert r.is_watertight and r.volume == pytest.approx(8000) and len(r.faces) == 12
    assert ops["duplicates"]["count"] == 5 and ops["degenerate"]["count"] == 1
    assert ops["non_manifold"]["count"] == 1


def test_overlapping_shells_union_exact_volume():
    r, ops, _ = _fix(trimesh.util.concatenate([box(), box(at=(10, 5, 3))]))
    assert r.is_watertight and len(r.split(only_watertight=False)) == 1
    assert r.volume == pytest.approx(20 ** 3 * 2 - 10 * 15 * 17)
    assert ops["merge"]["count"] == 1


def test_cavities_kept_and_nested_parts():
    inner = box(10)
    hollow = trimesh.util.concatenate([box(), trimesh.Trimesh(inner.vertices, inner.faces[:, ::-1], process=False)])
    r, _, _ = _fix(hollow)
    assert r.volume == pytest.approx(7000)
    # cavity modelled with outward normals is recognised as a cavity
    r, ops, _ = _fix(trimesh.util.concatenate([box(), box(10)]))
    assert r.volume == pytest.approx(7000) and "cavité" in ops["normals"]["detail"]
    # a solid part inside the cavity stays solid
    r, _, _ = _fix(trimesh.util.concatenate([box(), box(10), box(4)]))
    assert r.volume == pytest.approx(7000 + 64)
    # separate parts are left as they are
    r, _, _ = _fix(trimesh.util.concatenate([box(), box(at=(100, 0, 0))]))
    assert r.volume == pytest.approx(16000) and len(r.split()) == 2


def test_debris_thresholds_and_options_off():
    m = trimesh.util.concatenate([box(), box(0.2, at=(30, 0, 0))])
    r, ops, _ = _fix(m)
    assert ops["debris"]["count"] == 1 and r.volume == pytest.approx(8000)
    r, ops, _ = _fix(m, remove_debris=False)
    assert "debris" not in ops and len(r.split()) == 2
    m2 = box()
    m2.update_faces(np.arange(12) > 1)
    r, ops, _ = _fix(m2, fill_holes=False)
    assert not r.is_watertight and "holes" not in ops


def test_large_mesh_time():
    s = trimesh.creation.icosphere(6, radius=30)
    s.update_faces(s.triangles_center[:, 0] < 25)
    s.remove_unreferenced_vertices()
    t = time.time()
    r, ops, _ = _fix(s)
    assert r.is_watertight and time.time() - t < 30


def _stl(m) -> bytes:
    buf = io.BytesIO()
    m.export(buf, file_type="stl")
    return buf.getvalue()


def test_repair_api_creates_new_model(client):
    broken = trimesh.util.concatenate([box(), box(at=(10, 5, 3))])
    broken.update_faces(np.arange(len(broken.faces)) != 0)      # a hole
    faces = np.vstack([broken.faces, broken.faces[:3]])           # duplicates
    data = _stl(trimesh.Trimesh(broken.vertices, faces, process=False))
    m = client.post("/api/models", files={"file": ("bracket.stl", data, "model/stl")}, data={"tags": "client"}).json()
    from printos.core import files
    from printos.core.jobs import jobs
    r = client.post(f"/api/models/{m['id']}/repair", json={"remove_debris": True})
    assert r.status_code == 200, r.text
    deadline = time.time() + 120
    while (j := jobs.get(r.json()["id"])).status not in ("done", "error") and time.time() < deadline:
        time.sleep(0.2)
    assert j.status == "done", j.error
    res = j.result
    assert res["before"]["printable"] is False and res["after"]["printable"] is True
    assert res["after"]["watertight"] and res["after"]["shells"] == 1
    assert res["after"]["volume_cm3"] == pytest.approx((8000 * 2 - 10 * 15 * 17) / 1000, rel=1e-6)
    new = client.get(f"/api/models/{res['model_id']}").json()
    assert new["name"] == "bracket (réparé)" and "réparé" in new["tags"] and "client" in new["tags"]
    assert new["stats"]["repair"]["from_model_id"] == m["id"] and new["analysis"]["printable"]
    # the original is untouched
    orig = client.get(f"/api/models/{m['id']}").json()
    assert orig["file_path"] == m["file_path"] and orig["analysis"]["printable"] is False
    with files.store().open(f"files/{orig['file_path']}") as f:
        assert f.read() == data
    assert client.post("/api/models/999/repair", json={}).status_code == 404
    assert client.post(f"/api/models/{m['id']}/repair", json={"bogus": 1}).status_code == 422


def test_assistant_repair_tool(client):
    from printos.assistant import tools
    m = box()
    m.update_faces(np.arange(12) > 0)
    mid = client.post("/api/models", files={"file": ("cube.stl", _stl(m), "model/stl")}).json()["id"]
    assert tools.TOOLS["repair_model"].sensitive
    res, err = tools.execute("repair_model", {"model_id": mid})
    assert not err and res["after"]["printable"] and res["operations"]


@pytest.mark.parametrize("seed,holes", [(1, 100), (3, 5000)])
def test_scattered_holes_flips_and_duplicates(seed, holes):
    """Dense closed surface with many holes (some touching at a vertex), flipped faces, duplicates."""
    rng = np.random.default_rng(seed)
    t = trimesh.creation.torus(30, 10, major_sections=256, minor_sections=128)
    f = np.delete(t.faces.copy(), rng.choice(len(t.faces), holes, replace=False), axis=0)
    flip = rng.choice(len(f), 300, replace=False)
    f[flip] = f[flip][:, ::-1]
    f = np.vstack([f, f[rng.choice(len(f), 50)]])
    r, ops, _ = _fix(trimesh.Trimesh(t.vertices, f, process=False))
    assert r.is_watertight and r.is_winding_consistent
    assert r.volume == pytest.approx(t.volume, rel=1e-4)
    assert ops["duplicates"]["count"] == 50 and ops["normals"]["count"] == 300
