"""Push-Nachrichten über ntfy.sh und Merken bereits gemeldeter Signale."""
from __future__ import annotations

from datetime import date, timedelta

from cockpit.http import post_json

NTFY = "https://ntfy.sh/"


def new_alerts(alerts: list[dict], state: dict, today: date, limit: int | None = None) -> list[dict]:
    seen = state.setdefault("gemeldet", {})
    cutoff = (today - timedelta(days=60)).isoformat()
    for k in [k for k, v in seen.items() if v < cutoff]:
        del seen[k]
    fresh = [a for a in alerts if a["key"] not in seen][:limit]
    for a in fresh:
        seen[a["key"]] = today.isoformat()
    return fresh


def send(topic: str, title: str, message: str, priority: int = 4, tags=None, click: str | None = None) -> bool:
    if not topic:
        return False
    payload = {"topic": topic, "title": title, "message": message, "priority": priority, "tags": tags or []}
    if click:
        payload["click"] = click
    try:
        post_json(NTFY, payload, {})
        return True
    except Exception:
        return False
