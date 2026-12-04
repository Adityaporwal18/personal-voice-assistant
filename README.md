# Personal Voice Assistant

A voice assistant that runs on your own laptop. You wake it with "Hey Assistant", speak in English, Hindi or Hinglish, and it answers in a natural voice. It can control the laptop, look through the camera, and be used from an Android phone.

The full plan is in `full-project.md`. This is version 1, built from section 11 of that plan, plus one improvement run (fixes, accuracy and advanced features). `PROGRESS.md` lists what was built and measured, and `DECISIONS.md` explains the choices.

## What you need

- A Mac (version 1 controls the laptop on macOS only).
- Python 3.11 or newer.
- About 2 GB of free disk space for the speech models, and 3 GB more for the offline brain.
- Optional: [Ollama](https://ollama.com), for answers with no internet.

## Set up (once)

Run these in a terminal, inside the project folder.

1. Make a private Python environment and install the packages.

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

   If a newer package version causes trouble, `requirements.lock.txt` lists the exact versions this was built and tested with.

2. Add your keys. Open the file `.env` (it is a copy of `.env.example`) and paste each key after its `=` sign.

   | Key | Where to get it | Needed for |
   | --- | --- | --- |
   | `ANTHROPIC_API_KEY` | [Claude Console](https://platform.claude.com/), API keys | Main brain (paid by your plan's monthly credit) |
   | `GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com/apikey) | First free backup |
   | `GROQ_API_KEY` | [Groq Console](https://console.groq.com/keys) | Second free backup |

   One key is enough to start. Also link the monthly API credit once in Claude, under Settings, Billing.

3. Download the models that run on the laptop.

   ```bash
   python -m assistant setup
   ```

4. Check that everything is ready.

   ```bash
   python -m assistant doctor
   ```

## Start it

```bash
source .venv/bin/activate
python -m assistant
```

Or simply **double-click the file `Start Assistant.command`** in the project folder. It does the same thing. To keep it handy, drag it to the Dock (the right side, next to the Trash), or right-click it and choose "Make Alias", then move the alias to the Desktop. Double-clicking it again while the assistant is running just opens the app.

The app opens in your browser at `http://localhost:8765`. Leave the terminal window open while you use the assistant. Closing that window stops the assistant.

The first time, macOS asks for permissions. Allow them for your terminal app:

| Permission | Why |
| --- | --- |
| Microphone | To hear the wake phrase and your commands |
| Camera | For "what is this?" and for face unlock |
| Screen Recording | For screenshots and "what does this error say?" |
| Automation | To close apps and move files to the Trash |
| Accessibility | For "save this" (it presses Command+S) and to read the title of the window in front |

If you miss a prompt, turn the permission on in System Settings, Privacy and Security.

To start the assistant by itself every time you log in (optional):

```bash
python scripts/autostart.py on     # and "off" to undo it
```

## Talk to it

- Say **"Hey Assistant"** (or "Hi Assistant", "Okay Assistant", or just "Assistant"), then say your command. You can also say both in one breath.
- It waits 8 seconds for you to start, and a pause of 1.5 seconds ends the command. A short pause to think does not cut you off.
- After its reply it keeps listening for 6 seconds, so a follow-up needs no wake phrase.
- Or press the mic button, tap the desk lamp, or press the Space key or L (push-to-talk).
- Say **"clear"** to take the answer cards off the Home screen.
- Or type a command in the box.
- To cut it off while it speaks, just **start talking**. You can also say "stop", "quiet", "chup", "bas" or "ruk jao", press the Stop button, or press Escape.
- **Silent mode:** say "don't talk", "silent mode" or "mat bolo" and it answers in text only, until you say "you can talk" or "bolo".
- **Mute the microphone** from anywhere with **Control+Option+M**. A badge on the Home screen shows it. While muted, nothing is heard, not even the wake phrase.
- If it misheard you, say **"no, I meant ..."**. It does that instead, and remembers the correction for next time.

All the waiting times, and the switches for these features, are in Settings.

Some things to try:

| Say | What happens |
| --- | --- |
| "Hey Assistant, Chrome khol do" | Opens Chrome |
| "Volume 30 percent kar do" | Sets the volume |
| "Aaj ka weather kya hai?" | Tells the weather (set your home city in Settings first) |
| "Mera resume dhundho" | Finds files with "resume" in the name |
| "Remind me at 6 to call mom" | Sets a reminder |
| "Set a timer for 10 minutes" | Starts a timer |
| "Add milk to my to-do list" | Adds a to-do item |
| "Yeh kya hai?" (hold something up) | Looks through the camera and tells you |
| "Yeh error kya bol raha hai?" | Reads your screen and explains the error |
| "Remember that my college is IIT Kanpur" | Saves a fact for later |
| "Switch to free mode" | Stops using the paid service |
| "Close Chrome" | Asks "yes or no" first, then closes it |
| "Close this" / "Save this" | Works on the app you are looking at (closing asks first) |
| "Open Chrome, search for the weather and take a screenshot" | Says the plan in one line, then does up to three things in order |
| "Summarise what I copied" / "Translate what I copied to Hindi" | Reads the clipboard, only when you ask |
| "Give me my briefing" | Weather, today's reminders, battery and three headlines |
| "Start study mode" | Runs a routine you made in Settings |

It replies in the language you used. Hindi and Hinglish replies are written in Devanagari so the Hindi voice can read them.

## The five screens

| Screen | What is on it |
| --- | --- |
| Home | The study: a drawn room with the assistant at the desk. A pinboard with your reminders, routines, what was done today and what was refused. What you said and the reply in large text on the desk front. Answers (weather, timer, lists, battery, web results, camera) as papers the person holds up |
| Activity | The desk from above: every command is a sheet of paper with a Done, Refused or Failed stamp and the action taken for it. Also which speech engine heard it and how long each step took |
| Camera | The camera's viewfinder around the live picture, a capture button, the answer on a paper slip under it, and an English / Hindi / Auto switch for the answer |
| Security | A wall of lockers: voice lock (with the match score), face unlock, PIN, private mode, intruder alerts, phones, and the action log |
| Settings | The open desk drawer, one folder for each section: name, the look, the character, voices, language, speech to text, microphone, wake phrase (train and test it), listening times, AI provider, health, routines, and on/off switches for every action |

## The look

The app is one drawn room, "The Study". The design came from the mockup in `docs/design/Study.dc.html`.

![The study in the day](docs/screenshots/home-day.png)

**The person at the desk is the assistant.** What it is doing shows in the pose:

| It is | You see |
| --- | --- |
| Idle | Works quietly, moves the head a little, blinks |
| Listening | Looks up at you, the lamp is on, the headset microphone lights up |
| Thinking | Looks down and types |
| Speaking | The mouth moves with the voice, a speech bubble shows the reply, the radio shows sound waves |
| Refusing | Shakes the head, the lamp turns red for two seconds, the bubble says why |
| Silent mode | A finger on the lips, and a "mute" tag on the radio |
| A problem, or no internet | Looks puzzled, and the bubble says what is wrong in plain words |

**The things in the room are the app.** Each is a real button with a label and a key:

| Thing | It does | Key |
| --- | --- | --- |
| Desk lamp | Starts or stops listening | L or Space |
| Radio | Silent mode on or off | R |
| Paper stack | Opens Activity | A |
| Camera on the shelf | Opens Camera | C |
| Padlock (closed when the voice lock is on) | Opens Security | K |
| Desk drawer | Opens Settings | D |
| Pinboard | Up to six notes, newest first. Tap a note to read it | |
| "Back to the study" on the other screens | Goes back to the room | H |

**The window follows the clock:** morning from 5 (low sun, birds), day from 10 (high sun, a slow cloud), sunset from 16 (orange sky, the sun at the hills), night from 19 (moon and stars, a stronger lamp). The wall colour changes with it, and one time of day blends slowly into the next. The wall clock shows the real time. After you ask for the weather of your home city, rain, snow, fog or clouds show in the window for three hours.

**Settings, Look:** a light room or a dark room, keep the room at one time of day, **Reduce motion** (nothing moves by itself; the person still changes pose; also used when your system asks for less motion), and soft sounds for wake, done and error.

**Settings, Customize character:** outfit (sweater, T-shirt, collared shirt, hoodie) and its colour, skin tone, hair (short, long, bun, curly, none) and its colour, face shape (round, oval, square), glasses, beard and cap. The choice is saved on the laptop and shown on every screen and on your phones. The page `characters.html` (linked from that panel) draws every combination and checks each one.

<img src="docs/screenshots/character-1.png" alt="A character with a blue hoodie, curly hair and glasses" width="24%"> <img src="docs/screenshots/character-2.png" alt="A character with a collared shirt, no hair and a beard" width="24%"> <img src="docs/screenshots/character-3.png" alt="A character with a green T-shirt, long hair and a cap" width="24%"> <img src="docs/screenshots/character-4.png" alt="A character with a berry sweater, a grey bun and glasses" width="24%">

**On a phone** the room is the person at the desk with the lamp and the window, the pinboard is a row of notes that scrolls sideways, and the other things are in the bar at the bottom.

<img src="docs/screenshots/phone-home.png" alt="The study on a phone" width="300">

More pictures are in `docs/screenshots/`: the four times of day (`home-*.png`), every state of the person (`state-*.png`), four characters, the other screens (`screen-*.png`) and the phone. They were taken with a pretend AI, so the answers in them are examples.

## Security

Set these up on the **Security** screen, on the laptop itself.

1. **Voice lock.** Press "Record a sample" five times and read the sentence shown each time. After that, only your voice can give commands. Later you can add up to 15 samples with "Add a sample" (from across the room, with a fan on), see the match score of the last check, try "Test my voice", and move the score needed to pass. Three failed checks in a row switch voice commands off until you type the PIN.
2. **Face unlock.** Press "Take a photo" three times. Your face is then checked on the camera before a file or a remembered fact is deleted.
3. **PIN.** Set a 4 to 6 digit PIN. Type it when your voice or face is not recognised (a cold, a noisy or dark room). It unlocks for 10 minutes.

What the assistant will never do:

- Make payments, or open banking, UPI or wallet apps and sites. No such function exists, and a blocklist in the code refuses them.
- Run a command the AI made up. The AI can only pick from the fixed list of actions on the Settings screen.
- Delete, cancel or close something without a spoken "yes".
- Listen before the wake phrase. The wake-phrase spotter runs on the laptop and understands only that phrase.

Everything it does or refuses is written to the action log with the time.

**Intruder alerts.** When a voice or a face that is not yours tries a command, the sound and a photo from the laptop camera are kept, encrypted, on the laptop. They are shown on the Security screen of the laptop and of your paired phones, and never sent anywhere.

**Private mode** (Security screen, or say "private mode on") uses only the offline AI on the laptop. Nothing you say goes to a cloud service until you turn it off.

A voice lock can be fooled by a good recording of your voice. Treat it as a filter. The confirmation step, the face check and the PIN are what protect the risky actions.

## What leaves the laptop

| What | Where it goes | How to stop it |
| --- | --- | --- |
| The text of your command, the name of the app in front, and the facts you asked it to remember | The AI service that answers (Claude, Gemini or Groq) | Private mode, or Offline only mode. The app name alone: a switch in Settings |
| The sound of your command | Groq's hosted Whisper, for better speech to text, in Auto and Free only mode | The "Use Groq's Whisper" switch in Settings, private mode, Offline only or Paid only mode |
| A photo, when you ask about the camera or the screen | The AI service that can see | Private mode or Offline only mode |
| What you copied | The AI service, only when you ask about what you copied | Do not ask |

The wake phrase, the live transcript while you speak, the voice lock, face unlock, intruder alerts, the action log and all settings stay on the laptop.

## Speed

The assistant has to wait for 1.5 seconds of silence before it knows you have finished. It uses that time: after 0.3 seconds of silence it already starts the voice check, speech to text and the AI's choice, and throws the work away if you go on talking. Nothing is done on the laptop until the recording has really ended.

Measured on this laptop, from your last word to the first sound of the reply (this includes the 1.5 second pause): about 2 seconds with Claude, about 3 seconds in Free only mode, about 5 seconds offline. `python scripts/speed_check.py` measures it again without using the speakers.

## Routines

In Settings, under Routines, give a routine a name and add steps (each step is one action with its inputs). Then say "start" and the name. Each step is checked like any other command, and a step that closes or deletes something still asks first.

## Which AI answers

Choose a mode in Settings, or say "switch to free mode" or "switch to offline mode".

| Mode | Uses | Cost |
| --- | --- | --- |
| Auto | Claude first. If it fails, Gemini, then Groq, then the offline model | Your Claude plan's monthly credit |
| Paid only | Claude only | Your Claude plan's monthly credit |
| Free only | Gemini, then Groq, then the offline model. Claude is never called | Nothing |
| Offline only | The offline model on the laptop | Nothing, and no internet |

The offline model is small. It is slower (a few seconds per reply on an 8 GB laptop) and picks the wrong action more often than the cloud services. It is the safety net for when there is no internet, and the brain for private mode.

The Home screen shows which service answered. Free models pick the wrong action more often, so in that case the assistant reads more actions back and waits for "yes" (lock screen, notes, reminders, alarms, remembering a fact).

Providers retire models often. If a service stops answering, check its model name in `.env`.

### When your Claude plan ends

The assistant keeps working. In Auto mode a failing Claude is skipped and Gemini answers. It is still better to switch to **Free only** (in Settings, or say "switch to free mode"), so Claude is not tried at all. Do not choose Paid only: that mode has only Claude.

What to expect, measured on 2 December 2026 with Claude switched off:

- **Gemini** is the main free brain. When it has room it is fast: 24 commands in a row in 31 seconds, all correct, and a spoken command got its first sound about 2.3 seconds after the last word. At busy hours it answers "high demand" for minutes at a time (seen in the evening). The next two then take over, and replies are slower.
- **Groq** is a small backup. Its free limit (8,000 tokens a minute) is enough for about two commands a minute.
- **The offline model** answers when both are busy or there is no internet: usually the right action, but 4 to 11 seconds per reply, and about 30 seconds for the first one.
- **Speech to text and the voice** never used Claude.

## Use it from your Android phone

The laptop does all the work. The phone is a remote: it records your voice and plays the reply.

### On the same Wi-Fi

1. Start the assistant on the laptop.
2. On the laptop, open **Security**, type a name under Devices, and press **Add a phone**.
3. Scan the QR code with the phone camera and open the link.
4. The phone warns about the certificate, because the laptop made it itself. Tap **Advanced**, then **Proceed**.
5. Allow the microphone when asked. Tap **Start talking** once.
6. In Chrome's menu, choose **Add to Home screen** to get an app icon.

The wake phrase is a laptop feature. On the phone, one tap on **Start talking** starts a conversation. The microphone then stays open: ask, listen to the answer, and ask again without tapping. You can speak over an answer to interrupt it, or say "stop". The conversation ends when you say nothing for a few seconds after an answer, or when you tap **End conversation**. The waiting times are the ones under Listening in Settings. The screen stays on during a conversation.

The QR code is shown once and holds a secret token for that phone. To remove a phone, press **Remove** next to it on the Security screen.

### From anywhere, with Tailscale

[Tailscale](https://tailscale.com) is free for personal use and connects your own devices wherever they are. The laptop must be on.

1. Install Tailscale on the laptop and on the phone, and sign in to the same account on both.
2. Start the assistant. The terminal now shows a second phone link that starts with `https://100.`.
3. Pair the phone as above. On the phone, open the link whose address starts with `100.`.

To get rid of the certificate warning, let Tailscale give the laptop a real certificate:

1. In the Tailscale admin console, turn on MagicDNS and HTTPS certificates.
2. On the laptop, run `tailscale serve --bg 8765` (check `tailscale serve --help` if your version differs).
3. Put the laptop's Tailscale name in `.env`, for example `ASSISTANT_PHONE_URL=https://my-laptop.tail1234.ts.net`, and restart the assistant. New pairing codes then use that address.

The server only answers your own devices: addresses on your home network or on Tailscale, and only with a valid token. It does not answer the open internet.

## Rename the assistant

Open **Settings**, type a new name, and press Save. Three things change: the wake phrase becomes "Hey" plus the new name, the assistant introduces itself with that name, and the app title changes.

Names made of common English words work with no training (Orion, Jarvis, Zara, Friday). Names with two or three clear syllables work best.

If the wake model does not know a name, Settings says so. The name then still works after "Hey", "Hi" or "Okay", because the speech model checks it, but a little slower, and the name alone will not wake it. You can type how the name sounds in common English words to make it faster.

In Settings, "Train my wake word" records you saying the wake phrase ten times and sets the level from that. "Test wake word" shows for 20 seconds what the listener hears and what it would do. The sensitivity slider trades speed against false wake-ups: at the low end every wake-up is checked a second time.

## Test it

`python scripts/long_reply_check.py long` plays a reply of over a minute through the real voice model and speaker code, almost silently, with a pretend microphone, and reports any break in the voice, any beep and any false interruption. `python scripts/long_reply_check.py chat` does the same for a chat of 10 turns.

```bash
python -m pytest                 # everything (about 40 seconds)
python -m pytest -m "not slow"   # skip the tests that load the real speech models
python scripts/live_check.py     # asks your real AI services to pick every action (needs keys)
python scripts/accuracy_check.py # 60 commands in English, Hindi and Hinglish, per AI service
python scripts/speed_check.py    # time from your last word to the first sound, per AI mode
```

`accuracy_check.py` needs about 260,000 tokens from each service. Groq's free plan gives 200,000 a day, so run Groq on its own day: `python scripts/accuracy_check.py groq`.

There is also a text-only mode for quick tries without the microphone: `python -m assistant chat`.

The tests never touch your real files, apps or keys. `live_check.py` does call the real AI services, but it uses a pretend laptop, so no action really runs.

## If something does not work

| Problem | Try this |
| --- | --- |
| "No AI service is set up" | Paste at least one key into `.env` and restart |
| It does not hear "Hey Assistant" | Look at the Health panel in Settings and press "Test" for the microphone. Check that the microphone is not muted (Control+Option+M). Use "Test wake word" to see what it hears, and "Train my wake word". Push-to-talk always works |
| It wakes up by itself | Lower the wake sensitivity, or pick a longer name. Settings shows how often this happened |
| It stops talking by itself | It heard something it took for you. Lower the speaker volume a little, or switch off "Stop talking when I start to speak" |
| A recording does not end while a video is playing | Speak a little closer to the laptop: voices much quieter than yours are ignored |
| Control+C does not stop it | One press stops it within 3 seconds. A second press stops it at once. There is also a Quit button in Settings, and closing the Terminal window stops it too |
| The page is still open after I stopped it | The page is a browser tab, so the assistant cannot close it. It shows "Not running" a few seconds after the assistant stops, and connects again by itself when you start it. Close the tab if you do not need it |
| Gemini says "high demand" | The app switches to a second Gemini model by itself for ten minutes. You can set both in `.env` (`GEMINI_MODEL`, `GEMINI_BACKUP_MODEL`) |
| Hinglish is misheard | Set "Language you speak" to Hindi / Hinglish in Settings. Add names and apps it gets wrong under "Words it should know". The transcript on the Home screen shows what it heard |
| Your own voice is refused | Lower "Strictness" on the Security screen, or record the samples again in the room you normally use |
| Replies are slow | Make sure the mode is Auto. The first reply after start is slower while the models load |
| The offline brain is missing | Install Ollama, then run `python -m assistant setup` again |
| The phone cannot connect | Check that phone access is on in Settings and that both devices are on the same Wi-Fi |
| A model is "not ready" after moving the project folder | Run `python -m assistant setup` again |

`python -m assistant doctor` prints what is ready and what is missing.

## Where things are

| Path | What it holds |
| --- | --- |
| `assistant/providers/` | One file per AI service, and the router with the fallback |
| `assistant/actions/` | The allowed actions. `laptop.py` is the only file that talks to macOS |
| `assistant/safety.py`, `blocklist.py` | The gate every action passes, and the payment blocklist |
| `assistant/brain.py` | Turns one command into a reply and actions |
| `assistant/understand.py` | Expected words, name repair, and corrections you taught |
| `assistant/routines.py`, `screen_context.py`, `health.py`, `hotkey.py` | Routines, the app in front, the health checks, the mute hotkey |
| `assistant/audio/` | Microphone, cleaning (echo, noise, gain), voice detector, speech to text, voice, wake phrase, the voice loop |
| `assistant/security/` | Voice lock, face unlock, PIN, phone tokens, intruder alerts |
| `tests/commands.yaml` | The 60 commands of the accuracy check |
| `assistant/server/`, `assistant/web/` | The backend and the app |
| `data/` | Your database, notes and screenshots (encrypted where private, never committed) |
| `models/` | Downloaded AI models (never committed) |
| `DECISIONS.md` | Choices made where the plan was silent |
| `TODO.md` | What is left for you, and what was not tested on real hardware |
| `PROGRESS.md` | What was built in each step |

## Not in version 1

WhatsApp messages, the Flutter app, the EC2 relay, a trained wake word (openWakeWord), a system-wide push-to-talk hotkey, and laptop control on Windows or Linux. They are listed in `TODO.md`.

## Licence

MIT. You may use, copy and change this code, as long as the licence text in `LICENSE` stays with it. The speech models and packages it downloads keep their own licences.
