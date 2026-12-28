"""What the viewer draws of a simulation, as numbers: the way it travels from the workshop to the web service."""
from __future__ import annotations

import struct
from typing import Any

import numpy as np

MAGIC = b"PSF1"
_HEAD = struct.Struct("<4sII")            # mark, points, triangles
MAX_TRIANGLES = 150_000                   # as fea.py keeps them
ROOM = _HEAD.size + 20 * 3 * MAX_TRIANGLES + 12 * MAX_TRIANGLES


def pack(field: dict[str, Any]) -> bytes:
    pos, vm, u = (np.asarray(field[k], dtype="<f4") for k in ("positions", "von_mises", "displacement"))
    tri = np.asarray(field["indices"], dtype="<u4")
    return _HEAD.pack(MAGIC, len(vm), len(tri) // 3) + pos.tobytes() + vm.tobytes() + u.tobytes() + tri.tobytes()


def unpack(data: bytes) -> dict[str, Any]:
    """ValueError when it is anything else than what `pack` makes of a real mesh."""
    if len(data) < _HEAD.size:
        raise ValueError("cut")
    mark, n, t = _HEAD.unpack_from(data)
    if mark != MAGIC or not 3 <= n <= 3 * MAX_TRIANGLES or not 1 <= t <= MAX_TRIANGLES or len(data) != _HEAD.size + 20 * n + 12 * t:
        raise ValueError("not a field")
    values = np.frombuffer(data, dtype="<f4", count=5 * n, offset=_HEAD.size)
    tri = np.frombuffer(data, dtype="<u4", count=3 * t, offset=_HEAD.size + 20 * n)
    if not np.isfinite(values).all() or tri.max() >= n:
        raise ValueError("not a field")

    def numbers(a: Any, places: int) -> list[float]:
        return np.round(a.astype(np.float64), places).tolist()
    return {"positions": numbers(values[:3 * n], 4), "indices": tri.tolist(), "von_mises": numbers(values[3 * n:4 * n], 4), "displacement": numbers(values[4 * n:], 6)}
