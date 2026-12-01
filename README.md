# Personal Voice Assistant

A voice assistant that runs on your own laptop. You wake it with "Hey Assistant", speak in English, Hindi or Hinglish, and it answers in a natural voice. It can control the laptop, look through the camera, and be used from an Android phone.

The full plan is in `full-project.md`. This is version 1, built from section 11 of that plan.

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

The app opens in your browser at `http://localhost:8765`. Leave the terminal window open while you use the assistant.

The first time, macOS asks for permissions. Allow them for your terminal app:

| Permission | Why |
| --- | --- |
| Microphone | To hear the wake phrase and your commands |
| Camera | For "what is this?" and for face unlock |
| Screen Recording | For screenshots and "what does this error say?" |
| Automation | To close apps and move files to the Trash |

If you miss a prompt, turn the permission on in System Settings, Privacy and Security.

To start the assistant by itself every time you log in (optional):

```bash
python scripts/autostart.py on     # and "off" to undo it
```

## Talk to it

- Say **"Hey Assistant"**, wait for the short sound, then say your command.
- Or press the mic button, tap the orb, or press the Space key (push-to-talk).
- Or type a command in the box.
- To cut it off while it speaks, say **"Assistant, stop"**, press the Stop button, or press Escape.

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

It replies in the language you used. Hindi and Hinglish replies are written in Devanagari so the Hindi voice can read them.

## The five screens

| Screen | What is on it |
| --- | --- |
| Home | The orb, what you said, the reply, and what was done |
| Activity | Every command and the action taken for it, with done, blocked or failed |
| Camera | Live camera, a capture button, and the answer shown over the picture |
| Security | Voice lock, face unlock, PIN, private mode, phones, and the action log |
| Settings | Name, voices, language, wake phrase, AI provider, and on/off switches for every action |

## Security

Set these up on the **Security** screen, on the laptop itself.

1. **Voice lock.** Press "Record a sample" five times and read the sentence shown each time. After that, only your voice can give commands.
2. **Face unlock.** Press "Take a photo" three times. Your face is then checked on the camera before a file or a remembered fact is deleted.
3. **PIN.** Set a 4 to 6 digit PIN. Type it when your voice or face is not recognised (a cold, a noisy or dark room). It unlocks for 10 minutes.

What the assistant will never do:

- Make payments, or open banking, UPI or wallet apps and sites. No such function exists, and a blocklist in the code refuses them.
- Run a command the AI made up. The AI can only pick from the fixed list of actions on the Settings screen.
- Delete, cancel or close something without a spoken "yes".
- Listen before the wake phrase. The wake-phrase spotter runs on the laptop and understands only that phrase.

Everything it does or refuses is written to the action log with the time.

**Private mode** (Security screen, or say "private mode on") uses only the offline AI on the laptop. Nothing you say goes to a cloud service until you turn it off.

A voice lock can be fooled by a good recording of your voice. Treat it as a filter. The confirmation step, the face check and the PIN are what protect the risky actions.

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

## Use it from your Android phone

The laptop does all the work. The phone is a remote: it records your voice and plays the reply.

### On the same Wi-Fi

1. Start the assistant on the laptop.
2. On the laptop, open **Security**, type a name under Devices, and press **Add a phone**.
3. Scan the QR code with the phone camera and open the link.
4. The phone warns about the certificate, because the laptop made it itself. Tap **Advanced**, then **Proceed**.
5. Allow the microphone when asked. Tap the orb to talk.
6. In Chrome's menu, choose **Add to Home screen** to get an app icon.

The wake phrase is a laptop feature. On the phone, tap the orb to talk.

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

Names made of common English words work with no training (Orion, Jarvis, Zara, Friday). Names with two or three clear syllables work best. If the wake phrase cannot recognise a name, Settings says so, and "Hey Assistant" and push-to-talk keep working.

## Test it

```bash
python -m pytest                 # everything (about 40 seconds)
python -m pytest -m "not slow"   # skip the tests that load the real speech models
python scripts/live_check.py     # asks your real AI services to pick every action (needs keys)
```

There is also a text-only mode for quick tries without the microphone: `python -m assistant chat`.

The tests never touch your real files, apps or keys. `live_check.py` does call the real AI services, but it uses a pretend laptop, so no action really runs.

## If something does not work

| Problem | Try this |
| --- | --- |
| "No AI service is set up" | Paste at least one key into `.env` and restart |
| It does not hear "Hey Assistant" | Check the Microphone permission. Raise the wake sensitivity in Settings. Push-to-talk always works |
| It wakes up by itself | Lower the wake sensitivity, or pick a longer name |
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
| `assistant/audio/` | Microphone, speech to text, voice, wake phrase, the voice loop |
| `assistant/security/` | Voice lock, face unlock, PIN, phone tokens |
| `assistant/server/`, `assistant/web/` | The backend and the app |
| `data/` | Your database, notes and screenshots (encrypted where private, never committed) |
| `models/` | Downloaded AI models (never committed) |
| `DECISIONS.md` | Choices made where the plan was silent |
| `TODO.md` | What is left for you, and what was not tested on real hardware |
| `PROGRESS.md` | What was built in each step |

## Not in version 1

WhatsApp messages, the Flutter app, the EC2 relay, a trained wake word (openWakeWord), a system-wide hotkey, and laptop control on Windows or Linux. They are listed in `TODO.md`.
