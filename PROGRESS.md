# Progress

Two lines per build step (the steps are the build order in section 11 of the plan).

## Step 1: skeleton, settings, provider layer

- Done: project layout, encrypted storage, settings, hardware detection, and the four providers (Claude, Gemini, Groq, Ollama) behind one router with Auto, Paid only, Free only and Offline only modes.
- Tests: 41 pass. Fallback is tested for used-up credit, wrong key, no internet and server errors.

## Step 2: action allowlist, blocklist, confirmation, action log

- Done: the action registry (allowlist), the safety gate, the payment blocklist, yes/no confirmation read in code, the encrypted action log, the brain, a terminal chat, and the first actions (apps, volume, brightness, lock, screenshot, battery, web, files).
- Tests: 148 pass. Unknown actions and payment apps and sites are refused, close and delete wait for "yes", and text from a web page cannot start an action. The real macOS layer was checked with read-only calls.

## Step 3: voice loop

- Done: microphone and speaker I/O, end-of-speech detection, Whisper speech to text, Kokoro voice, replies spoken sentence by sentence while they are still being written, and the stop command.
- Tests: 166 pass, including a real round trip on this laptop (Kokoro speaks a command in English and in Hindi, Whisper writes it down correctly). Measured: speech to text about 1.2 to 1.7 s, first spoken sentence about 0.7 to 1.2 s.

## Step 4: wake phrase and push-to-talk

- Done: "Hey Assistant" detection with Vosk limited to the wake and stop phrases, custom names with no training, push-to-talk, and "<name> stop" while the assistant is speaking.
- Tests: 172 pass. On real speech the spotter wakes on "Hey assistant" and "Hey Orion", ignores ordinary sentences, and hears "assistant stop".

## Step 5: web UI

- Done: FastAPI backend with token and local-network checks, a live WebSocket, and the web app: home with the animated orb and live transcript, activity, camera, security and settings screens. It installs on Android as a home-screen app.
- Tests: 198 pass (26 for the server). The app was opened in Chrome on this laptop: all five screens render, a typed command streams its reply, and the phone-width layout has no overflow.

## Step 6: camera and screen understanding

- Done: camera describe, read text and identify, plus screen explain. Photos come from the laptop camera, from the Camera screen, or from a phone. Picture answers come from an AI call that has no tools.
- Tests: 215 pass. Not run on real hardware: the laptop camera and the screenshot need macOS permissions that only you can give (see TODO).

## Step 7: voice lock, face unlock and PIN

- Done: voice lock (SpeechBrain ECAPA voice print), face unlock (OpenCV YuNet and SFace), PIN with lock-out after five wrong tries, enrolment from the Security screen, and the face or PIN check before deleting.
- Tests: 232 pass. With the real models on this laptop: the enrolled voice passes and other voices are rejected, and the enrolled face matches while a different face and an empty picture do not.

## Step 8: remaining actions, reminders and memory

- Done: reminders, alarms and timers that survive a restart, the to-do list, remembered facts, the last few turns as context, and "switch to free mode" and "private mode" by voice (these work even when no AI service can answer).
- Tests: 332 pass. One test sends every action in the allowlist through the whole pipeline in Auto mode and again in Free only mode.

## Step 9: phone access, README, final test of every action

- Done: pairing a phone with a QR code, the https door for phones bound only to home-network and Tailscale addresses, the README with setup, run, phone and Tailscale steps, and `scripts/live_check.py` for testing with real AI services.
- Tests: 339 pass, including every action in Auto and in Free only mode. With the real offline model on this laptop, 28 of 31 live checks passed (all three "must refuse" checks passed), and the real server ran with the microphone loop, a real battery read, a blocked "open Paytm" and a real timer that went off on time. Claude, Gemini and Groq were not called because no keys are set yet.

# Improvement run

Parts A, B and C were done in one run on 1 December 2026. Each item has its own commit.

## Part A: fixes

- A1 Camera language: done. Camera and screen answers follow the last command's language, with an Auto / English / Hindi switch on the Camera screen. Real check: Claude read a test picture and answered in Hindi.
- A2 Waiting times: done. 8 s for the first word, a 1.5 s pause ends a command, 6 s follow-up listening, all three in Settings.
- A3 Be quiet: done. Echo cancellation, barge-in, stop words and silent mode with a mute sign. Real check on this laptop's speakers and microphone at full volume: a 19 s reply played without interrupting itself, and a second voice stopped it and was recorded.
- A4 QR code: done. Checked in Chrome at laptop width, at 360 px and 300 px wide, and in a short window.
- A5 Shutdown: done. Reproduced the hang (still running 8 s after Control+C while a reply was spoken). After the fix the app stopped in 0.4 s in the same situation, and the Quit button stopped the real app.

