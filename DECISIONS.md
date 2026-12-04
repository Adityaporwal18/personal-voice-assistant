# Decisions

One line for each choice the plan left open. The plan is `full-project.md`; section 11 of it is the build brief.

## Laptop

- Detected hardware: Apple M1, 8 GB RAM, macOS 26.4, Python 3.14. This is the "8 GB, no GPU" case of the plan, so the speech model is Whisper `small` (int8) and the voice is Kokoro.
- Laptop control actions (apps, volume, brightness, lock, screenshot) are written for macOS only, because that is the detected system. On another system they answer "not supported yet".
- Everything the build installs stays inside the project folder: Python packages in `.venv/`, AI models in `models/`, data in `data/`.

## Providers

- Claude models: `claude-haiku-5-5` for commands and short replies, `claude-sonnet-5-5` for photos and hard questions.
- The fast model decides what is "hard": it has one extra tool, `think_harder`, that hands the question to the smart model. It is handled inside the Claude provider and is not a laptop action.
- Requests to the smart model turn on Anthropic's server-side fallback (`fallbacks: "default"`), so a safety decline is retried on another Claude model inside the same call.
- Gemini and Groq are called through their OpenAI-compatible endpoints with plain HTTP, so both share one small file and need no extra SDK.
- Default free models (checked on 1 Dec 2026): Gemini `gemini-3.8-flash`, Groq `openai/gpt-oss-120b`. Groq has no default vision model, so it is skipped for camera questions unless `GROQ_VISION_MODEL` is set.
- After a provider fails it rests for a short time (20 seconds to 10 minutes, by error type), so later commands do not wait on it again.
- The app starts its own Ollama server when none is running and keeps its models in `models/ollama`.
- Model names are in `.env`, because providers retire models often.

## Storage

- "Encrypted SQLite" is done by encrypting each private column (transcripts, memory, action log, voice print, face data) with one key. A fully encrypted database file needs SQLCipher, which needs a native build.
- The storage key lives in the macOS Keychain. API keys live in `.env`, as section 11 says.

## Actions and safety

- "Open or close an app" is two actions (`open_app`, `close_app`), so closing can ask for confirmation by itself. With WhatsApp left out, that gives the 23 actions of section 4.
- One extra file action, `delete_file`, moves a file to the Trash. Phase 4 of the plan tests that "delete this file" asks for confirmation, so a delete action has to exist. It only works on your own files in the home folder.
- At most three actions are accepted from one command, and only one "yes or no" question can wait at a time.
- The answer to a confirmation is read by code (a fixed list of yes and no words in English and Hindi), never by the AI. A question stays open for 45 seconds.
- The spoken reply after an action is written in a second AI call that has no tools. This is how "outside text can never trigger an action" is enforced.
- Free models read back more actions before running them: lock screen and create note also ask first when Claude did not pick the action.
- The face or PIN check before "sensitive" actions applies to deleting (files and remembered facts). Closing an app only needs the spoken yes.
- App names are matched against the apps really installed on the laptop, so the AI cannot pass anything else to the "open" command.
- Notes and screenshots are saved in `data/notes` and `data/screenshots` inside the project.
- Web search uses DuckDuckGo (`ddgs`), weather uses Open-Meteo, news uses Google News RSS. None of them needs a key.

## Voice

- Speech to text: Whisper `small` through faster-whisper. Whisper's language guess was wrong on short commands in tests, so the sound is encoded once and written out as both English and Hindi, and the version the model is more sure of is kept. When the guess is very clear (95% English or 90% Hindi) only that language is written out.
- The Hinglish models named in the plan (Shunya Labs, Trelis) are Whisper medium and large. They are too heavy for 8 GB, so the plan's "small Whisper model" rule applies. `scripts/convert_hinglish_model.py` converts one for a laptop with 16 GB or a GPU, and the app uses it when `models/whisper-hinglish` exists.
- Hindi and Hinglish replies are written in Devanagari, so the Hindi voice can read them. English words inside them are spoken correctly because the phonemizer runs with language-switch markers removed.
- Voice: Kokoro through `kokoro-onnx` (no PyTorch needed for speech). Default voices: `af_heart` (English) and `hf_alpha` (Hindi). Both can be changed in Settings.
- End of speech is found from loudness: recording stops after 0.9 seconds of quiet, or after 15 seconds.
- The wake sound plays while recording has already started, so a command said straight after the wake phrase is not cut.
- Wake phrase: "hey <name>" with Vosk. The default "hey assistant" always works, even after a rename. A name with a word Vosk does not know is reported, and push-to-talk still works.
- In a silent room the wake spotter is not run at all (saves battery).
- Push-to-talk is the mic button or the Space key in the app. A system-wide hotkey needs the macOS Input Monitoring permission and is left for later.
- The stop command is "<name> stop" or "hey <name> stop" while it speaks, plus a Stop button and the Escape key in the app.

## Server and app

- The app is plain HTML, CSS and JavaScript with no build step. The orb is drawn on a canvas.
- Two doors: `http://localhost:8765` for the laptop browser, and `https://<laptop-ip>:8766` for phones. Phones only allow the microphone and camera on https pages, so the phone door uses a certificate made by the laptop (the phone warns once). With Tailscale the certificate is a real one (see README).
- "Local network or Tailscale only" is enforced in code: a request is refused unless its address is in a written-out list of private ranges (loopback, 10/8, 172.16/12, 192.168/16, link-local, Tailscale 100.64/10).
- Requests addressed to an unknown host name are refused. This blocks web pages on the internet that try to reach the server through the browser (DNS rebinding).
- Every API request carries a device token in the Authorization header. The laptop's own browser fetches its token from the server (only possible from the laptop itself); a phone gets its own token from a QR code that is shown once.
- Security changes (PIN, enrolment, pairing or removing a phone, switching actions off) only work on the laptop itself. A phone can change only the AI mode, private mode, voice, language, colour and home city.
- A request that comes through a proxy on the laptop (such as `tailscale serve`) is treated as a phone, not as the laptop.
- On the laptop, replies are spoken by the laptop speakers. On a phone, each sentence is sent to the phone as sound and played there.
- Turning phone access on or off needs a restart.

