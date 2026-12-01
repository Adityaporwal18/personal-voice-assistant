# To do

What is left for you, what could not be tested on the real thing, and what is planned for later.

## Only you can do these

- [ ] Start the assistant (`python -m assistant`) and allow the microphone, camera, Screen Recording, Automation and Accessibility when macOS asks. One Automation prompt ("control System Events") may already be on your screen: it came from a test of reading the window title.
- [ ] On the Security screen: record the five voice samples, take the three face photos, set a PIN. Later, add more voice samples from other places in the room.
- [ ] In Settings, under Wake phrase, press "Train my wake word" and say the wake phrase ten times.
- [ ] Set your home city in Settings (for the weather and the briefing).
- [ ] Speak ten test commands in English and Hinglish and note any that fail. Check the Activity screen: it shows what was heard, by which speech engine, and how long each step took.
- [ ] Try these with your own voice, because they could only be tested with computer-made speech:
  - Ask for something long ("tell me about the solar system") and listen to the whole reply. It should not pause between sentences, cut itself off or beep. The Activity screen marks a reply in which the voice paused for more than 0.3 seconds.
  - Talk over a reply. It should stop and listen. Try it at your normal speaker volume and at full volume.
  - Say "stop", "chup", "bas" while it talks.
  - Pause for a second in the middle of a command. It should wait.
  - Press Control+Option+M. The Home screen should show "Microphone muted".
- [ ] Run the Groq part of the accuracy check on another day: `python scripts/accuracy_check.py groq --label after`. Groq's free plan allows 200,000 tokens a day and the earlier runs used them up.
- [ ] Pair your Android phone from the Security screen and try it on the same Wi-Fi. Tap "Start talking" once, ask something, and ask a second thing after the answer without tapping. Then try: speak over an answer, say "stop" over an answer, switch to another app and come back, and lock the phone during an answer.
- [ ] If you want the code on GitHub: create an empty repository and push. Nothing was pushed.

## Built, but not run on the real thing

- The new design on a real phone. It was checked at phone width in desktop Chrome, on this laptop's graphics chip. Whether the sphere stays at 60 frames a second on your phone, and how many points it settles on, shows in Settings, Look, on the phone itself. The soft sounds were not listened to (the test page was muted).

- A human voice. Barge-in, stop words, the waiting times, the wake word and the voice lock were tested with the real microphone, speakers and models, but with computer-made speech. A second voice played from the same speakers at full volume stopped a reply after about 1.3 to 1.6 seconds, and one short word alone did not. A person at the laptop should do better, but that is not measured.
- "Train my wake word", "Test wake word", "Add a sample" and "Test my voice" need you to speak. Their logic is tested with stand-ins.
- The mute hotkey: macOS accepted Control+Option+M for the helper program. Pressing it was not tried (nothing here can press keys).
- The window title and "save this": both need the Accessibility permission, which only you can give. The app in front and the clipboard were read for real.
- The laptop camera: face unlock, intruder photos and the Camera health test were not run on the real camera, so that no picture of the room was taken while you were not expecting it. They are tested with made-up pictures.
- Opening and closing apps, lock screen and moving a file to the Trash are still tested against a pretend laptop only. In the real app run, the battery, a real weather and news briefing, a real timer and a routine were used.
- The phone: pairing, the microphone in Chrome on Android and "Add to Home screen" were not tried on a real phone. The conversation mode was run in desktop Chrome with a pretend microphone (sound files). What only a real phone can show: whether Chrome on Android removes the phone's own voice well enough that a reply does not interrupt itself (if it does interrupt itself, it carries on after two seconds, and you can switch "Stop talking when I start to speak" off), whether the microphone survives a phone call or a switch to another app, whether the screen really stays on, and how it sounds over mobile data or Tailscale.
- Tailscale and `scripts/autostart.py` were not run.

## Known limits

- Speed. From your last word to the first sound: about 2 seconds with Claude, about 3 seconds in Free only mode, about 5 seconds offline. 1.5 seconds of that is the pause that ends a command. Claude's first answer after some minutes of quiet takes about a second longer.
- The offline model needs about 25 seconds to read its instructions once after start (only in Offline only or private mode). The app can be used meanwhile, but the first offline answer waits for it.
- Groq's free plan: 200,000 tokens a day is about 45 commands, and 8,000 tokens a minute is one command every 30 seconds. It is a backup, not a main brain.
- Gemini's newest free model was "overloaded" for the whole evening of this run. The app then uses the backup model, which answered in 1 to 1.4 seconds.
- The local speech model (Whisper small) is clearly weaker on Hindi than Groq's. In private or offline mode, set "Language you speak" to Hindi / Hinglish if Hinglish is misheard.
- A sentence with "and then" may give only its first action: the AI sometimes waits for the first result before it picks the second. The small offline model usually picks one action per sentence.
- Barge-in needs the echo canceller. For the first seconds after start, and now and then later, it lets a little of the assistant's own voice through. So interrupting needs about 0.4 seconds of clear speech. A short stop word is checked separately and takes about a second to act. If a reply is ever cut for nothing, it carries on by itself after about two seconds.
- A video or other people talking in the room: voices much quieter than yours are ignored once the assistant knows how loud you are. A voice as loud as yours can still keep a recording going, up to 30 seconds.
- Follow-up listening (6 seconds after a reply) hears anything you say in that time as a command. Set it to "off" in Settings if you often talk to other people right after a reply.
- A wake name the wake model does not know works only after "Hey", "Hi" or "Okay", and a little slower.
- Laptop control works on macOS only. Turning phone access or the mute hotkey on or off needs a restart.
- If you move the project folder, run `python -m assistant setup` again.

## Later (from the plan)

- [ ] WhatsApp message with confirmation (left out of version 1 on purpose).
- [ ] openWakeWord or Porcupine for a trained wake word model.
- [ ] A system-wide push-to-talk hotkey (the mute hotkey exists).
- [ ] Ask the AI again after the first action of an "and then" sentence, so the later steps are not lost.
- [ ] A shorter tool list for Groq, to fit more commands into its free limits.
- [ ] Flutter app for desktop and Android.
- [ ] EC2 relay for use when the laptop is off.
- [ ] Windows and Linux laptop control.
- [ ] Email, calendar, smart home, cloned voice (version 2).