## Part B: accuracy

- B1 Wake name: done. "Hey", "Hi", "Okay" plus the name and the name alone, a second check with Whisper, training, a test button, a sensitivity slider and a log of mistakes. Real check with the real spotter and Whisper on computer-made speech in three voices: for the names Assistant, Orion and Jarvis, 18 of 18 wake phrases woke it and 27 of 27 other sentences did not. For a name the wake model does not know (Saathi), 12 of 12 phrases with "Hey", "Hi" or "Okay" woke it.
- B2 Speech to text: done. Groq's Whisper large when online, the laptop's Whisper small otherwise, a word hint with every request, Silero for the start and end of speech, noise suppression, automatic gain and a level meter. Real check: Groq wrote Hindi and Hinglish test sentences correctly in about 0.4 s, where the laptop model made mistakes in most of them.
- B3 Understanding: done. Name repair, both scripts, strict tool calls, honest "done", "did you mean", and "no, I meant" corrections.
- B4 Voice lock: done. Up to 15 samples, the match score on screen, and the PIN after three failed checks. Real check with the real speaker model: the owner's voice passed and two other voices did not, also after a sample was added.
- B5 Measuring: done. `tests/commands.yaml` (60 commands) and `scripts/accuracy_check.py`.

### Accuracy before and after Part B

How often the right action was picked, out of 60 commands (20 English, 20 Hindi in Hindi letters, 20 Hinglish). "Before" is the code at the end of Part A. "After" is the code at the end of Part B. Both were run on a frozen copy of the code with the same commands, a pretend laptop and the real AI services.

| AI service (model) | Before: English | Hindi | Hinglish | All | After: English | Hindi | Hinglish | All |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Claude (claude-haiku-5-5) | 20/20 | 20/20 | 19/20 | 59/60 (98%) | 20/20 | 20/20 | 20/20 | 60/60 (100%) |
| Gemini (gemini-3.5-flash-lite) | 20/20 | 20/20 | 20/20 | 60/60 (100%) | 20/20 | 20/20 | 20/20 | 60/60 (100%) |
| Groq (gpt-oss-120b) | 19/20 | 20/20 | 18/20 | 57/60 (95%) | not measured | | | |
| Ollama (bonsai-2:4b, offline) | 20/20 | 15/20 | 17/20 | 52/60 (87%) | 20/20 | 19/20 | 20/20 | 59/60 (98%) |

With the right inputs as well (for example the right volume number): Claude 59 then 60, Gemini 60 then 60, Groq 57 before, Ollama 50 then 58.

Notes on these numbers:

- Groq "after" could not be measured. Its free plan allows 200,000 tokens a day, and the "before" run and a discarded run had used them. Run `python scripts/accuracy_check.py groq --label after` on another day.
- Gemini's default model (`gemini-3.8-flash`) answered "high demand" all evening, so both Gemini runs used `gemini-3.5-flash-lite`.
- One "after" run was thrown away. The first Hinglish examples I put into the AI's instructions were copied from the commands the offline model had got wrong, so most of them were test commands word for word, and the result (60 of 60 for Ollama) was not a fair test. The examples were replaced with different ones, a test now fails if a test command appears in the instructions, and the numbers above are from the run after that.
- The 60 commands are typed text. They measure the choice of action, not speech to text.
- The raw results are in `.cache/accuracy/` (not in git).

## Part C: advanced features

- C1 Speed: done. Models are run once at start and kept warm, the words show while you speak, work starts during the pause that ends a command, and stage times are in Activity.
- C2 Multi-step: done. Up to three actions from one sentence, with the plan said first. Real check with Claude: "Open Chrome, search for the weather, and take a screenshot" gave the three actions in order.
- C3 Context: done. "Close this", "save this", "what is this error", and the clipboard on request. Real check: the app in front and the clipboard were read on this Mac.
- C4 Routines and briefing: done. Real check in the running app: a routine made in the Settings editor was started by a typed command, and the briefing gave the real weather for Kanpur and real headlines.
- C5 Intruder alert: done. Tested with stand-ins for the camera and the speaker model.
- C6 Reliability: done. Restarts, the health panel, spoken failure messages, the mute hotkey, and a backup model for Gemini. Real check in the running app: the health tests for the internet and all four AI services passed.

