"""Measure how often each AI service picks the right action.

    python scripts/accuracy_check.py                    # all four services
    python scripts/accuracy_check.py claude ollama      # only these
    python scripts/accuracy_check.py --label after      # name the run (saved with the numbers)

It reads the 60 commands in tests/commands.yaml (20 English, 20 Hindi, 20
Hinglish), sends each one through the whole brain with ONE service at a time
(Claude, Gemini, Groq, Ollama), and prints the accuracy per service and per
language. A pretend laptop is used: the AI really chooses and the safety gate
really checks, but nothing is opened, deleted or sent.

Only the "which action?" step is asked of the AI. The wording of the spoken
reply is skipped, to save time and free-tier requests.

It needs the keys in .env, and Ollama for the offline model. The free services
have limits per minute, so the check waits and tries again when they say so.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

# A throwaway data folder, so the check never touches your real history.
os.environ["ASSISTANT_DATA_DIR"] = tempfile.mkdtemp(prefix="accuracy-")
os.environ["KEY_STORE"] = "file"

import yaml  # noqa: E402

from assistant.core import Core  # noqa: E402
from assistant.providers import ProviderError, default_providers  # noqa: E402
from pretend import PretendCamera, pretend_laptop  # noqa: E402

LANGUAGES = ["english", "hindi", "hinglish"]
WAITS = [15, 30, 60, 60, 60, 60]        # seconds to wait when a service says "too many requests"


def load_commands(only: str | None = None) -> list[dict]:
    data = yaml.safe_load((ROOT / "tests" / "commands.yaml").read_text(encoding="utf-8"))
    rows = []
    for language in LANGUAGES:
        if only and language != only:
            continue
        for item in data[language]:
            expect = item["expect"]
            rows.append({"language": language, "say": item["say"],
                         "expect": expect if isinstance(expect, list) else [expect],
                         "args": item.get("args") or {}})
    return rows


def inputs_match(wanted: dict, got: dict) -> bool:
    """Text only has to contain the wanted words. Numbers must be equal."""
    for key, value in wanted.items():
        actual = got.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if not isinstance(actual, (int, float)) or float(actual) != float(value):
                return False
        elif str(value).lower() not in str(actual or "").lower():
            return False
    return True


class Watched:
    """Wraps one AI service and notes when it could not answer at all."""

    def __init__(self, provider):
        self.provider = provider
        self.error: ProviderError | None = None
        real = provider.pick_action

        def pick_action(system, messages, tools, on_text=None):
            try:
                return real(system, messages, tools, on_text)
            except ProviderError as exc:
                self.error = exc
                raise

        provider.pick_action = pick_action


def fresh_state(core) -> None:
    """Every command starts from the same pretend world."""
    for item in core.scheduler.pending():
        core.scheduler.cancel(item["id"])
    core.scheduler.add("timer", time.time() + 600, "tea")
    for fact in core.memory.facts():
        core.memory.delete_fact(fact["id"])
    core.memory.add_fact("my city is Kanpur")
    core.memory.clear_turns()
    core.brain._pending = None
    core.router.clear_cooldowns()


def ask(core, watched: Watched, say: str):
    """Send one command. Returns (reply, error text). Waits when the service is busy."""
    for wait in [0, *WAITS]:
        if wait:
            print(f"      (the service is busy or at its limit: waiting {wait} s)", flush=True)
            time.sleep(wait)
        fresh_state(core)
        watched.error = None
        reply = core.brain.handle(say)
        if watched.error is None:
            return reply, ""
        if watched.error.kind == "auth":
            break
    return None, f"{watched.error.kind}: {watched.error}"[:160]


def check_provider(provider, commands: list[dict], pace: float) -> dict:
    core = Core(providers=[provider])
    core.settings.set("ai_mode", "auto")
    core.settings.set("home_city", "Kanpur")
    core.camera = PretendCamera()
    # Only the choice of action is measured: skip the wording of the reply.
    core.router.answer = lambda *args, **kwargs: "ok"
    core.router.describe_image = lambda *args, **kwargs: "ok"
    watched = Watched(provider)
    model = getattr(provider, "model", "") or getattr(provider, "fast_model", "")
    print(f"\n=== {provider.label} ({model}) ===", flush=True)

    rows = []
    for command in commands:
        started = time.time()
        reply, error = ask(core, watched, command["say"])
        took = time.time() - started
        if reply is None:
            rows.append({**command, "picked": "", "right": False, "inputs_right": False,
                         "asked": False, "seconds": round(took, 1), "error": error})
            print(f"  ??   {command['say'][:44]:<44} -> could not ask ({error[:60]})", flush=True)
            continue
        picked = reply.outcomes[0].action if reply.outcomes else "none"
        right = picked in command["expect"]
        used = {}
        if right and picked != "none":
            # The log is newest first: the first match belongs to this command.
            logged = [row for row in core.log.recent(8) if row["action"] == picked]
            used = logged[0]["args"] if logged else {}
        inputs_right = right and inputs_match(command["args"], used)
        rows.append({**command, "picked": picked, "right": right, "inputs_right": inputs_right,
                     "asked": True, "seconds": round(took, 1), "error": "",
                     "reply": reply.text[:120]})
        mark = "ok  " if inputs_right else "ok- " if right else "FAIL"
        print(f"  {mark} {command['say'][:44]:<44} -> {picked:<18} {took:4.1f}s"
              + ("" if right else f"   wanted {' or '.join(command['expect'])}")
              + ("   (inputs not as expected)" if right and not inputs_right else ""), flush=True)
        time.sleep(pace)
    core.close()
    return {"provider": provider.name, "model": model, "rows": rows}


def summarise(result: dict) -> dict:
    summary = {}
    for language in [*LANGUAGES, "all"]:
        rows = [r for r in result["rows"] if language in ("all", r["language"])]
        asked = [r for r in rows if r["asked"]]
        summary[language] = {
            "commands": len(rows), "asked": len(asked),
            "right": sum(r["right"] for r in asked),
            "inputs_right": sum(r["inputs_right"] for r in asked),
            "seconds": round(sum(r["seconds"] for r in asked) / len(asked), 1) if asked else 0,
        }
    return summary


def percent(part: int, whole: int) -> str:
    return f"{part}/{whole} ({round(100 * part / whole)}%)" if whole else "not run"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("providers", nargs="*", help="claude, gemini, groq, ollama (default: all)")
    parser.add_argument("--label", default="run", help="a name for this run, such as before or after")
    parser.add_argument("--language", choices=LANGUAGES, help="check one language only")
    parser.add_argument("--limit", type=int, default=0, help="only the first N commands per language")
    parser.add_argument("--pace", type=float, default=0.0, help="seconds to wait between commands")
    parser.add_argument("--out", default="", help="write the numbers to this JSON file")
    args = parser.parse_args()

    pretend_laptop()
    commands = load_commands(args.language)
    if args.limit:
        commands = [c for lang in LANGUAGES
                    for c in [c for c in commands if c["language"] == lang][:args.limit]]
    wanted = args.providers or ["claude", "gemini", "groq", "ollama"]
    results = []
    for provider in default_providers():
        if provider.name not in wanted:
            continue
        if hasattr(provider, "start_server"):
            provider.start_server()                  # the offline brain, if Ollama is installed
        if not provider.configured():
            print(f"\n=== {provider.label}: not set up, skipped ===")
            results.append({"provider": provider.name, "model": "", "rows": [], "skipped": True})
            continue
        results.append(check_provider(provider, commands, args.pace))
        if hasattr(provider, "stop_server"):
            provider.stop_server()

    print(f"\nAccuracy ({args.label}): the right action was picked")
    print(f"  {'Service':<10} {'English':<14} {'Hindi':<14} {'Hinglish':<14} {'All':<14} "
          f"{'right inputs too':<17} avg time")
    report = {"label": args.label, "when": time.strftime("%Y-%m-%d %H:%M"), "services": {}}
    for result in results:
        summary = summarise(result)
        report["services"][result["provider"]] = {
            "model": result["model"], "summary": summary,
            "wrong": [{"say": r["say"], "picked": r["picked"], "expect": r["expect"],
                       "error": r["error"]} for r in result["rows"] if not r["right"]]}
        cells = [percent(summary[lang]["right"], summary[lang]["asked"]) for lang in LANGUAGES]
        everything = summary["all"]
        missed = everything["commands"] - everything["asked"]
        print(f"  {result['provider']:<10} {cells[0]:<14} {cells[1]:<14} {cells[2]:<14} "
              f"{percent(everything['right'], everything['asked']):<14} "
              f"{percent(everything['inputs_right'], everything['asked']):<17} "
              f"{everything['seconds']} s"
              + (f"   ({missed} could not be asked)" if missed else ""))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nSaved to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
