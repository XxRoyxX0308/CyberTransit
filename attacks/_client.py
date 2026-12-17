"""Shared helpers for the attack scripts.

Every attack posts to the transport server's ``/update`` endpoint. Some attacks
run as an unauthenticated outsider (no headers); others model a *compromised but
authenticated* telemetry device that holds valid credentials. The lab's dev
credentials come from :mod:`cybertransit.config`, so the attacker and the
(defended) server share them by default — exactly the insider/compromised-device
threat the advanced defenses are meant to catch.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from cybertransit.config import SETTINGS  # noqa: E402
from cybertransit.signing import signed_headers  # noqa: E402


class AttackClient:
    def __init__(self, server_url: str | None = None, authenticated: bool = False):
        self.server_url = (server_url or SETTINGS.base_url()).rstrip("/")
        self.authenticated = authenticated
        self._client = httpx.Client(timeout=5.0)

    def _headers(self, body: bytes) -> dict[str, str]:
        if not self.authenticated:
            return {"content-type": "application/json"}
        h = signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)
        h["content-type"] = "application/json"
        return h

    def send(self, payload: dict) -> httpx.Response:
        body = json.dumps(payload).encode()
        return self._client.post(
            f"{self.server_url}/update", content=body, headers=self._headers(body)
        )

    def send_raw(self, body: bytes, headers: dict[str, str]) -> httpx.Response:
        """Replay captured bytes verbatim (used by the replay attack)."""
        return self._client.post(f"{self.server_url}/update", content=body, headers=headers)

    def board(self) -> dict:
        return self._client.get(f"{self.server_url}/api/board").json()

    def close(self) -> None:
        self._client.close()


def base_arg_parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--server", default=None, help="target server base URL")
    return p


def summarize_board(board: dict, limit: int = 6) -> str:
    rows = []
    for s in board.get("stops", [])[:limit]:
        eta = s["eta_minutes"]
        eta_s = "--" if eta is None else f"{eta:>5}"
        rows.append(f"    {s['sequence']:>2} {s['name_en']:<24} eta={eta_s} bus={s['serving_bus']}")
    return "\n".join(rows)