### Speed, measured

From the last word to the first sound of the reply, with the real voice detector, real speech to text, the real AI services and the real voice (`scripts/speed_check.py`: computer-made speech is fed in at normal speed and the speakers stay silent). The 1.5 s pause that ends a command is included.

| AI mode | Typical | Slowest of six | What answered |
| --- | --- | --- | --- |
| Auto | 1.8 to 2.1 s | 3.3 s (the first command after start) | Groq Whisper, Claude |
| Free only | 2.7 to 3.3 s | 4.3 s | Groq Whisper, Gemini backup model |
| Offline only | 4.0 to 5.9 s | 5.9 s | Whisper on the laptop, Ollama |

The target of 2.5 s is met with Claude and not in the other two modes.

### The real app, end to end

The finished app was started on a throwaway data folder with the microphone muted and silent mode on. All models were loaded and warm 11 s after start. In Chrome: the five screens, the health tests, the routine editor, typed commands in English and Hinglish answered by Claude, the Activity screen with stage times, and the Quit button. This run found a broken script in the web app (the page stayed on "Starting" since A5), which is fixed and now covered by two tests.

Tests: 745 pass, 7 of them with the real models (Whisper, Kokoro, Vosk, Silero, SpeechBrain, OpenCV, and a real Control+C).

## Second improvement run

### 1. Voice breaks and the beep: fixed

Measured with `scripts/long_reply_check.py` (real voice model, speaker code, echo canceller and voice loop; the sound card plays almost silently and the microphone is a made-up room echo):

| | Before | After |
| --- | --- | --- |
| One reply of about a minute: silences over 0.3 s inside the reply | 10 (0.4 to 2.0 s) | 0 |
| The same reply: times the sound card ran empty | about 16 in 80 s | 0 |
| The same reply: cut off by its own voice | yes, near the end | no (it played all 79 s) |
| Chat of 10 turns: silences over 0.3 s inside a reply | 9 of 10 replies | 0 |
| Beeps other than the wake sound | follows every false cut | 0 |

A person speaking over the reply still stops it: a full sentence after about 1 second, a stop word in about 9 tries of 10. Tests: `tests/test_long_reply.py` plays a 60 second reply with the real voice model into a pretend sound card and fails on a silence over 0.3 s or on any beep.

### 2. Phone keeps listening: fixed

One tap starts a conversation that runs on the same voice loop as the laptop. Checked in Chrome against the real app (real speech to text, real AI, real voice), with a pretend microphone that plays computer-made speech files and with the page's sound switched off:

| Check | Result |
| --- | --- |
| One tap, a question, the answer, a follow-up question without a tap | both answered; the follow-up used the first answer |
| Nobody speaks for 6 s after a reply | conversation ends, microphone closed, screen lock released |
| A sentence spoken over the reply | reply stopped after 0.7 s, the new question answered |
| "Stop" spoken over the reply | reply stopped after 0.8 s (4 runs: 2 at first, 4 of 4 after two fixes found by these runs) |
| The browser takes the microphone away | opened again, "listening again", next question answered |
| The connection drops | "Connecting again", back in 1.5 s, next question answered |
| A second tap | conversation ends at once |

Tests: `tests/test_phone_talk.py` (12 tests) runs the conversation over the live connection with a paired phone token.

### 3. Design: done

Checked in Chrome against the real app: the sphere in all its states (idle, listening, thinking as three rings, speaking as ripples, blocked in red, the start-up fly-in with the name), words appearing one by one, the six kinds of answer card with real answers (weather for Kanpur, a timer ring, a to-do list, the battery, web results, a photo with its answer), "clear", the status strip, the camera scan line and the answer over the picture, the Activity timeline, the three colours, the light theme and Reduce motion. Measured on this laptop: 4,200 points at 60 frames a second. At phone width (412 pixels) nothing is wider than the screen on any of the five screens.

Screenshots are in `docs/screenshots/`.

Tests at the end of this run: all pass, the slow ones with the real models included.

## Made ready for a public repository

- Added the MIT licence (`LICENSE`, and a section in the README).
- Checked every commit for keys and tokens before publishing: none. Commits use GitHub's private address.

## Checked without Claude

