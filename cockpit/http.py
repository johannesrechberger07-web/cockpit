"""Kleiner HTTP-Helfer (nur Standardbibliothek)."""
from __future__ import annotations

import json
import urllib.request

UA = "Mozilla/5.0 (insider-cockpit; private use) Python-urllib"


def get_text(url: str, timeout: int = 20, headers: dict | None = None) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def get_json(url: str, timeout: int = 20) -> dict:
    return json.loads(get_text(url, timeout))


def post_json(url: str, payload: dict, headers: dict, timeout: int = 60) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def post_text(url: str, body: str, headers: dict, timeout: int = 20) -> None:
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers)
    urllib.request.urlopen(req, timeout=timeout).read()
