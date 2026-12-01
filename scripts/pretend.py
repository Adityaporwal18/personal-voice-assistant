"""A pretend laptop for the live checks.

The AI really chooses and the safety gate really checks, but no app is
opened, no file is touched and nothing is deleted.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def pretend_laptop() -> None:
    """Replace everything that would touch the real laptop."""
    from assistant.actions import laptop, web
    from assistant.vision import screen

    def nothing(*args, **kwargs):
        return None

    resume = Path.home() / "Documents" / "old-resume.pdf"
    real_is_file = Path.is_file
    Path.is_file = lambda self: self == resume or real_is_file(self)      # type: ignore
    real_stat = Path.stat
    Path.stat = lambda self, *a, **k: real_stat(Path.home() if self == resume else self, *a, **k)  # type: ignore

    laptop.installed_apps = lambda: {"google chrome": "Google Chrome", "notes": "Notes",
                                     "spotify": "Spotify", "safari": "Safari",
                                     "calculator": "Calculator"}
    laptop.app_is_running = lambda name: True
    laptop.get_volume = lambda: 40
    laptop.get_brightness = lambda: 50
    laptop.battery = lambda: {"percent": 76, "charging": False, "minutes_left": 180}
    laptop.find_files = lambda query, limit=8: [resume] if query.lower() in resume.name else []
    laptop.fuzzy_files = lambda query, limit=8: []
    laptop.screenshot = lambda path: (path.parent.mkdir(parents=True, exist_ok=True),
                                      path.write_bytes(b"png"))
    for name in ("open_app", "quit_app", "set_volume", "set_muted", "set_brightness",
                 "lock_screen", "open_path", "open_url", "move_to_trash", "notify"):
        setattr(laptop, name, nothing)
    laptop.active_app = lambda: "Notes"
    laptop.window_title = lambda: "Shopping list"
    laptop.clipboard_text = lambda: "Remember to buy milk, bread and eggs before Friday."
    laptop.press_save = nothing
    web.search_web = lambda query: [{"title": "Burj Khalifa", "link": "https://example.com",
                                     "text": "The Burj Khalifa in Dubai is 828 metres tall."}]
    web.http_get = _pretend_web
    screen.capture_screen = sample_picture


def _pretend_web(url: str, params: dict | None = None):
    """Fixed answers for the weather, the news and YouTube, so the check needs no internet
    for anything except the AI service itself."""
    import httpx

    if "geocoding-api" in url:
        body = {"results": [{"name": (params or {}).get("name", "Kanpur"), "country": "India",
                             "latitude": 22.7, "longitude": 75.9}]}
    elif "open-meteo" in url:
        body = {"current": {"temperature_2m": 27.0, "apparent_temperature": 28.0,
                            "relative_humidity_2m": 40, "weather_code": 1, "wind_speed_10m": 9.0},
                "daily": {"temperature_2m_max": [30.0, 31.0], "temperature_2m_min": [18.0, 19.0],
                          "precipitation_probability_max": [5, 10], "weather_code": [1, 2]}}
    elif "news.google.com" in url:
        items = "".join(f"<item><title>Headline {n}</title></item>" for n in range(1, 5))
        return httpx.Response(200, request=httpx.Request("GET", url),
                              text=f"<rss><channel>{items}</channel></rss>")
    else:
        return httpx.Response(200, request=httpx.Request("GET", url),
                              text='"videoId":"dQw4w9WgXcQ"')
    return httpx.Response(200, request=httpx.Request("GET", url), json=body)


def sample_picture() -> bytes:
    """A simple picture with clear text, for the camera and screen checks."""
    image = np.full((480, 720, 3), 245, dtype=np.uint8)
    cv2.rectangle(image, (60, 60), (660, 420), (40, 40, 200), 6)
    cv2.putText(image, "ERROR 404", (110, 220), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (20, 20, 20), 7)
    cv2.putText(image, "File not found", (150, 330), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (20, 20, 20), 4)
    return cv2.imencode(".jpg", image)[1].tobytes()


class PretendCamera:
    def capture(self) -> bytes:
        return sample_picture()

    def frame(self):
        return cv2.imdecode(np.frombuffer(sample_picture(), dtype=np.uint8), cv2.IMREAD_COLOR)

    def close(self) -> None:
        pass
