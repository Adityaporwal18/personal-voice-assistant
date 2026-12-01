#!/bin/bash
# Double-click this file to start the assistant.
#
# It opens a Terminal window, starts the assistant, and opens the app in your
# browser. To stop the assistant: press the Quit button in Settings, press
# Control+C in this window, or just close this window.

# Go to the folder this file is in (the project folder), wherever it was moved.
cd "$(dirname "$0")" || exit 1

if [ ! -f ".venv/bin/activate" ]; then
    echo "The assistant is not set up yet."
    echo "Open the README.md file and follow \"Set up (once)\", then double-click this file again."
    echo
    read -n 1 -s -r -p "Press any key to close this window."
    exit 1
fi

# The port the app uses (8765 unless .env says otherwise).
PORT=$(grep -E '^ASSISTANT_PORT=[0-9]+' .env 2>/dev/null | head -1 | cut -d= -f2)
PORT=${PORT:-8765}

# Already running? Then just show the app instead of starting a second one.
if [ $# -eq 0 ] && curl -s -o /dev/null --max-time 1 "http://localhost:$PORT/"; then
    echo "The assistant is already running. Opening the app."
    open "http://localhost:$PORT"
    exit 0
fi

source .venv/bin/activate
python -m assistant "$@"

echo
echo "The assistant has stopped. You can close this window."