## Voice lock, face unlock, PIN

- Voice lock: SpeechBrain `spkrec-ecapa-voxceleb`. The saved voice print is the average of five sample sentences. A command passes when its similarity is at least 0.35 (the "Strictness" slider on the Security screen).
- The voice lock uses the whole command, not only the first second: one second of speech is too little to compare reliably.
- Answers shorter than 1.5 seconds ("yes", "haan") cannot be compared reliably, so they are accepted only within 60 seconds of a command that passed the voice check on the same device.
- The speaker model is loaded only after a voice print exists, to save memory on 8 GB.
- Face unlock: OpenCV's YuNet (find the face) and SFace (compare it). No extra library and no compiling. Three photos are enrolled; only the numbers are stored, never the photos.
- A correct PIN unlocks that one device for 10 minutes. Five wrong PINs lock the PIN for 5 minutes.
- Before a sensitive action: on the laptop the face is checked if a face is enrolled; on a phone the PIN must have been typed if a PIN is set.
- Until you enrol a voice, the voice lock does nothing, so the assistant works out of the box.

## Reminders, to-do list, memory

- Reminders, alarms and timers are rows in the local database and are checked once a second. One that came due while the laptop was off is announced at the next start, with the time it was due.
- Extra actions needed to make section 4 usable: `list_scheduled`, `cancel_scheduled`, `remember_fact`, `forget_fact`, `set_ai_mode` and `set_private_mode`. With `delete_file` that makes 30 actions in the allowlist (the 23 of section 4 plus 7).
- Cancelling a reminder, removing a to-do item and forgetting a fact count as deleting, so they ask for confirmation.
- The AI sees the last 6 exchanges, and only those from the last 30 minutes. Older talk is treated as a new conversation.
- Remembered facts are added to each command as background. They are never deleted without a spoken yes.
- "Switch to free mode", "switch to offline mode" and "private mode on" are also recognised by a simple rule in code, so they work when the current mode has no working AI service. They still pass through the safety gate and the action log.
- Private mode means: only the offline AI is used. Speech to text already runs on the laptop.

## Offline brain, speed, phone door

- Offline model: `bonsai-2:4b` from the Ollama library (1.5 GB, supports tools and pictures, fits 8 GB RAM). It is set in `.env`.
- The offline model's long "thinking" is switched off. With it on, one command took 9 to 23 seconds on this laptop.
- The offline model gets one extra instruction telling it to call tools instead of claiming it did something. On ten real commands that raised the right-action rate from 4 to 9.
- The offline model's text is held until it has finished, so words it writes before a tool call are not spoken. A tool name it writes as plain text (for example "lock_screen") is read as the call it was meant to be, and still passes the safety gate.
- With the offline model, a plain action with nothing to report is confirmed with a ready English sentence instead of a second AI call. This halves the wait.
- The app's own Ollama server runs with two prompt slots and an 8192-token window, so the action list is not cut off and stays ready in memory.
- An alarm for a time earlier today is set for tomorrow. A reminder for a time that has passed is refused, so you can say the time again.
- On Apple Silicon, speech to text runs on the built-in GPU (about three times faster on this M1), and falls back to the CPU by itself if the GPU cannot be used. The model is warmed up at start so the first command is not slow.
- The phone door is bound only to the laptop's home-network and Tailscale addresses, never to all addresses. It follows the laptop when it changes Wi-Fi.
- If the microphone gives only zeros (macOS has not allowed it), the app says so.
- "Starts with the laptop" (section 6 of the plan) is an optional script, `scripts/autostart.py`. A system tray icon is not part of the web app.
- "Words it should know" in Settings is the plan's list of common words and app names for speech recognition.

# Improvement run (Parts A, B and C)

## Part A: fixes

- A1. Camera and screen answers: the language is written into the request to the vision model ("Answer in English" or "Answer in Hindi in Devanagari"), because a typed question is often missing. On Auto the answer follows the question if there is one, and otherwise the last command from that device. The switch is one setting (`camera_language`), so it is the same on the laptop and the phone.
- A2. The three waiting times are settings: 8 s for the first word, a 1.5 s pause ends the command, 6 s of follow-up listening. The longest single command is now 30 s. When follow-up listening hears nothing, or hears something that is not your voice, the assistant stays quiet instead of answering. The soft "I stopped listening" sound is two falling notes.
- A3. Echo cancellation uses the open WebRTC audio code (the same code browsers use for calls), through the local audio module of the `livekit` Python package. It is 9 MB, has no model, and sends nothing anywhere. Writing an echo canceller by hand would have been worse.
- A3. The echo canceller is given one piece of "what the speakers play" for every piece of microphone sound, in step, also during silence. Feeding it only while speaking made it lose track between sentences (measured on this laptop).
- A3. The speakers now stay open during a reply and close after 4 s of silence, so the echo path does not change between sentences.
- A3. Barge-in rule: three of the last four frames (a quarter of a second) must be speech for the Silero voice detector, loud enough for a person near the laptop, and must not rise and fall like the speakers' sound. The third check exists because the canceller lets a little of the assistant's own voice through for the first seconds and now and then later.
- A3. Barge-in is off when echo cancellation is off or could not load, because the assistant would then interrupt itself. "Hey <name>, stop" and the Stop button still work.
- A3. "Stop", "quiet", "chup", "bas" and "ruk jao" are handled in code and never sent to the AI. If a yes/no question is waiting, they cancel it.
- A3. Silent mode is one more allowlisted action (`set_silent_mode`), so it is in the action log. "Don't talk", "silent mode", "mat bolo", "you can talk" and "ab bolo" are understood by a rule in code. A bare "bolo" ends silent mode only while silent mode is on. Alarms still ring in silent mode, without the spoken line.
- A4. The QR code was cut off because the picture had a fixed size in pixels and no viewBox, so shrinking it cropped it. It is now made without a fixed size and scaled by the page: a square of at most 280 px with the white frame cameras need. "Add a phone" is a real dialog that scrolls inside when the window is short.
- A4. The dialog also shows the pairing code (the same secret as in the link). A phone that cannot scan can open the link's address and paste the code on its "Pair this device" page. The link and code are removed from the page when the dialog closes.
- A5. Cause of "Control+C does nothing": the web server waited for every open request to finish, and a request stays open for as long as the assistant is speaking its reply. Reproduced on this laptop (still running 8 s after Control+C), and fixed.
- A5. The app now handles Control+C itself. The web server runs in a background thread and is told to stop without waiting for open requests. First Control+C: voice cut off, microphone closed, speakers and camera released, servers stopped, database closed. A watchdog ends the app if that takes more than 3 s. Second Control+C: the app leaves at once.
- A5. After the clean stop, the app leaves with `os._exit`. Everything is already saved by then, and the speech and voice models run threads of their own that can hang while unloading.
- A5. The Ollama server is stopped on exit only if this app started it. One you started yourself is left alone.
- A5. Quit in Settings works only in the laptop's own browser, never from a phone, and needs a second click.

