"""Answer cards: small, ready-to-draw facts for the Home screen.

When an action gives something worth looking at (the weather, a timer, the
battery, web results, a list), its result gets a "card" here: a small
dictionary with only what the app draws. The app never gets the raw action
data, and it draws every text as text (never as HTML).
"""

from __future__ import annotations

import time
from urllib.parse import urlparse

MAX_ITEMS = 6
MAX_TEXT = 140


def _text(value, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _number(value, digits: int = 0):
    try:
        number = round(float(value), digits)
    except (TypeError, ValueError):
        return None
    return int(number) if digits == 0 else number


def _weather(data: dict) -> dict | None:
    now = data.get("now") or {}
    if _number(now.get("temperature_c")) is None:
        return None
    days = []
    for day in (data.get("days") or [])[:2]:
        days.append({"day": _text(day.get("day"), 20), "max": _number(day.get("max_c")),
                     "min": _number(day.get("min_c")),
                     "rain": _number(day.get("rain_chance_percent")),
                     "sky": _text(day.get("sky"), 30)})
    return {"kind": "weather", "place": _text(data.get("place"), 50),
            "temp": _number(now.get("temperature_c")), "feels": _number(now.get("feels_like_c")),
            "sky": _text(now.get("sky"), 30), "humidity": _number(now.get("humidity_percent")),
            "wind": _number(now.get("wind_kmh")), "days": days}


def _web(data: list, message: str) -> dict | None:
    results = []
    for item in data[:3]:
        link = str(item.get("link") or "")
        parts = urlparse(link)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue                       # only ordinary web links are ever shown
        results.append({"title": _text(item.get("title"), 90), "link": link[:500],
                        "source": parts.netloc.removeprefix("www.")[:60],
                        "text": _text(item.get("text"), 150)})
    if not results:
        return None
    return {"kind": "web", "title": _text(message, 80), "results": results}


def build(action: str, status: str, message: str, data) -> dict | None:
    """The card for one action result, or None when there is nothing to draw."""
    if status != "done":
        return None
    try:
        if action == "weather" and isinstance(data, dict):
            return _weather(data)
        if action == "battery_status" and isinstance(data, dict):
            percent = _number(data.get("percent"))
            if percent is None:
                return None
            return {"kind": "battery", "percent": max(0, min(100, percent)),
                    "charging": bool(data.get("charging")),
                    "minutes_left": _number(data.get("minutes_left"))}
        if action == "set_timer" and isinstance(data, dict):
            seconds = _number(data.get("seconds"))
            if not seconds or seconds <= 0:
                return None
            return {"kind": "timer", "seconds": seconds, "ends": round(time.time() + seconds, 1),
                    "label": _text(message, 60)}
        if action in ("set_reminder", "set_alarm") and isinstance(data, dict):
            what = "Alarm" if action == "set_alarm" else "Reminder"
            return {"kind": "list", "title": what + " set", "icon": "bell",
                    "items": [{"text": _text(data.get("text") or what),
                               "note": _text(data.get("when"), 40)}]}
        if action == "list_scheduled" and isinstance(data, list):
            items = [{"text": _text(item.get("text") or str(item.get("kind", "")).title()),
                      "note": _text(f"{item.get('kind', '')} · {item.get('when', '')}", 50)}
                     for item in data[:MAX_ITEMS] if isinstance(item, dict)]
            return {"kind": "list", "title": "Waiting", "icon": "bell", "items": items,
                    "more": max(0, len(data) - MAX_ITEMS)}
        if action == "todo" and isinstance(data, list):
            items = [{"text": _text(item)} for item in data[:MAX_ITEMS]]
            return {"kind": "list", "title": "To-do", "icon": "check", "items": items,
                    "more": max(0, len(data) - MAX_ITEMS)}
        if action == "web_search" and isinstance(data, list):
            return _web([item for item in data if isinstance(item, dict)], message)
    except (AttributeError, TypeError, ValueError):
        return None                        # odd data: no card, the spoken reply is enough
    return None
