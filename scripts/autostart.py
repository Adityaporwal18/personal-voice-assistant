"""Start the assistant by itself when you log in to the Mac (optional).

    python scripts/autostart.py on      # start at every login
    python scripts/autostart.py off     # stop doing that

"on" writes one small file to ~/Library/LaunchAgents. That is the standard
macOS way to start a program at login. The assistant then runs in the
background with no terminal window. Open http://localhost:8765 to see it.

The first time it starts this way, macOS asks again for the microphone (and
later the camera), because it is now Python itself that asks, not your
terminal.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABEL = "com.personal-voice-assistant"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def turn_on() -> int:
    python = ROOT / ".venv" / "bin" / "python"
    if not python.exists():
        print("Set up the project first (see the README): the .venv folder is missing.")
        return 1
    (ROOT / "data").mkdir(exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with open(PLIST, "wb") as handle:
        plistlib.dump({
            "Label": LABEL,
            "ProgramArguments": [str(python), "-m", "assistant", "--no-browser"],
            "WorkingDirectory": str(ROOT),
            "RunAtLoad": True,
            "StandardOutPath": str(ROOT / "data" / "assistant.log"),
            "StandardErrorPath": str(ROOT / "data" / "assistant.log"),
        }, handle)
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(PLIST)],
                   capture_output=True)
    done = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)],
                          capture_output=True, text=True)
    if done.returncode != 0:
        print("macOS did not accept it:", done.stderr.strip())
        return 1
    print("The assistant now starts when you log in. It is starting now.")
    print("Open http://localhost:8765 in your browser.")
    return 0


def turn_off() -> int:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(PLIST)],
                   capture_output=True)
    PLIST.unlink(missing_ok=True)
    print("The assistant no longer starts at login.")
    return 0


if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else ""
    if sys.platform != "darwin" or choice not in ("on", "off"):
        print(__doc__)
        sys.exit(1)
    sys.exit(turn_on() if choice == "on" else turn_off())