## Part B: accuracy

- B5 first. The 60 test commands and `scripts/accuracy_check.py` were written before B1 to B4, and the "before" numbers were measured on a frozen copy of the code from the end of Part A. Only the choice of action is asked of the AI in this check (the wording of the reply is skipped), to save time and free-tier requests.
- B5. Gemini's default model (`gemini-3.8-flash`) answered "high demand, try later" all evening on the free key, so both accuracy runs used `gemini-3.5-flash-lite`.
- B1. The keyword spotter's own confidence is almost always 1.0, also for wrong matches, so it cannot be the whole score. The score is the spotter's weakest word, halved when there was speech before the phrase, times 0.85 for the name with no "hey". "Sure" is 0.8 until you train it.
- B1. The second check (Whisper on the last two seconds, on the laptop) is used when the score is unsure, and always when you keep talking after the name. A wake phrase inside normal talk ("the assistant manager called") looks exactly like that and was the main false wake-up in tests. The name must be at the start of what Whisper wrote.
- B1. The spotter shows its guess while a word is still being spoken. The decision therefore waits until you pause, or go on talking, or about one second has passed.
- B1. A name the wake model does not know: "hey", "hi" or "okay" at the start of a sentence is the first sign, and Whisper then checks the name. The name alone cannot wake it. A "sounds like" spelling is optional and only makes it faster. In tests the Whisper check alone did better than a rough "sounds like".
- B1. "Hey Assistant" keeps working for any name. The bare word "assistant" does not, unless that is the name.
- B1. Sensitivity slider: in the middle the trained level is used. Higher lowers the level. At the low end every wake-up gets the second check.
- B1. Missed and false wake-ups are found like this: a wake-up followed by silence is a false wake; a turned-down phrase followed within 10 seconds by the talk button is a missed wake. The log keeps the last 500 lines, encrypted.
- B2. Online speech to text uses Groq's `whisper-large-v3` (the full model, not "turbo": a fraction of a second slower, better with Hindi). It is used only in Auto and Free only mode. Private mode, Offline only, Paid only, no internet, no Groq key or the switch in Settings keep speech on the laptop. After a failed cloud call the laptop model is used for one minute.
- B2. The wake check (stage 2) always uses the laptop model, never the cloud.
- B2. The hint is kept to 240 letters. With a 700-letter list of English app names, Groq's Whisper wrote Hindi in English letters ("Chrome Kholo, Aure YouTube Pera Garni"). With the short hint it wrote "Chrome खोलो और YouTube पर गाने चलाओ".
- B2. Whisper often takes Hinglish for Urdu or Persian. When the answer is neither English nor Hindi, or the model is unsure, the clip is sent once more as "Hindi" and the surer version is kept. Asking for Hindi does not spoil plain English (checked). When your last command was Hindi, Hindi is asked for straight away.
- B2. "Saved contacts": version 1 has no contact book (WhatsApp is left out). So there is a "People you talk about" list in Settings, and names are also taken from the facts you asked the assistant to remember.
- B2. Silero decides where speech starts and ends. On top of it there is a "near voice" rule: speech much quieter than your own voice (a video, people further away) does not count. Found with the real microphone: a video playing in the room kept one recording going to the 30 second limit.
- B2. Noise suppression and automatic gain are on by default and can be switched off. With the real microphone and a quietly played sentence, gain raised the level about eight times and the English result was the same or slightly surer.
- B3. Name repair happens in two places. First in the text: a word that is not a normal word and is very close to exactly one known name (an app, a person, your own word list) is replaced, so "open crome" reaches the AI as "open Chrome". Words in Hindi letters are compared by sound ("क्रोम" is Chrome). Second in the actions: app names and file names are matched by spelling and by sound. When the wake model is loaded, its English word list is used so that real words are never "repaired".
- B3. Roman and Devanagari: the rules in code (yes and no, stop words, silent mode, AI mode switches, learned corrections) accept both. For everything else the AI is told that both are the same request, with 16 Hinglish and Hindi examples in its instructions.
- B3. Strict tool calls. Every action the AI picks has always been a tool call with a closed JSON schema, and the app checks every call against that schema before it runs. New: when a call does not match, the AI is asked once more, and that retry uses the service's own strict mode.
  - Claude: strict mode is real (the API holds the model to the schema; 20 tools and 24 optional inputs per request are allowed, so the tools with inputs get it). Measured on this laptop: strict adds about one second to every command (median 1.9 s against 0.76 s over 12 commands each) and I saw no wrong call either way. So the default is "strict on the retry", and Settings has "Always".
  - Groq: its API refused the strict flag for this model (400), so the plain schema is sent and the app's check enforces it. The app remembers this and does not try again.
  - Gemini: its OpenAI-style endpoint has no strict mode. Given an "every input required or null" schema it filled in every input (volume 30 and "up" together), so it gets the plain schema.
  - Ollama: on the retry the model's output is held to a JSON schema that only allows one tool name from the list.
