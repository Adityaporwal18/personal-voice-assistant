# To do

What is left for you, what the build could not test on real hardware, and what is planned for later.

## Only you can do these

- [ ] Paste your API keys into `.env`: Claude, Gemini and Groq. One key is enough to start.
- [ ] Link the monthly API credit in Claude, under Settings, Billing.
- [ ] Start the assistant (`python -m assistant`) and allow the microphone, camera, Screen Recording and Automation when macOS asks.
- [ ] On the Security screen: record the five voice samples, take the three face photos, set a PIN.
- [ ] Set your home city in Settings (for the weather).
- [ ] Run `python scripts/live_check.py` after pasting the keys. It asks your real AI services to pick every action in Auto mode and in Free only mode.
- [ ] Speak ten test commands in English and Hinglish and note any that fail.
- [ ] Pair your Android phone from the Security screen and try it on the same Wi-Fi.
- [ ] If you want the code on GitHub: create an empty repository and push. Nothing was pushed by the build.

## Built, but not run on the real thing

These parts are tested with stand-ins, because the real thing needs your keys, your voice or your phone.

- Claude, Gemini and Groq: no keys were available, so their request and reply formats are tested against fake servers only. `scripts/live_check.py` is the real test. Expect to adjust a model name in `.env` if a provider has retired one.
- A human voice. The real microphone loop ran on this laptop with no errors, and speech to text, the voice, the wake phrase and the voice lock were tested with real models on computer-made speech. Nobody has yet spoken to it in a room.
- The laptop camera and screenshots. The picture pipeline was tested with made-up pictures, and the offline model read the text in one correctly.
- Opening and closing apps, lock screen and moving a file to the Trash are tested against a pretend laptop only, so that the build did not open, close or delete anything of yours. Battery, volume, brightness, the app list, file search and a timer were run for real on this Mac.
- The phone: pairing, the microphone in Chrome on Android, and "Add to Home screen" were not tried on a real phone. The https door answered correctly from the laptop's home-network address, and the phone-width layout was checked in a desktop browser.
- Tailscale: the steps in the README were not run (Tailscale is not installed on this laptop).
- `scripts/autostart.py` (start at login) was not run, because it writes a file outside the project folder.

## Known limits of version 1

- Speech to text is Whisper `small`. Mixed Hinglish can be misheard. If it is, set "Language you speak" to Hindi / Hinglish. On a laptop with 16 GB RAM or a GPU, run `scripts/convert_hinglish_model.py`.
- The offline model is small. In the live check on this laptop it picked the right action for 25 of 28 commands, and refused all 3 payment and raw-command requests. Its misses were replies like "I have remembered that" with no action behind them. If no action is shown under the reply on the Home screen, nothing was done. A plain action takes about 4 seconds and a question that needs information about 8 to 11 seconds.
- The stop phrase is harder to hear while the laptop speakers are playing. The Stop button and the Escape key always work.
- Laptop control works on macOS only.
- Turning phone access on or off needs a restart.
- If you move the project folder, run `python -m assistant setup` again (the voice-lock model is linked by its full path).

## Later (from the plan)

- [ ] WhatsApp message with confirmation (left out of version 1 on purpose).
- [ ] openWakeWord or Porcupine for a trained wake word.
- [ ] A system-wide push-to-talk hotkey.
- [ ] Flutter app for desktop and Android.
- [ ] EC2 relay for use when the laptop is off.
- [ ] Windows and Linux laptop control.
- [ ] Daily briefing, routines such as "study mode", intruder alert, clipboard help.
- [ ] Email, calendar, smart home, cloned voice (version 2).
