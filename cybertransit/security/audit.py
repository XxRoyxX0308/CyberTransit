"""Security audit log.

Every blocked request is appended to ``security.log`` with a timestamp, source IP,
the rejecting layer's reason, and a short payload summary. The file is the
evidence trail the project rubric asks for.
"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path, echo: bool = True):
        self.path = Path(path)
        self.echo = echo
        self._lock = threading.Lock()

    def record(self, source_ip: str, status: int, reason: str, summary: str) -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[BLOCKED] {ts} - IP: {source_ip} - HTTP {status} - {reason} - {summary}"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        if self.echo:
            print(line)

    @staticmethod
    def summarize(payload: dict) -> str:
        return (
            f"bus={payload.get('bus_id')} "
            f"pos=({payload.get('lat')},{payload.get('lon')}) "
            f"speed={payload.get('speed_kmh')} status={payload.get('status')}"
        )