- B3. "Done" needs a tool result. A reply that starts like "Done", "I have opened ...", "Opening Chrome", "खोल दिया" with no tool call is held back before it is spoken, and the AI is asked once more, this time having to pick a tool (one of them is "answer in words"). If it still claims without acting, the assistant says "Sorry, that did not work. Nothing was done." and the log gets a "no_action failed" line.
- B3. "Did you mean ...?" has three sources: speech to text was unsure (below 0.45) and the action would change something; the AI calls `ask_user` because two actions fit; or two app names are equally close to what was heard. Looking something up (weather, battery, a search) runs without asking.
- B3. "No, I meant ...": a single word replaces the word it sounds like in the last command and is saved as a word correction. A whole sentence replaces the last command and is saved for that exact sentence. Corrections are encrypted, shown in Settings, and can be forgotten there.
- B3. "Open Gmail" asked for as an app is sent to `open_site` when no such app is installed and the name is a known website.
- B3 and C2. A command with several steps now runs in order and stops at a step that needs a yes. The later steps wait for that answer. Before, a second step that needed a yes was refused.
- B4. Every voice sample's print is now kept (before, only the average was). The score is the better of two views: against the average of all samples, and against the three samples that fit best. The second view is what makes samples from across the room or with a fan on useful. A voice print from version 1 keeps working and counts as one sample.
- B4. Voice samples, added samples and "Test my voice" are recorded through the same cleaned microphone path as real commands, so samples and commands sound alike to the speaker model.
- B4. Three failed voice checks in a row switch voice commands off for that device until the PIN is typed. This only happens if a PIN is set, because otherwise there would be no way back in. Speech that was only overheard while listening for a follow-up does not count. A passed check starts the count again. "Test my voice" is never counted.

## Part C: advanced features

