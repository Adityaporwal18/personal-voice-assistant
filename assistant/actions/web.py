"""Actions: web and info (search, open a site, weather, news, YouTube)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import httpx

from .. import blocklist
from . import laptop
from .registry import ActionError, ActionResult, action

GROUP = "Web and info"

# Well-known sites by their spoken name.
SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com", "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com", "docs": "https://docs.google.com",
    "calendar": "https://calendar.google.com", "translate": "https://translate.google.com",
    "news": "https://news.google.com", "github": "https://github.com",
    "wikipedia": "https://www.wikipedia.org", "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com", "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com", "twitter": "https://x.com", "x": "https://x.com",
    "linkedin": "https://www.linkedin.com", "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "netflix": "https://www.netflix.com",
    "hotstar": "https://www.hotstar.com", "spotify": "https://open.spotify.com",
    "reddit": "https://www.reddit.com", "stack overflow": "https://stackoverflow.com",
    "irctc": "https://www.irctc.co.in",
}

DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.IGNORECASE)
HEADERS = {"User-Agent": "Mozilla/5.0 (voice-assistant)"}


def http_get(url: str, params: dict | None = None) -> httpx.Response:
    """One web request with a short timeout. Tests replace this function."""
    try:
        response = httpx.get(url, params=params, headers=HEADERS, timeout=8,
                             follow_redirects=True)
        response.raise_for_status()
        return response
    except httpx.HTTPError as exc:
        raise ActionError("I could not reach the internet for that.") from exc


def search_web(query: str) -> list[dict]:
    """Top web results as title, link and a short text. Tests replace this function."""
    try:
        from ddgs import DDGS

        results = DDGS().text(query, max_results=5)
    except Exception:
        return []
    return [{"title": r.get("title", ""), "link": r.get("href", ""), "text": r.get("body", "")}
            for r in results]


# --- web search ------------------------------------------------------------

@action("web_search", GROUP,
        "Search the internet and get the top results, to answer questions about facts, "
        "people, places or anything recent. Not for files on the laptop (use find_file). Set "
        "open_in_browser to true only when the user wants to see the results page.",
        params={"query": {"type": "string", "maxLength": 200},
                "open_in_browser": {"type": "boolean"}},
        required=["query"],
        describe=lambda a: f"search the web for {a['query']}",
        external=True, readonly=lambda a: not a.get("open_in_browser"))
def web_search(ctx, query: str, open_in_browser: bool = False) -> ActionResult:
    page = "https://www.google.com/search?q=" + quote_plus(query)
    if open_in_browser:
        laptop.open_url(page)
        return ActionResult(True, f"Opened a web search for {query}.",
                            hi=f"{query} के लिए वेब सर्च खोल दी है।")
    results = search_web(query)
    if not results:
        laptop.open_url(page)
        return ActionResult(True, "I could not read the results, so I opened the search "
                                  "page in the browser.")
    return ActionResult(True, f"Web results for {query}.", results)


# --- open a site -------------------------------------------------------------

def resolve_site(site: str) -> str:
    key = site.lower().strip()
    if key in SITES:
        return SITES[key]
    if "://" in key:
        return site.strip()
    if DOMAIN.match(key):
        return "https://" + site.strip()
    # An unknown name: search for it rather than guess an address.
    return "https://www.google.com/search?q=" + quote_plus(site)


def _resolve_site(ctx, args: dict) -> dict:
    # "_name" is what the user called it ("Gmail"), for the spoken reply.
    name = args["site"].strip()
    return {**args, "site": resolve_site(name), "_name": name if "/" not in name else "the page"}


@action("open_site", GROUP,
        "Open a website in the browser. Give a well-known name such as YouTube or Gmail, or "
        "a web address.",
        params={"site": {"type": "string", "maxLength": 200,
                         "description": "Site name or web address"},
                "_name": {"type": "string", "maxLength": 200}},
        required=["site"],
        describe=lambda a: f"open {a['site']}",
        prepare=_resolve_site)
def open_site(ctx, site: str, _name: str = "") -> ActionResult:
    if blocklist.url_blocked(site):
        raise ActionError(blocklist.BLOCK_REASON)
    laptop.open_url(site)
    name = _name or "the page"
    return ActionResult(True, f"Opened {name}.", hi=f"{name} खोल दिया है।")


# --- weather -----------------------------------------------------------------

WEATHER_CODES = {
    0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
    65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
    75: "heavy snow", 77: "snow", 80: "rain showers", 81: "rain showers",
    82: "heavy rain showers", 85: "snow showers", 86: "snow showers", 95: "thunderstorm",
    96: "thunderstorm with hail", 99: "thunderstorm with hail",
}


@action("weather", GROUP,
        "Get the weather now and the forecast for today and tomorrow. Leave 'city' out to use "
        "the user's home city.",
        params={"city": {"type": "string", "maxLength": 60}},
        describe=lambda a: f"check the weather in {a.get('city') or 'your city'}",
        external=True, readonly=True)
def weather(ctx, city: str | None = None) -> ActionResult:
    city = city or str(ctx.core.settings.get("home_city"))
    if not city:
        raise ActionError("I do not know your city yet. Tell me the city, or set a home "
                          "city in Settings.")
    data = fetch_weather(city)
    return ActionResult(True, f"Weather for {data['place']}.", data)


def fetch_weather(city: str) -> dict:
    """The weather now and for today and tomorrow (also used by the daily briefing)."""
    places = http_get("https://geocoding-api.open-meteo.com/v1/search",
                      {"name": city, "count": 1}).json().get("results") or []
    if not places:
        raise ActionError(f"I could not find a place called {city}.")
    place = places[0]
    forecast = http_get("https://api.open-meteo.com/v1/forecast", {
        "latitude": place["latitude"], "longitude": place["longitude"],
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "timezone": "auto", "forecast_days": 2,
    }).json()
    now, daily = forecast["current"], forecast["daily"]
    data = {
        "place": f"{place['name']}, {place.get('country', '')}".strip(", "),
        "now": {
            "temperature_c": now["temperature_2m"], "feels_like_c": now["apparent_temperature"],
            "humidity_percent": now["relative_humidity_2m"], "wind_kmh": now["wind_speed_10m"],
            "sky": WEATHER_CODES.get(now["weather_code"], "unknown"),
        },
        "days": [
            {"day": label, "max_c": daily["temperature_2m_max"][i],
             "min_c": daily["temperature_2m_min"][i],
             "rain_chance_percent": daily["precipitation_probability_max"][i],
             "sky": WEATHER_CODES.get(daily["weather_code"][i], "unknown")}
            for i, label in enumerate(["today", "tomorrow"])
        ],
    }
    return data


# --- news --------------------------------------------------------------------

@action("news_headlines", GROUP,
        "Get the latest news headlines. Give 'topic' for news about one subject.",
        params={"topic": {"type": "string", "maxLength": 80}},
        describe=lambda a: f"get news headlines{' about ' + a['topic'] if a.get('topic') else ''}",
        external=True, readonly=True)
def news_headlines(ctx, topic: str | None = None) -> ActionResult:
    return ActionResult(True, "Latest headlines.", fetch_headlines(topic))


def fetch_headlines(topic: str | None = None, limit: int = 6) -> list[str]:
    """The latest headlines (also used by the daily briefing)."""
    region = {"hl": "en-IN", "gl": "IN", "ceid": "IN:en"}
    if topic:
        response = http_get("https://news.google.com/rss/search", {"q": topic, **region})
    else:
        response = http_get("https://news.google.com/rss", region)
    try:
        items = ET.fromstring(response.content).findall("./channel/item")
    except ET.ParseError as exc:
        raise ActionError("I could not read the news feed.") from exc
    headlines = [item.findtext("title", "").strip() for item in items[:limit]]
    headlines = [h for h in headlines if h]
    if not headlines:
        raise ActionError("I found no headlines.")
    return headlines


# --- YouTube -----------------------------------------------------------------

VIDEO_ID = re.compile(r'"videoId":"([\w-]{11})"')


@action("youtube_play", GROUP,
        "Play a song or video on YouTube in the browser.",
        params={"query": {"type": "string", "maxLength": 150,
                          "description": "What to play"}},
        required=["query"],
        describe=lambda a: f"play {a['query']} on YouTube")
def youtube_play(ctx, query: str) -> ActionResult:
    results_page = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    try:
        match = VIDEO_ID.search(http_get(results_page).text)
    except ActionError:
        match = None
    if match:
        laptop.open_url(f"https://www.youtube.com/watch?v={match.group(1)}")
        return ActionResult(True, f"Playing {query} on YouTube.",
                            hi=f"YouTube पर {query} चला दिया है।")
    laptop.open_url(results_page)
    return ActionResult(True, f"Opened YouTube results for {query}.",
                        hi=f"YouTube पर {query} के नतीजे खोल दिए हैं।")
