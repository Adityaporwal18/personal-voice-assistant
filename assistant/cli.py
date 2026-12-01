"""Command line entry point.

    python -m assistant            start the app (web UI and voice)
    python -m assistant chat       type commands in the terminal
    python -m assistant doctor     check the laptop, keys and models
    python -m assistant setup      download the speech and voice models
"""

from __future__ import annotations

import argparse
import os
import sys


def chat() -> int:
    """A text chat in the terminal. Useful for testing without a microphone."""
    from .core import Core

    core = Core()
    name = core.settings.name
    print(f"{name} is ready. AI mode: {core.settings.effective_mode}. "
          "Type a command, or 'quit' to leave.\n")
    try:
        while True:
            try:
                text = input("you> ").strip()
            except EOFError:
                break
            if text.lower() in ("quit", "exit", "bye"):
                break
            if not text:
                continue
            print(f"{name.lower()}> ", end="", flush=True)
            reply = core.brain.handle(
                text,
                on_text=lambda piece: print(piece, end="", flush=True),
                on_reset=lambda: print("\n   (that service failed, trying the next one)\n"
                                       f"{name.lower()}> ", end="", flush=True),
            )
            print()
            for outcome in reply.outcomes:
                print(f"   [{outcome.status}] {outcome.action}: {outcome.message}")
            if reply.provider:
                print(f"   (answered by {reply.provider})")
    except KeyboardInterrupt:
        print()
    finally:
        core.close()
    return 0


def doctor() -> int:
    """Print what was detected and what is still missing."""
    from .config import ROOT, models_dir
    from .core import Core

    core = Core()
    hw, rec = core.hardware, core.recommended
    print("Laptop")
    print(f"  {hw.os} {hw.os_version}, {hw.cpu}, {hw.cores} cores, {hw.ram_gb} GB RAM")
    print(f"  GPU: {hw.gpu or 'none found'}")
    print(f"  Chosen sizes: speech model '{rec['stt_model']}' ({rec['stt_compute']}), "
          f"voice '{rec['tts']}'")

    print("\nAI services (mode: " + core.settings.effective_mode + ")")
    for row in core.router.status():
        state = "ready" if row["configured"] else "not set up"
        used = "" if row["in_mode"] else "  (not used in this mode)"
        print(f"  {row['label']:<18} {state}{used}")
    if not (ROOT / ".env").exists():
        print("  No .env file yet. Copy .env.example to .env and paste your keys.")

    print("\nModels folder: " + str(models_dir()))
    try:
        from .audio import models as audio_models

        for label, ready in audio_models.status().items():
            print(f"  {label:<18} {'downloaded' if ready else 'missing (run: python -m assistant setup)'}")
    except ImportError:
        pass

    print("\nSecurity")
    for key, value in core.security.status().items():
        print(f"  {key:<18} {value}")
    core.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assistant", description="Personal Voice Assistant")
    parser.add_argument("command", nargs="?", default="serve",
                        choices=["serve", "chat", "doctor", "setup"])
    parser.add_argument("--no-voice", action="store_true",
                        help="start the app without the microphone loop")
    parser.add_argument("--no-browser", action="store_true",
                        help="do not open the browser at start")
    args = parser.parse_args(argv)

    if args.command == "chat":
        return chat()
    if args.command == "doctor":
        return doctor()
    if args.command == "setup":
        from .setup import run_setup

        return run_setup()
    # One of the libraries starts a small helper process that prints a
    # harmless "leaked semaphore" warning when the app leaves. Keep it quiet.
    os.environ.setdefault("PYTHONWARNINGS", "ignore:resource_tracker:UserWarning")

    from .server.run import serve

    code = serve(voice=not args.no_voice, open_browser=not args.no_browser)
    # Everything is stopped and saved. Leave right away: the speech and voice
    # models run threads of their own, and waiting for them to unload can
    # hang for a long time.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