- C1. The assistant must wait 1.5 s of silence before it knows a command is over (your own setting from A2). So "under 2.5 s from the end of speech to the first sound" leaves about one second for everything else. To get there, the work starts during the pause: after 0.3 s of silence the voice check, speech to text and the AI's choice begin on what was said so far. Nothing is run and nothing is saved until the recording has really ended, and the work is thrown away if you go on talking. This can be switched off in Settings. It costs one extra AI request each time you pause for more than 0.3 s in the middle of a command.
- C1. A plain action that worked is answered with a ready sentence in English or Hindi ("Opened Google Chrome." / "Google Chrome खोल दिया है।") instead of a second AI call to word it. Results with a list of things (news, files, the weather) and anything that failed are still worded by the AI.
- C1. The voice model is now the compact form of the same Kokoro model (92 MB instead of 325 MB). Measured on this laptop: 0.3 s instead of 0.6 s per sentence, and speech to text understood both equally well in English and Hindi. `KOKORO_MODEL=full` in `.env` brings the full one back.
- C1. Sentences that were spoken before are kept ready (the last 60 short ones), a long first sentence is split at its first comma so sound starts sooner, and the first sentence of a plain-words answer is made during the pause.
- C1. Spoken times are written the way they are said: "today at 6 PM", "आज शाम 6 बजे". The voice read "18:00" as "eighteen zero zero".
- C1. Warm models: at start every model is run once (both voices, speech to text, the speaker model if a voice is saved), and touched again every four minutes. The offline AI model is read into memory at start only when it is the one that will answer (Offline only, private mode, or no cloud service set up). As a fourth backup it loads on first use, because on 8 GB RAM it would take about 2 GB from everything else.
- C1. Claude is not "kept warm" with paid requests. Its first answer after some minutes of quiet takes about a second longer.
- C1. The live transcript while you speak is made by the laptop's own speech model, never by the cloud.
- C2. One sentence can give up to three actions. The AI is asked to pick them all in one reply, in the order they were said. The plan is then said in one line ("Okay. I will open the app Google Chrome, then search the web for the weather, then take a screenshot.") and the steps run in that order. A step that needs a yes stops the plan there and asks. Yes carries on with the rest. No drops that step and everything after it. A step the safety gate refuses does not stop the others.
- C2. Every action has a short Hindi description (`assistant/actions/hindi.py`), used for the plan and for the yes/no question when the command was Hindi or Hinglish.
- C2. Checked with the real Claude: "Open Chrome, search for the weather, and take a screenshot" gave three actions in order. The small offline model usually picks only the first action of such a sentence.
- C3. The app in front is read with `lsappinfo`, a small macOS tool that needs no permission and answers in about 0.02 s. Its name goes to the AI with each command, so "close this" works. It is noted at the moment you start a command by voice.
- C3. The window title is read only when something needs it (explaining the screen, "which app is this"), with a 1.5 s time limit, and it needs the Accessibility permission. It never goes to the AI call that can pick actions: a web page chooses its own title, so a title could be written to look like an instruction. It goes only to the picture call and the wording call, which have no tools. You can switch sharing off in Settings.
- C3. "Save this" presses Command+S in the app in front (a fixed keystroke through System Events; needs the Accessibility permission). It does not ask first.
- C3. The clipboard is read only when you ask about what you copied. At most the first 3,500 characters go to the AI's wording call (no tools), and the copied text is not written to the action log. It works from the laptop only, not from a phone.
- C4. A routine is a name and up to eight steps. Each step is one action from the allowlist with its inputs, picked in Settings. Steps are checked when the routine is saved (allowlist, input schema, payment blocklist) and again by the safety gate when it runs. A routine cannot start another routine. Only the laptop's own browser can make, change or delete routines.
- C4. The brain runs a routine's steps one by one, the same way as a multi-step command, so a step that closes or deletes something stops and asks. The extra read-back that free models get does not apply to the steps: you chose them yourself. In Free only mode, the choice of the routine is read back once.
- C4. "Start study mode" with the exact name of a routine is understood by a rule in code, so routines work when no AI service can answer. A slightly different wording goes to the AI, which sees the routine names.
- C4. The daily briefing is put together in code from four parts (weather for the home city, today's reminders and alarms, battery, three headlines) and spoken as it is, in English or Hindi. No AI wording is needed, it works offline apart from the two internet parts, and the headlines never reach an AI call. A part that cannot be fetched is said to be missing.
- C5. An intruder alert is raised when the voice lock turns down a voice that was speaking to the assistant (after the wake phrase, the button, or to answer a question), and when face unlock does not see you before a sensitive action. Speech that was only overheard while waiting for a follow-up raises no alert.
- C5. Kept per alert: the sound clip (at most 12 s) and, for attempts at the laptop, one photo from the laptop camera (for a face check: the photo that check took). Both are encrypted files in `data/intruders/`. They are never sent to an AI service. The newest 30 are kept, and at most one alert is made per 20 seconds.
- C5. Alerts are shown on the Security screen of the laptop and of every paired phone, and a connected phone gets a message at once. Only the laptop can delete them. The switch is in the same card.
- C5. Nothing is transcribed for a turned-down voice, so an intruder's words are kept as sound only.
- C6. The microphone is watched: if it gives no sound for three seconds it is opened again (at most one try every five seconds), and a line goes into the action log. A wake listener that crashes is set up again and the frame is skipped. If it crashes more than three times in a minute it is switched off, with a line in the log, and push-to-talk keeps working. Any other error in the voice loop is logged and the loop goes on.
- C6. Health panel in Settings: microphone, camera, internet and each AI service, green, red or grey ("not tested yet"). "Test" really tries the part: one second of microphone sound, one camera picture, a connection to the internet, or a one-word request to the AI service (for Claude that costs a fraction of a cent). Tests can only be started on the laptop.
- C6. When something breaks, the assistant says a short fixed sentence in the language of the command instead of staying silent: for a crash while answering, for speech to text failing, and for no AI service being reachable.
- C6. Mute hotkey: Control+Option+M, anywhere on the laptop. macOS gives a program a global hotkey through an old system call that needs no permission but needs a waiting loop on the program's main thread. The app's main thread is busy, so a tiny helper program holds the hotkey and tells the app about each press. While muted the microphone itself is closed (the orange dot of macOS goes away), nothing is heard, not even the wake phrase, and a badge shows on the Home screen. Muting is also a switch in Settings.
- C6. Gemini: when the main model answers "overloaded" (as `gemini-3.8-flash` did all evening), the request goes to a backup model (`gemini-3.5-flash-lite`, set with `GEMINI_BACKUP_MODEL`) for ten minutes instead of giving up on Gemini.
- A5 (found later in a macOS crash report from 19:32): with the old shutdown, Python aborted on exit inside the speech model's GPU thread. Leaving with `os._exit` after the clean stop avoids that.
- B2 (checked at the end). Groq's full `whisper-large-v3` and `whisper-large-v3-turbo` were compared on five test sentences: the same speed here (0.3 to 0.5 s), and the full model wrote Hindi better ("7 बजी" where turbo wrote "साथ बजी"). `GROQ_STT_MODEL` in `.env` and `.env.example` now names the full model.
- The Activity screen files each command under the moment it arrived, not the moment it was answered, so the actions it led to are shown with it.
- The offline model reads its instructions once at start when it is the one that will answer (about 25 s on this laptop). Before this, the first offline command took 29 s.

## After the run: starting and stopping by double-click

- `Start Assistant.command` in the project folder starts the assistant on a double-click (macOS opens `.command` files in Terminal). If the assistant is already running, it only opens the app.
- Closing the Terminal window stops the assistant. The first try at this failed on your laptop: the app stayed alive with the microphone on. Three causes were found and fixed.
  - Closing the microphone hung inside macOS. The thread that stops the sound stream and the system's own audio thread each waited for a lock the other one held (seen in a sample of the stuck process). Sound streams are now closed by a helper thread with a time limit, and the microphone stream is first asked to stop itself from its own audio thread.
  - The 3 second safety timer died. It printed a line first, and printing fails once the Terminal window is gone. The clean-up now runs in a helper thread while the main thread waits at most 3 seconds and then leaves, and nothing in that path prints without a guard.
  - Closing a window sends its hang-up signal twice. The second one was taken as "leave now", which skipped the clean stop. Now only a second Control+C means that.
- A stop that comes while the models are still loading now also stops the loader. Before, the loader went on and started the offline AI server after the stop, and that server was left running.
- The page in the browser cannot be closed by the app. When the assistant stops, the page now shows "Not running" within a few seconds, and it connects again by itself when the assistant is started.
- The speakers are now released after 30 seconds of silence (before: 4), because every closing of a sound stream carries the small risk of the hang described above.

## Fix: the voice broke in long replies, and a beep was heard

Reproduced first, without the live microphone: `scripts/long_reply_check.py` runs the real voice model, speech queue, speaker code, echo canceller, voice detector and voice loop. The sound card plays almost silently, and the "microphone" is a made-up room echo of what is played.

What was found, and what was done:

- Cause 1, the breaks: each sentence was only made after the one before it had finished playing. Making a sentence takes 0.4 to 2 seconds, so that silence came after almost every sentence (10 of them in a 60 second reply). Now one worker makes the sound ahead of the voice and another plays it, as one stream. A long sentence that could not be ready in time is cut at a comma (if it has none: before a joining word such as "and") and made in two parts.
- Cause 2, tiny breaks: with the sound card's smallest buffer (0.04 s) the card ran empty about 16 times in 80 seconds while the laptop was busy. The buffer is now the card's own "high" setting (0.06 s here): 0 times in 80 seconds. After "stop" the voice may go on for up to 0.06 s.
- Cause 3, the cut and the beep: a little of the assistant's own voice passed the echo canceller and was taken for the user speaking. The reply was cut. The recording that followed had no words in it, and the "nobody spoke" sound was played. Three changes:
  - Interrupting now needs about 0.4 seconds of clear speech (five of six pieces at 0.85 or more, before: three of four at 0.75).
  - If the recording after an interruption has no words, or only the assistant's own words, the reply is carried on from the sentence that was cut. This happens once per reply.
  - The "nobody spoke" sound is off unless switched on in Settings. The wake sound has its own switch (on).
- A lone "stop" is shorter than 0.4 seconds, so it gets its own check: when a short, loud bit of speech ends while the assistant speaks, the speech model on the laptop reads the last second. If it is a stop word, or one word that sounds almost like one ("zdob" for "stop" is what the model often writes there), the reply stops. Measured with computer-made voices over a made-up room echo, 12 tries each: "stop" 11, "chup" 12, "bas" 12, "quiet" 10, "ruk jao" 12. With the 0.4 second rule alone, "stop" was 5 of 12.
- Timers: the waiting times now start only after the last sound has left the speakers. While the assistant speaks for another reason (the reply to a typed command, a reminder), the waiting time stands still and that voice is not recorded as a command. The waiting time does not run out in the middle of somebody's words: if any voice was heard in the last 0.6 s it waits on, for at most 6 more seconds.
- Long history was not a cause: what is sent to the AI was already limited, and memory use did not grow over 10 turns. As asked, the last 12 turns are still sent word for word, and older turns of the same conversation are now folded into a summary of at most 80 words (written by the AI service in use, after two or more exchanges have dropped out). The offline model is not asked for summaries, so a long chat does not slow the laptop: it gets a plain line per older turn instead.
- Found on the way: an answer fetched during your pause was only spoken once it was complete, so a long answer started seconds late. It is now handed over while it is still being written.
- Not done: the speakers are no longer closed on "stop" (closing can hang inside macOS, see above). They close after 30 seconds of silence, as before.

## Fix: the phone stopped listening after one reply

- Cause: on the phone the app recorded one command, sent it as a file and closed the microphone. Its waiting times were its own fixed numbers (6 s to start, 1.1 s of quiet), not the ones from Settings, and nothing listened after a reply.
- Now one tap starts a conversation. The microphone stays open, and the sound goes to the laptop in small pieces over the live connection. There, the same voice loop that listens to the laptop microphone listens to the phone (`assistant/audio/loop.py`, started per phone in `assistant/server/talk.py`). So the phone has the same behaviour because it is the same code: 8 s for the first word, 1.5 s of quiet ends a command, 6 s of listening after each reply, all read from Settings. Interrupting, the stop words, silent mode, the voice lock, live words and "start working during the pause" come with it.
- The conversation ends when nobody speaks in the waiting time, or with a second tap. The laptop then tells the app, and the app closes the microphone.
- The wait for a follow-up starts when the phone says it has finished playing the reply, not when the laptop has finished sending it. Each piece of sound has a number for this.
- The voice on the phone is played as one stream too: each piece is placed exactly at the end of the one before.
- Each device now has its own state (listening, thinking, speaking). Before, the laptop and a phone shared one.
- A phone's browser removes the phone's own voice from its microphone (echo cancellation is asked for when the microphone is opened). The laptop cannot check that, so on a phone the "does this follow the speakers" test is not used. The 0.4 second rule, the stop-word check and "carry on if nothing was said" are.
- One short word is hard for speech to text: a clear computer-made "stop" was written as a Hindi word. After an interruption, a recording of under three seconds that is not a clear command is read once more in the user's language, and a word that sounds almost like a stop word stops the reply.
- Recovery: if the browser takes the microphone away, the app opens it again once and says so. If the connection drops, the app shows "Connecting again", reconnects and carries on; after 20 seconds without a connection the conversation ends with a message. The screen is kept awake during a conversation (Wake Lock), and the lock is asked for again when you come back to the page.
- The old "record and upload" endpoint (`/api/audio`) is still there, but the app no longer uses it.
- Sound is only accepted on a connection that showed a valid device token, only during a conversation, and at most 64 KB per piece.

## Design: the new look

- The sphere is drawn with plain WebGL, no library (`assistant/web/sphere.js`). The positions are worked out on the graphics chip from a few numbers per frame, so 4,200 points run at 60 frames a second on this laptop. If a browser has no WebGL, the earlier flat orb is used.
- Fewer points on slower devices: a phone or a laptop with four cores or less starts with fewer (about 2,200 on a phone), and every 1.5 seconds the frame rate is checked. Under 48 frames a second the number of points goes down by a quarter, down to 700, and under 36 the picture also becomes coarser. It only ever goes down, so it cannot flicker between two numbers.
- The look is in a second style sheet (`design.css`) on top of the first, which keeps the layout of every screen. So all five screens and every control are the ones that were there.
- Answer cards get their facts from the laptop as a small, ready list (`assistant/cards.py`), not the raw action data. The app puts every text in as text. Web results show the title and the site, and only ordinary web links are kept.
- A card leaves after 16 seconds (web results and photos after 24, a timer when it has ended). Pointing at a card holds it. Saying "clear" removes all of them: that is a rule in code, not an action, because nothing on the laptop is touched.
- On a wide screen the cards stand at the right of the sphere. Below 1280 pixels they are under the words: the sphere becomes smaller, the words and cards scroll, and the talk button and command bar stay at the bottom, where the thumb is.
- The status strip at the top is on every screen. The battery is the laptop's, also when seen on a phone. The two buttons at its end mute the laptop microphone (on the laptop only) and switch silent mode.
- "Blocked" means the safety gate refused an action. Then the sphere flashes red and scatters. When the AI itself says no in words, without choosing an action, there is nothing to tell the app, so the sphere does not flash.
- Themes: Cyan, Amber and Violet, each also as a light theme. In the light theme the accent is darker so that it can be read, and the points are drawn as solid dots because glowing light does not show on white.
- Reduce motion: a switch in Settings, and it follows the system setting. The sphere then draws only when its state changes (measured: 0 frames a second while idle, against 60), the background does not move, and screens and cards appear without sliding.
- The soft sounds (wake, done, error) are on by default and can be switched off. On the laptop the page does not play the wake sound, because the laptop plays its own.
- Found and fixed on the way: a chosen or captured photo was not shown on the Camera screen (it sat below the live picture, outside the frame), and on a phone the Security and Settings cards were 13 pixels wider than the screen.
- No film, game or brand design was used: a plain sphere of points, glass panels and one accent colour. A test fails if such a name appears in the page.

## Made public

- Licence: MIT, the simplest licence that lets others use the code. Every package the project installs has a permissive licence (MIT, BSD or Apache 2.0), so nothing stands in the way. The copyright line uses the GitHub user name.
- Commits use GitHub's private address (`users.noreply.github.com`), so no personal email address is in the history.

## Without Claude

- A service that sends nothing for 12 seconds is given up (it was 40). Seen in a live check: Gemini's main free model hung, which meant 40 seconds of silence before the next service was asked. A stuck main model now hands over to Gemini's backup model at once, as an "overloaded" answer already did.
- "Too many requests" with a wait of up to 2.5 seconds is waited out once and asked again. With a longer wait, the service rests only as long as it asked (it was always five minutes). Seen in a live check: Groq's free limit is 8,000 tokens a minute and one "pick an action" request is about 4,300 tokens, so Groq answered "try again in 1 second" after its first command and was then rested for five minutes.
- An online service that fails again right after its rest is asked less often: it rests 20 seconds, then 60, then 180, and one good answer resets this. Seen in a live check: Gemini answered "high demand" on both of its models for a long while, and asking again every 20 seconds cost about 4 seconds each time. The offline model is left out of this, because it is the last one in line.
- Not changed: Claude's own waiting time (40 seconds), because Claude did not hang in any check. And the size of the "pick an action" request, which is what limits Groq to about two commands a minute.

## The Study (the look from `docs/design/Study.dc.html`)

The sphere, the glass panels and the Cyan, Amber and Violet themes are gone. The home screen is one drawn room, and the person at the desk is the assistant.

### 1. The scene

- The room is drawn by script as flat SVG (`assistant/web/scene.js`, the person in `character.js`), with the shapes, colours and sizes of the mockup. It is drawn by script and not kept as a picture file, because the person is redrawn from the settings and the sky from the clock.
- The brief says "keep every setting" and also "remove the Cyan, Amber and Violet themes". The accent colour setting was only those three themes, so it is removed. Every other setting is kept. An accent saved earlier is ignored.
- The fonts (Space Grotesk, Inter) are files in the project (`assistant/web/fonts/`, with their licences), not loaded from Google as in the mockup. The app also has to open with no internet, and opening it should not tell a font service anything.
- The room is laid out in units of its own width (1280 by 800, as in the mockup), so words and buttons stay on their objects at every window size. A window that is wider or taller than the drawing shows more wall and more desk. Below 960 pixels wide or 560 high the phone layout is used.
- The front of the desk shows "You said" and the reply. The mockup sets the reply at 44 pixels, which fits one short line: a longer reply gets smaller type in two steps, and a very long one scrolls.
- The spoken reply is also in the speech bubble while it is spoken. Questions that need a yes or a no, notices and the reason for a refusal are in the bubble too, so everything the assistant "says" comes from the person.
- What the sphere screen showed is still shown: CPU, memory, the laptop's battery, online, which AI answered and the mode are in the status line at the top. The microphone, wake word and voice lock dots became the status line's words, the lamp's label and the padlock. The "silent" and "muted" badges became the radio and the "Mic on / Mic muted" button.
- The start-up animation (points forming the sphere) is dropped with the sphere.
- Answer cards are papers: the newest is open, older ones show their heading only, and pressing a heading brings that paper up.
- The Camera and Security labels stand a little off their places in the mockup, so they do not cover the clock or the padlock.
- The address of the page now names the screen (`#activity`), so the browser's Back button returns to the study.
- The app icon is redrawn as the desk lamp.

### 2. The person shows the state

- The poses are driven by the events the sphere used: `state` (idle, listening, thinking, speaking), `level`, a refused action, the settings (silent mode) and errors. The poses themselves are style rules (`scene.css`), so a change of state is one attribute on the page and the browser blends the head from one pose to the next.
- The lamp is on while the assistant listens, thinks and speaks (the mockup's status line reads "Speaking · lamp is on") and off when idle. Refused: red for two seconds.
- The mouth follows the real voice. The laptop now tells the page how loud its voice is about 12 times a second while it speaks (before, it only told how loud the microphone was while listening). A phone measures the sound it plays itself. Until a level arrives the mouth moves by itself, so it never stands still while the state is "speaking".
- The finger on the lips shows while the assistant is idle in silent mode. While it listens or thinks, that pose shows instead, because one arm can do one thing. The mute tag hangs on the radio the whole time.
- Puzzled: an error from the laptop, an action that failed, no AI service answering, a missing part, the assistant not running, or no internet on the laptop (not when "Offline only" was chosen on purpose). The bubble says what is wrong in a full sentence.
- The reason for a refusal stays in the bubble for seven seconds, the red lamp for two.
- The spoken reply is in the bubble only while it is spoken. In silent mode it is on the front of the desk only.

### 3. Customize the character

- The look is nine settings on the laptop (`char_outfit`, `char_outfit_colour`, `char_skin`, `char_hair`, `char_hair_colour`, `char_face`, `char_glasses`, `char_beard`, `char_cap`). They are checked like every other setting: an unknown outfit, a text that is not a colour, or a hair colour that is not one of the five is refused. A paired phone may change them.
- One function draws the person from the look (`character.js`), and every drawing uses it: the room, the phone, the preview and the check page. A change is sent to every open page at once, so the phone follows a change made on the laptop.
- The preview follows the colour picker while it is dragged. The colour is saved when the picker is closed, so the laptop is not written to a hundred times.
- Outfit colour and skin tone have six presets and a picker for any colour. Hair colour has its five presets only, as the brief lists it.
- Every part of the head is placed from the shape of the head, so each hair style fits each face. Lines on the outfit turn dark on a light colour and light on a dark one. The rims of the glasses turn light on very dark skin, and the mouth turns light on a dark beard.
- The check page (`characters.html`, linked from the panel) draws all 4 outfits x 5 hair styles x 3 faces, once for each of the 8 sets of extras, and every pose: 512 drawings. It checks each one in the browser: eyes, brows, mouth, headset and microphone must not be covered, nothing may leave the picture, and the cap must end above the brows.
- Found with it and fixed: on the round face the sides of the cap came down over the brows. Also changed after looking at the sheets: the hood of the hoodie now lies on the shoulders (raised, some hair styles stuck out through it), the cap is yellow (dark blue was lost against the wall), a bun moves low to the side under a cap, and the finger of the silent pose has an edge so it shows on a face of the same colour.

### 4. The window follows real time

- Morning is 5 to 10, day 10 to 16, sunset 16 to 19, night 19 to 5. Each change is blended over one hour, half before and half after the change, so at 9:30 the room is still morning and at 10:30 it is fully day. The page works the colours out once a minute and the browser fades each small step over 2.5 seconds, so nothing is seen to jump. The sun and the moon move along a path through the window the whole time.
- The time is the laptop's, also on a phone: the page asks the laptop for its clock and time zone. So the window and the wall clock on the phone match the laptop.
- The wall clock always shows the real time, also when the room is kept at one time of day.
- "Time of day in the room" in Settings, Look: Follow the clock, or Morning, Day, Sunset, Night to keep the room there.
- Weather in the window: the laptop remembers the last weather report for three hours (in memory only, so it is gone after a restart). Only a report for the home city counts, because the window looks out on your town, not on a city you only asked about. Rain, snow, fog, clouds and storms are drawn over the sky of the current time of day.
- At night the lamp's arm and the radio's aerial are drawn lighter than the wall. In their day colour they could not be seen on the night wall, and the lamp is a button.
- The light room has its own wall colour for each time of day (a pale blue by day, a warm tone at sunset, a grey blue at night), with dark text.

### 5. The objects are the app

- The pinboard shows only what the laptop really keeps (`assistant/room.py`): reminders, alarms and timers that are waiting, saved routines, one note "Done today" with the number and the newest three, and one note for each request the safety gate refused today. Nothing is made up, and an empty board says so.
- Six notes at most, newest first. Up to four are large, as in the mockup. Five and six are set in three columns. More than six: a small "+3 more in Activity" link.
- "Done today" is one note and not one per action, or a busy day would push every reminder off the board.
- A note that was not on the board a moment ago drops in. The board is read again after every action, when a reminder rings, when a routine is saved, and every two minutes.
- Tapping a note opens it: the full text, the steps of a routine, the list of what was done with the times, or what was asked and why it was refused, with a button to Activity or Settings.
- Shortcuts, shown on each label: L (or Space) the lamp, R the radio, A Activity, C Camera, K Security ("key"; S would be taken twice), D Settings ("drawer"), H back to the study, Escape stops. They do nothing while you type, while a dialog is open, or with Control or Command held.
- The padlock is closed when the voice lock is on and your voice is enrolled, the same rule the lock itself uses. Otherwise it hangs open.
- Answer cards are papers the person holds up: three show, the newest open and two as headings. While the assistant speaks, the bubble stands on top of the pile. "Clear" takes the papers away, as before.
- On a phone the pinboard is a strip of cork above the room with the notes in a row that scrolls sideways.

### 6. The other four screens

- The four screens are four more views of the same room. They keep every control they had; only the look changed.
- Activity is the desk seen from above. Each request is a sheet of paper on a string, with a rubber stamp: Done, Refused (blocked by the safety gate, or cancelled by you), Failed, or Asked (still waiting for your yes or no). A yellow tab marks where a day begins.
- Camera is the camera from the shelf: a dark body with a status light and the word "Camera off", "Live", "Looking" or "Photo", four corner marks over the picture, and the answer on a paper slip that comes out under it. Before, the answer was drawn over the picture and covered part of it.
- Security is a wall of lockers and not a key board: each lock has several controls, and a locker door has room for them. Each door has a number and a tag that says whether the lock is on.
- Settings is the open drawer: each section is a folder with its name on the tab, in four paper colours.
- "Back to the study" is the first thing on each screen, and H does the same.
- One fix that is not look: a photo question is now written to the history before its action, so Activity puts the "camera describe" action on the photo's own sheet. Before, it landed on the sheet of the request before it.

### 7. Phone

- A narrow screen (under 960 wide, or under 560 high) shows a cut-out of the same drawing: the person at the desk with the lamp and the laptop, and the window behind. The lamp is still the talk button.
- The pinboard is a strip of cork above the room, with the notes in one row that scrolls sideways.
- The papers, camera, padlock, drawer and radio are in the bar at the bottom, drawn by the same code that draws them in the room, so they can never look different.
- The status line stays at the top while the room scrolls under it.
- A refusal, a problem or a question stands in a full-width bubble right under the room. The small bubble over the head could scroll out of view when a card was open.
- A phone on its side has too little height for a column: the person is on the left, the notes and the words on the right, and "Start talking" sits next to the command box.
- The large "Start talking" button and the whole conversation (one tap, the microphone stays open, it ends after silence) are as before. Their tests with recorded audio pass unchanged.

### 8. Quality

- Movement only shifts, turns or fades a shape (CSS `transform` and `opacity`). Nothing that moves makes the browser lay the page out again, and there is no 3D, no canvas and no blur. A test reads every animation in the style sheets and fails if one changes anything else.
- The mouth and the headset microphone follow the voice through one style value (`--level`), set about 12 times a second. Nothing is drawn again for it.
- "Reduce motion" (the setting, or the system's own wish) switches every animation and every transition off. The pose, the lamp and the bubble still follow the state, because they are plain styles and not animations.
- Contrast is checked in two ways. A test works out the wall colour for every minute of the day, dark room and light room, and needs 4.5 to 1 for the words on it. It also checks each named text colour on each paper, desk and locker colour. The second check is a headless browser that walks every piece of text on all five screens.
- Two colours failed and were changed: the locker number in the light room (4.1 to 1, now the same cream as the name), and the soft text colour on the desk top (4.2 to 1, now lighter).
- All words are HTML text over the drawing. The drawing itself is hidden from screen readers; the links, buttons and notes over it carry the names. The portrait in Settings has a name, since it is what you choose there.
- The dark room is the usual one, and Settings has the light room. Each time of day has a wall colour for both.
- The camera's scan line moved by changing `top`. It now moves by `transform`, like everything else.
