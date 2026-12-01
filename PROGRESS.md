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

## Part A: fixes

- A1 Camera language: done. Camera and screen answers follow the last command's language, with an Auto / English / Hindi switch on the Camera screen. Real check: Claude read a test picture and answered in Hindi.
- A2 Waiting times: done. 8 s for the first word, 1.5 s pause ends a command, 6 s follow-up listening, all three in Settings.
- A3 Be quiet: done. Echo cancellation, barge-in, stop words and silent mode with a mute sign. Real check on this laptop's speakers and microphone at full volume: a 19 s reply played without interrupting itself, and a second voice stopped it and was recorded.
- A4 QR code: done. Checked in Chrome at laptop width, at 360 px and 300 px wide, and in a short window.
- A5 Shutdown: done. Reproduced the hang (still running 8 s after Control+C while speaking), and after the fix the app stopped in 0.4 s in the same situation. Tests: 430 pass.
