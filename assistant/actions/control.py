"""Actions that control the assistant itself: memory, AI mode and private mode."""

from __future__ import annotations

from .registry import ActionError, ActionResult, action

GROUP = "Assistant"


@action("remember_fact", GROUP,
        "Remember a fact the user asks you to keep, such as 'my college is X' or 'my sister's "
        "birthday is 4 May'. Write it as one clear sentence.",
        params={"fact": {"type": "string", "maxLength": 300}},
        required=["fact"],
        describe=lambda a: f"remember that {a['fact']}",
        confirm_free=True)
def remember_fact(ctx, fact: str) -> ActionResult:
    ctx.core.memory.add_fact(fact)
    return ActionResult(True, f"Okay, I will remember that {fact}.", hi="ठीक है, याद रख लिया है।")


def _find_fact(ctx, args: dict) -> dict:
    """Find the one remembered fact that matches, so the question can show it."""
    matches = ctx.core.memory.find_facts(args["about"])
    if not matches:
        raise ActionError(f"I have nothing saved about {args['about']}.")
    if len(matches) > 1:
        listed = "; ".join(m["text"] for m in matches[:4])
        raise ActionError(f"Several saved facts match: {listed}. Say which one more exactly.")
    return {"about": matches[0]["text"]}


@action("forget_fact", GROUP,
        "Delete one remembered fact. Give a few words that appear in it. The user is asked to "
        "confirm first.",
        params={"about": {"type": "string", "maxLength": 300,
                          "description": "Words from the fact to delete"}},
        required=["about"],
        describe=lambda a: f"forget this: {a['about']}",
        prepare=_find_fact, confirm=True, sensitive=True)
def forget_fact(ctx, about: str) -> ActionResult:
    for fact in ctx.core.memory.facts():
        if fact["text"] == about:
            ctx.core.memory.delete_fact(fact["id"])
            return ActionResult(True, "Forgotten.", hi="ठीक है, वह बात हटा दी है।")
    raise ActionError("That fact is already gone.")


def _find_routine(ctx, args: dict) -> dict:
    routine = ctx.core.routines.find(args["name"])
    if routine is None:
        names = ctx.core.routines.names()
        known = ("Your routines are: " + ", ".join(names) + ".") if names else (
            "No routines are set up yet. Make one in Settings.")
        raise ActionError(f"I found no routine called {args['name']}. {known}")
    return {"name": routine["name"]}


@action("run_routine", GROUP,
        "Start one of the routines the user made in Settings, by its name. The routine names "
        "are in the context block. Use for 'start study mode' or 'study mode shuru karo'.",
        params={"name": {"type": "string", "maxLength": 40,
                         "description": "The routine's name, as in the context block"}},
        required=["name"],
        describe=lambda a: f"start the routine {a['name']}",
        prepare=_find_routine, confirm_free=True)
def run_routine(ctx, name: str) -> ActionResult:
    # The steps are run by the brain, one by one through the safety gate (see
    # Brain._run_steps), so that a step that needs a yes can stop and ask.
    routine = ctx.core.routines.find(name)
    steps = len(routine["steps"]) if routine else 0
    return ActionResult(True, f"Started the routine {name} ({steps} steps).",
                        hi=f"{name} शुरू कर दिया है।")


CLIPBOARD_CHARS = 3500


@action("read_clipboard", GROUP,
        "Get the text the user last copied, to summarise it, translate it, explain it or "
        "read it out. Use only when the user asks about 'what I copied', 'the clipboard' or "
        "'jo maine copy kiya'. Say in 'task' what to do with it.",
        params={"task": {"type": "string", "enum": ["summarise", "translate", "explain", "read"]},
                "language": {"type": "string", "maxLength": 30,
                             "description": "For translate: the language to translate into"}},
        required=["task"],
        describe=lambda a: f"{a.get('task', 'read')} what you copied",
        external=True, readonly=True)
