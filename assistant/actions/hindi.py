"""What each action does, said in Hindi.

Used for the question before a risky action ("क्या मैं यह करूँ: Chrome बंद
करना?") and for the plan the assistant says before a command with several
steps. Every action in the allowlist has an entry here (a test checks that).
"""

from __future__ import annotations

from pathlib import Path

_VOLUME = {"up": "आवाज़ बढ़ाना", "down": "आवाज़ कम करना", "mute": "आवाज़ बंद करना",
           "unmute": "आवाज़ चालू करना"}
_BRIGHTNESS = {"up": "स्क्रीन की रोशनी बढ़ाना", "down": "स्क्रीन की रोशनी कम करना"}
_TODO = {
    "add": lambda item: f"{item} टू-डू लिस्ट में जोड़ना",
    "done": lambda item: f"{item} को पूरा मानना",
    "remove": lambda item: f"{item} को टू-डू लिस्ट से हटाना",
    "clear": lambda item: "पूरी टू-डू लिस्ट खाली करना",
    "list": lambda item: "टू-डू लिस्ट पढ़ना",
}
_MODES = {"auto": "Auto", "paid": "Paid only", "free": "Free only", "offline": "Offline only"}

DESCRIBE = {
    "open_app": lambda a: f"{a['app']} खोलना",
    "close_app": lambda a: f"{a['app']} बंद करना",
    "set_volume": lambda a: (f"आवाज़ {a['level']} प्रतिशत करना" if "level" in a
                             else _VOLUME.get(a.get("change", ""), "आवाज़ बदलना")),
    "set_brightness": lambda a: (f"स्क्रीन की रोशनी {a['level']} प्रतिशत करना" if "level" in a
                                 else _BRIGHTNESS.get(a.get("change", ""), "रोशनी बदलना")),
    "lock_screen": lambda a: "लैपटॉप लॉक करना",
    "take_screenshot": lambda a: "स्क्रीनशॉट लेना",
    "battery_status": lambda a: "बैटरी देखना",
    "web_search": lambda a: f"{a['query']} वेब पर खोजना",
    "open_site": lambda a: f"{a.get('_name') or a['site']} खोलना",
    "weather": lambda a: f"{a.get('city') or 'आपके शहर'} का मौसम देखना",
    "news_headlines": lambda a: (f"{a['topic']} की खबरें लाना" if a.get("topic")
                                 else "ताज़ा खबरें लाना"),
    "youtube_play": lambda a: f"YouTube पर {a['query']} चलाना",
    "find_file": lambda a: f"{a['name']} नाम की फ़ाइल ढूँढना",
    "open_folder": lambda a: f"{Path(a['folder']).name} फ़ोल्डर खोलना",
    "create_note": lambda a: f"{a['title']} नाम का नोट सेव करना",
    "delete_file": lambda a: f"{Path(a['name']).name} फ़ाइल को Trash में डालना",
    "set_reminder": lambda a: f"{a['text']} का रिमाइंडर लगाना",
    "set_alarm": lambda a: f"{a['time']} का अलार्म लगाना",
    "set_timer": lambda a: "टाइमर शुरू करना",
    "list_scheduled": lambda a: "रिमाइंडर, अलार्म और टाइमर बताना",
    "cancel_scheduled": lambda a: f"यह रद्द करना: {a['about']}",
    "todo": lambda a: _TODO.get(a.get("op", ""), _TODO["list"])(a.get("item", "")),
    "camera_describe": lambda a: "कैमरे से देखना",
    "camera_read_text": lambda a: "कैमरे से लिखा हुआ पढ़ना",
    "camera_identify": lambda a: "कैमरे से चीज़ पहचानना",
    "screen_explain": lambda a: "लैपटॉप की स्क्रीन देखना",
    "remember_fact": lambda a: f"यह याद रखना: {a['fact']}",
    "forget_fact": lambda a: f"यह बात भूलना: {a['about']}",
    "set_silent_mode": lambda a: "बोलना बंद करना" if a["on"] else "फिर से बोलना",
    "set_ai_mode": lambda a: f"{_MODES.get(a['mode'], a['mode'])} मोड लगाना",
    "set_private_mode": lambda a: "प्राइवेट मोड चालू करना" if a["on"] else "प्राइवेट मोड बंद करना",
    "run_routine": lambda a: f"{a['name']} शुरू करना",
    "daily_briefing": lambda a: "आज की जानकारी देना",
    "save_current": lambda a: "सामने खुली चीज़ को सेव करना",
    "active_window": lambda a: "देखना कि कौन सा ऐप सामने है",
    "read_clipboard": lambda a: "आपने जो कॉपी किया है उसे पढ़ना",
}


def describe(name: str, args: dict) -> str | None:
    """The action in Hindi, or None if it has no entry (or an input is missing)."""
    maker = DESCRIBE.get(name)
    if maker is None:
        return None
    try:
        return maker(args)
    except (KeyError, TypeError):
        return None