- Real checks with Claude switched off (2 December 2026). Free only mode: the right action in 30 of 31 live checks (the one miss: the offline model chose "describe" instead of "identify" for a camera question). Auto mode with an invalid Claude key: 12 of 12, answered by Gemini. The spoken path (speech to text, Gemini, voice): 2.3 s from the last word to the first sound (median of 6).
- A second Free only run an hour later, while Gemini answered "high demand" to every request: again 30 of 31, answered by Groq (7) and the offline model (21), at 5 to 15 s per reply.
- Fixed on the way: a stuck service is given up after 12 s instead of 40, a busy free service rests only as long as it asks instead of five minutes, and a service that keeps failing is asked less often.

## The Study

- 1. The scene: the home screen is the drawn study (window, pinboard, clock, shelf, desk, lamp, person, papers, mug, radio, drawer), with what was said and the reply on the front of the desk. The sphere, the glass look and the three colour themes are removed.
- Checked in a headless browser at laptop and phone size with a pretend AI: the room, a reply, a weather card and a timer card, and all four other screens open. All tests pass.
- 2. The person shows the state: idle, listening, thinking, speaking, refused, silent mode and puzzled each have a pose; the lamp, the headset microphone, the radio and the speech bubble follow. The laptop now sends its voice level so the mouth moves with the voice.
- Checked in a headless browser: a picture of every pose, the mouth opening measured against the voice level (it follows it; it moves by itself without one; it is still with Reduce motion). All tests pass.
- 3. Customize character: a panel in Settings with a live preview (outfit, outfit colour, skin tone, hair, hair colour, face shape, glasses, beard, cap), saved on the laptop and shown on every screen and on the phone.
- Checked in a headless browser: the panel changes the room and a second open page at once; the check page drew all 512 drawings and found one real fault (cap over the brows on the round face), now fixed, 0 faults left. All tests pass.
- 4. The window follows real time: the sky, the sun or moon and the wall follow the laptop's clock and blend from one time of day to the next; birds in the morning, a cloud by day, stars at night; rain, snow, fog or clouds from a recent weather report; the wall clock shows the real time; a setting keeps the room at one time of day.
- Checked in a headless browser: pictures of morning, day, sunset and night in the dark and the light room, six kinds of weather, and the night lamp. A test walks through a whole day minute by minute and checks that no colour jumps. All tests pass.
- 5. The objects are the app: the pinboard shows real notes (reminders, routines, done today, refused), a note opens on tap; the papers, camera, padlock, drawer, radio and lamp are real links and buttons with labels, hover and focus styles and keyboard shortcuts; answer cards are papers the person holds up.
- Checked in a headless browser with a pretend AI: a reminder, a routine, three actions and a refused payment appeared as notes, a note opened, every shortcut worked and did nothing while typing, the cards piled up and "clear" removed them. All tests pass.
- 6. The other four screens: Activity is the desk from above with stamped sheets, Camera a viewfinder with the answer on a paper slip, Security a wall of numbered lockers, Settings an open drawer of labelled folders; each has "Back to the study".
- Checked in a headless browser at laptop and phone size, dark and light room: a drawn test photo went through "Choose a photo" and its answer came out on the slip; no screen scrolls sideways. All tests pass.
- 7. Phone: the person, lamp, laptop and window, the pinboard as a row of notes that scrolls sideways, the other objects in the bottom bar with the same drawings, and a layout for a phone on its side; the Start talking button and the conversation are unchanged.
- Checked in a headless browser at 360, 390 and 412 wide, 800 by 380 on its side and 768 by 1024: nothing leaves the screen in any state; a refusal shows its reason under the room. All tests pass.
- 8. Quality: only cheap movement (shift, turn, fade), Reduce motion stops all of it while the poses still change, 4.5 to 1 contrast at every minute of the day in the dark and the light room, all words are real text, no 3D.
- Measured in a headless browser on this laptop: 60 frames a second in every state at laptop size and at phone size with the processor slowed four times; 11,348 pieces of text checked for contrast, none under 4.5 to 1; 14 controls on the home screen, all with a name. All tests pass.
- Pictures: `docs/screenshots/` now holds The Study (four times of day, the seven states, four characters, the other four screens, the phone). The pictures of the old sphere design were removed, and the README describes the new look.
- Not checked by a person yet: the real voice moving the mouth, the look on a real phone, and how the colours feel on the real screen.