def read_clipboard(ctx, task: str, language: str | None = None) -> ActionResult:
    from . import laptop

    if not ctx.source.local:
        raise ActionError("The clipboard is the laptop's. Ask from the laptop itself.")
    text = laptop.clipboard_text().strip()
    if not text:
        raise ActionError("Nothing is copied right now, or it is not text.")
    cut = len(text) > CLIPBOARD_CHARS
    todo = {"summarise": "Summarise this text in a few spoken sentences.",
            "translate": f"Translate this text into {language or 'Hindi'}.",
            "explain": "Explain this text simply.",
            "read": "Read this text out as it is."}[task]
    data = {"what_to_do": todo, "copied_text": text[:CLIPBOARD_CHARS],
            "note": "Only the first part is here, the copied text is longer." if cut else ""}
    return ActionResult(True, f"Read {len(text)} characters from the clipboard.", data)


def publish_settings(core) -> None:
    """Tell the app that something shown on the Home screen has changed."""
    core.events.publish("settings", name=core.settings.name,
                        mode=core.settings.effective_mode,
                        look={"light": bool(core.settings.get("light_theme")),
                              "calm": bool(core.settings.get("reduce_motion")),
                              "sounds": bool(core.settings.get("ui_sounds"))},
                        character=core.settings.character(),
                        silent=bool(core.settings.get("silent_mode")),
                        mic_muted=bool(core.settings.get("mic_muted")))


@action("set_silent_mode", GROUP,
        "Turn the assistant's voice off or on. With silent mode on, replies are shown as text "
        "and not spoken. Use for 'don't talk', 'silent mode', 'mat bolo' (on) and for 'you "
        "can talk', 'bolo' (off).",
        params={"on": {"type": "boolean", "description": "true = stop speaking, false = speak again"}},
        required=["on"],
        describe=lambda a: "stop speaking and answer in text only" if a["on"] else "speak again")
def set_silent_mode(ctx, on: bool) -> ActionResult:
    ctx.core.settings.set("silent_mode", bool(on))
    publish_settings(ctx.core)
    return ActionResult(True, "Silent mode is on. Replies are text only." if on
                        else "Silent mode is off. Replies are spoken again.",
                        hi="साइलेंट मोड चालू है। जवाब सिर्फ़ लिखकर मिलेंगे।" if on
                        else "साइलेंट मोड बंद है। अब मैं फिर से बोलूँगी।")


MODE_NAMES = {"auto": "Auto", "paid": "Paid only", "free": "Free only", "offline": "Offline only"}


@action("set_ai_mode", GROUP,
        "Switch which AI services are used. auto: paid first with free backups. paid: paid "
        "only. free: free services only. offline: only the model on this laptop. Use this "
        "when the user says things like 'switch to free mode' or 'switch to offline mode'.",
        params={"mode": {"type": "string", "enum": ["auto", "paid", "free", "offline"]}},
        required=["mode"],
        describe=lambda a: f"switch to {MODE_NAMES.get(a['mode'], a['mode'])} mode")
def set_ai_mode(ctx, mode: str) -> ActionResult:
    ctx.core.settings.set("ai_mode", mode)
    ctx.core.router.clear_cooldowns()
    publish_settings(ctx.core)
    return ActionResult(True, f"AI mode is now {MODE_NAMES[mode]}. It stays until you change it.",
                        hi=f"AI मोड अब {MODE_NAMES[mode]} है। जब तक आप बदलेंगे नहीं, यही रहेगा।")


@action("set_private_mode", GROUP,
        "Turn private mode on or off. In private mode only the offline AI on this laptop is "
        "used and nothing is sent to a cloud service.",
        params={"on": {"type": "boolean"}},
        required=["on"],
        describe=lambda a: f"turn private mode {'on' if a['on'] else 'off'}")
def set_private_mode(ctx, on: bool) -> ActionResult:
    ctx.core.settings.set("private_mode", bool(on))
    ctx.core.router.clear_cooldowns()
    publish_settings(ctx.core)
    state = "on. Only the offline AI is used now" if on else "off"
    return ActionResult(True, f"Private mode is {state}.",
                        hi="प्राइवेट मोड चालू है। अब सिर्फ़ लैपटॉप वाला AI इस्तेमाल होगा।" if on
                        else "प्राइवेट मोड बंद है।")
