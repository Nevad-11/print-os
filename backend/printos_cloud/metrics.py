"""What the service measures of itself, in the text format of Prometheus: numbers, never a name, an address or a workspace.

Read at /api/metrics with PRINTOS_CLOUD_METRICS_TOKEN; without that setting the page does not exist.
"""
from __future__ import annotations

import hmac
import logging
import shutil
import threading
import time
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any, Iterator

import psycopg
from psycopg_pool import PoolTimeout

from printos.core.config import APP_VERSION
from printos.core.events import bus

if TYPE_CHECKING:
    from .context import Service
    from .scheduler import Scheduler

BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
log = logging.getLogger("printos.cloud.metrics")


def part(path: str) -> str:
    """Few values: a path holds identifiers."""
    return "bridge" if path.startswith("/api/bridge/") else "workspace" if path.startswith("/api/w/") else "account" if path.startswith("/api/") else "page"


class Errors(logging.Handler):
    """Counts what the log says at the level of an error, by the module that says it."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.by_logger: Counter[str] = Counter()

    def emit(self, record: logging.LogRecord) -> None:
        self.by_logger[record.name] += 1


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str]] = Counter()
        self._slower: Counter[tuple[str, float]] = Counter()
        self._seconds: defaultdict[str, float] = defaultdict(float)
        self.errors = Errors()
        self.started = time.time()

    def request(self, path: str, status: int, seconds: float) -> None:
        """`seconds`: until the answer begins; a live page or a camera lasts for hours."""
        p = part(path)
        with self._lock:
            self._requests[p, f"{status // 100}xx"] += 1
            self._seconds[p] += seconds
            for b in BUCKETS:
                if seconds <= b:
                    self._slower[p, b] += 1

    @staticmethod
    def allowed(s: "Service", authorization: str) -> bool:
        return hmac.compare_digest(authorization.encode(), f"Bearer {s.settings.metrics_token}".encode())

    def text(self, s: "Service", scheduler: "Scheduler") -> str:
        return "".join(self._lines(s, scheduler))

    def _lines(self, s: "Service", scheduler: "Scheduler") -> Iterator[str]:
        def write(name: str, kind: str, about: str, values: list[tuple[str, float]]) -> str:
            return f"# HELP printos_{name} {about}\n# TYPE printos_{name} {kind}\n" + "".join(f"printos_{name}{labels} {value:.17g}\n" for labels, value in values)
        yield write("info", "gauge", "Version of the service.", [(f'{{version="{APP_VERSION}"}}', 1)])
        yield write("start_time_seconds", "gauge", "When the service started.", [("", self.started)])
        with self._lock:
            requests, slower, seconds = dict(self._requests), dict(self._slower), dict(self._seconds)
        yield write("requests_total", "counter", "Requests answered.", [(f'{{part="{p}",status="{c}"}}', n) for (p, c), n in sorted(requests.items())])
        lines: list[str] = ["# HELP printos_request_seconds Time until an answer begins.\n# TYPE printos_request_seconds histogram\n"]
        for p, total in sorted(seconds.items()):
            n = sum(v for (q, _), v in requests.items() if q == p)
            lines += [f'printos_request_seconds_bucket{{part="{p}",le="{b}"}} {slower.get((p, b), 0)}\n' for b in BUCKETS]
            lines += [f'printos_request_seconds_bucket{{part="{p}",le="+Inf"}} {n}\n', f'printos_request_seconds_sum{{part="{p}"}} {total:.6f}\n', f'printos_request_seconds_count{{part="{p}"}} {n}\n']
        yield "".join(lines)
        yield write("errors_total", "counter", "Errors written in the log.", [(f'{{logger="{k}"}}', n) for k, n in sorted(self.errors.by_logger.items())])
        yield write("bridges_connected", "gauge", "Bridges connected now.", [("", len(s.hub.links))])
        yield write("pages_live", "gauge", "Pages receiving live messages.", [("", bus.streams())])
        yield write("cameras_watched", "gauge", "Cameras being relayed.", [("", s.cameras.live())])
        running, waiting = s.compute.turns.count()
        yield write("computations", "gauge", "3D analyses and repairs.", [('{state="running"}', running), ('{state="waiting"}', waiting)])
        yield write("job_age_seconds", "gauge", "Since each scheduled job last ended a round.", [(f'{{job="{k}"}}', v) for k, v in sorted(scheduler.ages().items())])
        yield write("job_failures_total", "counter", "Rounds of scheduled jobs that failed.", [(f'{{job="{k}"}}', n) for k, n in sorted(scheduler.failures.items())])
        stats: dict[str, Any] = s.db.pool.get_stats()
        yield write("db_connections", "gauge", "Connections to the database.", [(f'{{state="{k}"}}', stats.get(v, 0)) for k, v in (("open", "pool_size"), ("free", "pool_available"), ("most", "pool_max"))])
        yield write("db_waiting", "gauge", "Requests waiting for a connection.", [("", stats.get("requests_waiting", 0))])
        yield write("db_refused_total", "counter", "Requests that waited for a connection in vain.", [("", stats.get("requests_errors", 0))])
        disk = shutil.disk_usage(s.settings.data_dir)
        yield write("disk_bytes", "gauge", "Disk of the files.", [('{state="free"}', disk.free), ('{state="size"}', disk.total)])
        saved = s.settings.data_dir / "last-backup"                 # written by nightly.sh
        if saved.exists():
            yield write("last_backup_time_seconds", "gauge", "End of the last good nightly backup.", [("", saved.stat().st_mtime)])
        try:
            with s.db.tx(wait=3) as c:
                yield write("total", "gauge", "Rows and sizes, read in the database.", [(f'{{of="{r["name"]}"}}', r["value"]) for r in c.execute("SELECT * FROM cloud.totals()")])
            up = 1
        except (psycopg.Error, PoolTimeout):
            log.warning("the database does not answer")
            up = 0
        yield write("database_up", "gauge", "1 when the database answers.", [("", up)])
