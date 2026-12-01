"""Actions: daily use (reminder, alarm, timer, to-do list)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta  # noqa: F401  (datetime is used by the briefing too)

from ..scheduler import describe_time, describe_time_hi
from .registry import ActionError, ActionResult, action

GROUP = "Daily use"
TIME_HELP = ("Exact local date and time as YYYY-MM-DDTHH:MM, worked out from the current "
             "time in the context")
CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_time(value: str, roll_forward: bool = False) -> float:
    """Read a date and time from the AI. A bare "HH:MM" means the next time it comes.

    roll_forward: a time earlier today is moved to tomorrow (used for alarms).
    """
    value = value.strip()
    now = datetime.now()
    clock = CLOCK.match(value)
    try:
        if clock:
            moment = now.replace(hour=int(clock.group(1)), minute=int(clock.group(2)),
                                 second=0, microsecond=0)
            if moment <= now:
                moment += timedelta(days=1)
        else:
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is not None:
                moment = moment.astimezone().replace(tzinfo=None)
    except ValueError as exc:
        raise ActionError("I did not understand that time. Please say it again.") from exc
    if roll_forward and now - timedelta(days=1) < moment <= now:
        moment += timedelta(days=1)
    if moment <= now:
        raise ActionError("That time has already passed. Tell me a time in the future.")
    if moment > now + timedelta(days=366):
        raise ActionError("That is more than a year away. Please pick an earlier time.")
    return moment.timestamp()


@action("set_reminder", GROUP,
        "Set a reminder that is announced at a certain time. Give either 'time' or "
        "'in_minutes'.",
        params={
            "text": {"type": "string", "maxLength": 200,
                     "description": "What to remind the user about, in their language"},
            "time": {"type": "string", "maxLength": 40, "description": TIME_HELP},
            "in_minutes": {"type": "integer", "minimum": 1, "maximum": 10080,
                           "description": "Use for 'in 20 minutes' style requests"},
        },
        required=["text"],
        describe=lambda a: (f"remind you to {a['text']}"
                            + (f" in {a['in_minutes']} minutes" if a.get("in_minutes")
                               else f" at {a.get('time', '')}")),
        confirm_free=True)
def set_reminder(ctx, text: str, time: str | None = None,
                 in_minutes: int | None = None) -> ActionResult:
    if in_minutes:
        due = _now() + in_minutes * 60
    elif time:
        due = parse_time(time)
    else:
        raise ActionError("When should I remind you?")
    ctx.core.scheduler.add("reminder", due, text)
    return ActionResult(True, f"Reminder set for {describe_time(due)}: {text}.",
                        {"when": describe_time(due), "text": text},
                        hi=f"रिमाइंडर लगा दिया है, {describe_time_hi(due)}: {text}।")


@action("set_alarm", GROUP,
        "Set an alarm that rings at a certain time.",
        params={
            "time": {"type": "string", "maxLength": 40,
                     "description": TIME_HELP + ", or HH:MM for the next time that comes"},
            "label": {"type": "string", "maxLength": 80},
        },
        required=["time"],
        describe=lambda a: f"set an alarm for {a['time']}",
        confirm_free=True)
def set_alarm(ctx, time: str, label: str | None = None) -> ActionResult:
    due = parse_time(time, roll_forward=True)
    ctx.core.scheduler.add("alarm", due, label or "")
    return ActionResult(True, f"Alarm set for {describe_time(due)}.", {"when": describe_time(due)},
                        hi=f"अलार्म लगा दिया है, {describe_time_hi(due)}।")


@action("set_timer", GROUP,
        "Start a countdown timer. Give minutes, seconds or both.",
        params={
            "minutes": {"type": "integer", "minimum": 0, "maximum": 1440},
            "seconds": {"type": "integer", "minimum": 0, "maximum": 3600},
            "label": {"type": "string", "maxLength": 60,
                      "description": "What the timer is for, such as tea"},
        },
        describe=lambda a: "start a timer")
def set_timer(ctx, minutes: int = 0, seconds: int = 0, label: str | None = None) -> ActionResult:
    total = minutes * 60 + seconds
    if total <= 0:
        raise ActionError("How long should the timer be?")
    ctx.core.scheduler.add("timer", _now() + total, label or "")
    def count(number: int, word: str) -> str:
        return f"{number} {word}" + ("" if number == 1 else "s")

    parts = ([count(minutes, "minute")] if minutes else []) + (
        [count(seconds, "second")] if seconds else [])
    spoken = " and ".join(parts)
    parts_hi = ([f"{minutes} मिनट"] if minutes else []) + ([f"{seconds} सेकंड"] if seconds else [])
    return ActionResult(True, f"Timer started for {spoken}.", {"seconds": total},
                        hi=f"{' '.join(parts_hi)} का टाइमर शुरू कर दिया है।")


def _now() -> float:
    return time.time()


@action("list_scheduled", GROUP,
        "List the reminders, alarms and timers that are still waiting.",
        describe=lambda a: "list your reminders, alarms and timers", readonly=True)
def list_scheduled(ctx) -> ActionResult:
    items = ctx.core.scheduler.pending()
    if not items:
        return ActionResult(True, "Nothing is scheduled.", [])
    return ActionResult(True, f"{len(items)} waiting.",
                        [{"kind": i["kind"], "when": i["when"], "text": i["text"]} for i in items])


def _find_scheduled(ctx, args: dict) -> dict:
    """Find the one waiting item that matches, so the question can name it."""
    words = [w for w in args["about"].lower().split() if w not in ("the", "my", "a")]
    items = ctx.core.scheduler.pending()
    matches = [i for i in items
               if words and all(w in f"{i['kind']} {i['text']}".lower() for w in words)]
    if not matches:
        raise ActionError("I found no waiting reminder, alarm or timer like that.")
    if len(matches) > 1:
        listed = "; ".join(f"{m['kind']} {m['text']} {m['when']}".strip() for m in matches[:4])
        raise ActionError(f"Several match: {listed}. Say which one more exactly.")
    item = matches[0]
    label = f"{item['kind']} {item['text']}".strip()
    return {"about": f"{label} ({item['when']})", "_id": item["id"]}


@action("cancel_scheduled", GROUP,
        "Cancel one waiting reminder, alarm or timer. Give words that describe it, such as "
        "'timer' or 'call mom'. The user is asked to confirm first.",
        params={"about": {"type": "string", "maxLength": 200},
                "_id": {"type": "integer"}},
        required=["about"],
        describe=lambda a: f"cancel the {a['about']}",
        prepare=_find_scheduled, confirm=True)
def cancel_scheduled(ctx, about: str, _id: int = 0) -> ActionResult:
    ctx.core.scheduler.cancel(_id)
    return ActionResult(True, f"Cancelled the {about}.", hi=f"रद्द कर दिया है: {about}।")


# --- to-do list ---------------------------------------------------------------------

def _open_todos(ctx) -> list[dict]:
    db = ctx.core.db
    rows = db.query("SELECT id, text FROM todos WHERE done = 0 ORDER BY id")
    for row in rows:
        row["text"] = db.cipher.dec(row["text"])
    return rows


def _match_todo(ctx, item: str) -> dict:
    words = item.lower().split()
    matches = [t for t in _open_todos(ctx) if words and all(w in t["text"].lower() for w in words)]
    if not matches:
        raise ActionError(f"There is no item like {item} on the list.")
    if len(matches) > 1:
        raise ActionError("Several items match: " + "; ".join(m["text"] for m in matches[:4]))
    return matches[0]


def _prepare_todo(ctx, args: dict) -> dict:
    op = args["op"]
    if op in ("add", "done", "remove") and not args.get("item"):
        raise ActionError("Which item?")
    if op == "remove":
        # Use the exact item text, so the confirmation question shows it.
        return {"op": op, "item": _match_todo(ctx, args["item"])["text"]}
    return args


def _describe_todo(args: dict) -> str:
    op, item = args.get("op"), args.get("item", "")
    return {"add": f"add {item} to your to-do list", "done": f"mark {item} as done",
            "remove": f"delete {item} from your to-do list",
            "clear": "delete everything on your to-do list",
            "list": "read your to-do list"}.get(op, "change your to-do list")


@action("todo", GROUP,
        "The user's to-do list. op is one of: add (a new item), list (read the open items), "
        "done (mark an item as finished), remove (delete one item), clear (delete all). "
        "Removing and clearing ask the user to confirm first.",
        params={
            "op": {"type": "string", "enum": ["add", "list", "done", "remove", "clear"]},
            "item": {"type": "string", "maxLength": 200},
        },
        required=["op"],
        describe=_describe_todo,
        prepare=_prepare_todo,
        confirm=lambda a: a.get("op") in ("remove", "clear"),
        readonly=lambda a: a.get("op") == "list")
def todo(ctx, op: str, item: str | None = None) -> ActionResult:
    db = ctx.core.db
    if op == "add":
        db.execute("INSERT INTO todos (ts, text) VALUES (?, ?)", (_now(), db.cipher.enc(item)))
        return ActionResult(True, f"Added {item} to the to-do list.",
                            hi=f"{item} टू-डू लिस्ट में जोड़ दिया है।")
    if op == "list":
        items = [t["text"] for t in _open_todos(ctx)]
        return ActionResult(True, f"{len(items)} open items." if items
                            else "The to-do list is empty.", items)
    if op == "done":
        match = _match_todo(ctx, item)
        db.execute("UPDATE todos SET done = 1 WHERE id = ?", (match["id"],))
        return ActionResult(True, f"Marked {match['text']} as done.",
                            hi=f"{match['text']} को पूरा मान लिया है।")
    if op == "remove":
        match = _match_todo(ctx, item)
        db.execute("DELETE FROM todos WHERE id = ?", (match["id"],))
        return ActionResult(True, f"Deleted {match['text']} from the to-do list.",
                            hi=f"{match['text']} को लिस्ट से हटा दिया है।")
    db.execute("DELETE FROM todos")
    return ActionResult(True, "The to-do list is now empty.", hi="टू-डू लिस्ट खाली कर दी है।")


# --- daily briefing -----------------------------------------------------------------

SKY_HI = {
    "clear sky": "आसमान साफ़ है", "mostly clear": "आसमान लगभग साफ़ है",
    "partly cloudy": "कुछ बादल हैं", "cloudy": "बादल छाए हैं", "fog": "कोहरा है",
    "light drizzle": "हल्की बूंदाबांदी है", "drizzle": "बूंदाबांदी है",
    "heavy drizzle": "तेज़ बूंदाबांदी है", "light rain": "हल्की बारिश है", "rain": "बारिश है",
    "heavy rain": "तेज़ बारिश है", "rain showers": "रुक-रुक कर बारिश है",
    "heavy rain showers": "तेज़ बौछारें हैं", "thunderstorm": "आंधी-तूफ़ान है",
    "light snow": "हल्की बर्फ़ है", "snow": "बर्फ़ गिर रही है", "heavy snow": "तेज़ बर्फ़ है",
}


def _briefing_parts(ctx) -> dict:
    """Gather the four parts. A part that cannot be fetched is left out, not fatal."""
    from datetime import date

    from . import laptop, web

    core = ctx.core
    parts: dict = {"weather": None, "reminders": [], "battery": None, "headlines": []}
    city = str(core.settings.get("home_city"))
    if city:
        try:
            parts["weather"] = web.fetch_weather(city)
        except ActionError:
            pass
    today = date.today()
    parts["reminders"] = [item for item in core.scheduler.pending()
                          if item["kind"] in ("reminder", "alarm")
                          and datetime.fromtimestamp(item["due"]).date() == today]
    try:
        parts["battery"] = laptop.battery()
    except ActionError:
        pass
    try:
        parts["headlines"] = web.fetch_headlines(limit=3)
    except ActionError:
        pass
    return parts


def _briefing_english(parts: dict, city_set: bool) -> str:
    hour = datetime.now().hour
    lines = ["Good morning." if hour < 12 else "Good afternoon." if hour < 17 else "Good evening."]
    weather = parts["weather"]
    if weather:
        now, today = weather["now"], weather["days"][0]
        lines.append(f"In {weather['place'].split(',')[0]} it is {round(now['temperature_c'])} "
                     f"degrees with {now['sky']}. Today's high is {round(today['max_c'])}, and "
                     f"the chance of rain is {round(today['rain_chance_percent'] or 0)} percent.")
    elif not city_set:
        lines.append("I do not know your city yet, so there is no weather. Set a home city "
                     "in Settings.")
    else:
        lines.append("I could not get the weather.")
    reminders = parts["reminders"]
    if reminders:
        said = [f"{item['text'] or item['kind']} {describe_time(item['due']).replace('today ', '')}"
                for item in reminders[:5]]
        count = "one reminder" if len(reminders) == 1 else f"{len(reminders)} reminders"
        lines.append(f"You have {count} today: " + "; ".join(said) + ".")
    else:
        lines.append("You have no reminders today.")
    battery = parts["battery"]
    if battery:
        lines.append(f"The battery is at {battery['percent']} percent, "
                     f"{'charging' if battery['charging'] else 'not charging'}.")
    if parts["headlines"]:
        lines.append("In the news: " + " ".join(_sentence(h) for h in parts["headlines"]))
    else:
        lines.append("I could not get the news.")
    return " ".join(lines)


def _briefing_hindi(parts: dict, city_set: bool) -> str:
    lines = ["नमस्ते।"]
    weather = parts["weather"]
    if weather:
        now, today = weather["now"], weather["days"][0]
        sky = SKY_HI.get(now["sky"], "")
        lines.append(f"{weather['place'].split(',')[0]} में अभी {round(now['temperature_c'])} डिग्री है"
                     + (f" और {sky}" if sky else "") + f"। आज ज़्यादा से ज़्यादा "
                     f"{round(today['max_c'])} डिग्री रहेगा, और बारिश की संभावना "
                     f"{round(today['rain_chance_percent'] or 0)} प्रतिशत है।")
    elif not city_set:
        lines.append("मुझे आपका शहर नहीं पता, इसलिए मौसम नहीं बता सकती। Settings में शहर डाल दीजिए।")
    else:
        lines.append("मौसम की जानकारी नहीं मिल पाई।")
    reminders = parts["reminders"]
    if reminders:
        said = [f"{item['text'] or item['kind']}, {describe_time_hi(item['due']).replace('आज ', '')}"
                for item in reminders[:5]]
        lines.append(f"आज के {len(reminders)} रिमाइंडर हैं: " + "; ".join(said) + "।")
    else:
        lines.append("आज कोई रिमाइंडर नहीं है।")
    battery = parts["battery"]
    if battery:
        lines.append(f"बैटरी {battery['percent']} प्रतिशत है, "
                     f"{'चार्ज हो रही है' if battery['charging'] else 'चार्जर नहीं लगा है'}।")
    if parts["headlines"]:
        lines.append("खबरों में: " + " ".join(_sentence(h) for h in parts["headlines"]))
    else:
        lines.append("खबरें नहीं मिल पाईं।")
    return " ".join(lines)


def _sentence(headline: str) -> str:
    """A headline as one spoken sentence (the news source after the dash is dropped)."""
    text = headline.rsplit(" - ", 1)[0].strip()
    return text if text.endswith((".", "!", "?")) else text + "."


@action("daily_briefing", GROUP,
        "Give the daily briefing: the weather, today's reminders, the battery and three news "
        "headlines. Use for 'give me my briefing', 'what does my day look like' or 'aaj ka "
        "briefing do'.",
        describe=lambda a: "give your daily briefing", external=True, readonly=True)
def daily_briefing(ctx) -> ActionResult:
    parts = _briefing_parts(ctx)
    city_set = bool(ctx.core.settings.get("home_city"))
    hindi = ctx.core.reply_lang(ctx.source.device) == "hi"
    text = _briefing_hindi(parts, city_set) if hindi else _briefing_english(parts, city_set)
    # The briefing is spoken as it is. It contains headlines from the internet,
    # so it is never handed back to an AI call that could pick actions.
    return ActionResult(True, "Daily briefing given.", speak=text)
