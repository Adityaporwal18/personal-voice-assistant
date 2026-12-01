
Personal Voice Assistant: Full Project Plan
1 Dec 2026 · @Aditya Porwal

1. Goal and scope
   A personal voice assistant with no fixed character name, which you can name yourself later, that runs on your laptop, understands English and Hinglish, speaks in a natural voice, controls the laptop, recognises things through the camera, and can be used from an Android phone. Everything uses free tools plus the monthly API credit included in your Claude plan.
   It will do
   • Wake up when you say "Hey Assistant" or the name you gave it, and listen to one command at a time.
   • Understand English, Hindi and mixed Hinglish sentences.
   • Reply by voice in a human-sounding voice, in the language you spoke.
   • Carry out laptop actions from a fixed list (section 4).
   • Look through the camera and tell you what it sees or read text.
   • Obey only your voice.
   It will never do
   • Payments, UPI, banking or shopping checkout of any kind.
   • Run raw commands that the AI invents by itself.
   • Listen or record when the wake word has not been said.
   • Delete files or send messages without asking you first.
2. How it works
   Every command goes through the same seven steps, and a full round trip should take 2 to 4 seconds.
3. Wake word. A tiny offline model listens only for the assistant's name, by default "Hey Assistant". Nothing else is processed until it hears it.
4. Voice check. The first second of your speech is compared with your saved voice print. A stranger's voice stops here.
5. Speech to text. Your command is turned into text, with Hindi and English words kept as you said them.
6. Brain. The text goes to the AI model with the list of allowed actions. It answers with either a spoken reply or "call this action with these details".
7. Safety gate. The action is checked against the allowlist and blocklist. Risky actions ask you to confirm.
8. Action. Your own Python function runs the action on the laptop and returns the result.
9. Voice reply. The answer is turned into speech and played. The UI shows the transcript and the action taken.
   The camera joins at step 4: when you say "what is this?", one photo is taken and sent to the brain with your question.
10. Tech stack
    Every part has a free tool, and the heavy parts have an offline option so the assistant still works without internet.
    Part
    Main choice
    Backup or offline option
    Why
    Language
    Python 3.11+

Most voice and AI libraries are Python
Wake word
openWakeWord
Porcupine free tier
Offline, light on CPU
Voice lock
SpeechBrain speaker verification
Resemblyzer
Compares a voice with your saved voice print
Speech to text
faster-whisper with a Hinglish model (Shunya Labs or Trelis)
Groq free Whisper API
Plain Whisper is weak on mixed Hindi-English
Brain
Claude API, paid by your plan's monthly credit: Haiku for normal commands, Sonnet for harder questions
Gemini Flash free tier, then Groq free tier, then Ollama offline
Picks the right action more reliably than the free models, and the credit covers it
Voice
Kokoro
svara-TTS for a more Indian sound
Natural voice that runs on a normal laptop
Camera
OpenCV to capture, Claude vision to understand
Gemini Flash vision, or a small local vision model in Ollama
One call covers objects, text and scenes
Backend
FastAPI with WebSockets

Laptop UI and phone app talk to the same server
App UI
Flutter
Tauri for laptop only
One codebase for Windows and Android
Storage
SQLite, encrypted

History, settings and voice print stay on the laptop
Phone link
Tailscale
EC2 relay (section 6)
Phone reaches the laptop from anywhere, free
Two choices depend on your laptop. With 8 GB RAM and no GPU, use the small Whisper model and Kokoro. With 16 GB RAM or a GPU, you can use the larger Hinglish model and svara-TTS.
4. Features
The first version has 23 actions in six groups. Each action is one Python function that you write, and the AI can only pick from this list.
Group
Actions
Example command
Apps and system
Open or close an app, volume, brightness, lock screen, screenshot, battery status
"Hey Assistant, Chrome khol do"
Web and info
Web search, open a site, weather, news headlines, YouTube play
"Aaj ka weather kya hai?"
Files
Find a file, open a folder, create a note
"Mera resume dhundho"
Daily use
Reminder, alarm, timer, to-do list, send a WhatsApp message (with confirmation)
"Remind me at 6 to call mom"
Camera
Describe what it sees, read text from paper or screen, identify an object
"Yeh kya hai?"
Screen
Take a screenshot and explain what is on it, such as an error message or a page
"Yeh error kya bol raha hai?"
Custom name. The assistant's name is a setting, with the general wake phrase "Hey Assistant" as the default. You can rename it to anything, such as "Orion", "Zara" or a Hindi name. Changing the name does three things: it loads a wake word model for the new name, the assistant introduces itself with that name, and the app title changes. A new wake word model is made in one of two ways: train one with openWakeWord's free training notebook (about an hour, done once per name), or type the name into the Porcupine console and download the model (a few minutes, free for personal use). Names with two or three clear syllables work best. Very short or common words cause false wake-ups.
Conversation feel. Replies are streamed, so it starts speaking the first sentence while the rest is still being written. Saying the name followed by "stop" cuts it off mid-sentence.
Languages. You can speak English, Hindi or Hinglish in the same sentence. The assistant replies in the language you used. Other languages can be understood through Whisper, but the voice reply quality will be lower outside English and Hindi.
Memory. It remembers the last few turns of the conversation, plus facts you ask it to remember ("my college is X"), stored in the local database.
Later versions. A daily briefing, custom routines such as "study mode", an intruder alert with a photo sent to your phone, and clipboard help are good additions after version 1 works. Email, calendar, smart home and a cloned voice are better left for version 2.
5. Security design
Security has seven layers, so one failure does not give a stranger control of your laptop.
Layer
What it does
How it is built
Voice lock
Only your voice can give commands
Record 5 to 10 sample sentences once. Each command is compared with that voice print
PIN fallback
Lets you in when your voice is not recognised (cold, noisy room)
4 to 6 digit PIN typed in the app
Action allowlist
The AI can only call functions from section 4
The brain returns an action name. Code refuses any name not in the list
Payment block
No money actions, ever
No payment function exists. Banking, UPI and wallet apps and sites are on a blocklist in code
Confirmation
Stops mistakes on risky actions
Deleting, sending a message and closing unsaved apps need a spoken "yes"
Local encrypted storage
Protects keys, history and voice print
API keys in the OS keychain, database encrypted, nothing uploaded
Face unlock
Checks on the webcam that it is you before sensitive actions
Save a few photos of your face once. A free face recognition library compares the live camera image with them
Three more rules apply to the network side:
• The laptop server accepts connections only from your own devices on Tailscale, never from the open internet.
• The phone app must send a secret token with every request.
• Every action is written to a log with the time, so you can check what the assistant did.
Known weak points. A recording of your voice can fool a simple voice lock, so sensitive actions also ask for confirmation. Text read by the camera or found on a web page could contain hidden instructions, so content from outside is never allowed to trigger an action by itself.
Privacy. Free cloud AI tiers may use what you send to improve their products. Keep private commands on the offline Ollama model, and add a spoken "private mode" switch that forces offline use.
6. Laptop and Android setup
The laptop is the brain and the Android app is a remote for it. The phone does not run any heavy model.
On the laptop
• The Python backend runs all seven steps from section 2.
• The desktop app shows the UI and uses the laptop mic, speaker and webcam.
• It starts with the laptop and sits in the system tray.
On the phone
• The Flutter app records your voice and can take a photo.
• It sends them to the laptop backend and plays the spoken reply.
• Laptop actions still happen on the laptop ("Hey Assistant, laptop lock kar do" from another room).
How the phone reaches the laptop
Option
Works when
Cost
Use it
Same Wi-Fi
Phone and laptop are at home together
Free
First test of the phone app
Tailscale
Anywhere, as long as the laptop is on
Free for personal use
Main plan
EC2 relay
Anywhere, even with the laptop off (chat and camera only, no laptop actions)
About 6 months on free AWS credits, then roughly $12 a month
Optional, later
The EC2 relay is a small t3.micro server running FastAPI. It only passes the phone's audio to the free cloud AI services, so no heavy model runs on it. Details of the AWS free plan are on the AWS Free Tier page.
7. App design
The app has five screens built around one animated orb, in a dark sci-fi style with a single accent colour.
Screen
What is on it
Home
A glowing orb in the centre that changes with the state: idle (slow pulse), listening (reacts to your voice), thinking (spinning rings), speaking (waveform). Live transcript under it
Activity
Timeline of commands and the action taken for each, with success or blocked status
Camera
Live camera view, capture button, and the answer shown over the image
Security
Voice enrolment, PIN, private mode switch, list of connected devices, action log
Settings
Assistant name, voice choice, language, wake word sensitivity, which AI provider to use, the action list with on/off switches
Visual style
• Dark background, one accent colour (cyan or amber), thin glowing lines.
• Small system panels at the edges: time, battery, CPU, internet, online or offline mode.
• Smooth animation between orb states, and a short sound when it wakes.
• Same layout on phone and laptop, with the panels hidden on the small screen.
The orb and panels are drawn with Flutter's CustomPainter and animation tools, so no paid design asset is needed. Build a plain version of each screen first and add the animation after the features work.
8. Build phases
There are eight phases, and each one ends with something you can run and show. The times are rough estimates for 1 to 2 hours a day with basic Python, about 9 to 12 weeks in total.

1. Setup (2 to 3 days). Install Python, create the project folder, link the monthly API credit in Claude's billing settings and create a Claude API key, get free backup keys for Gemini and Groq, put the code on GitHub.
   ◦ Done when: a test script prints a reply from Claude.
2. Text brain with actions (1 week). A chat in the terminal where you type a command and the AI picks one of five actions (open app, web search, volume, screenshot, note).
   ◦ Done when: typing "open chrome" opens Chrome, and an unknown action is refused.
3. Voice in and out (1 to 2 weeks). Add the mic, the Hinglish speech-to-text model and the Kokoro voice.
   ◦ Done when: you speak a Hinglish command and hear a spoken reply in under 4 seconds.
4. Wake word and security (1 to 2 weeks). Add "Hey Assistant" detection (or the name you choose), voice enrolment, voice lock, face unlock, PIN, confirmation step, payment blocklist and the action log.
   ◦ Done when: a friend's voice is rejected and "delete this file" asks for confirmation.
5. Camera (1 week). Capture a photo on command and send it to the vision model.
   ◦ Done when: it names an object you hold up and reads a line of printed text.
6. More actions and memory (1 to 2 weeks). Finish the list in section 4, add screen understanding, reminders, conversation memory, streamed replies, the stop command and the offline Ollama fallback.
   ◦ Done when: all 23 actions pass a test, saying "stop" cuts off a reply, and it still answers with Wi-Fi off.
7. Desktop app UI (2 weeks). Move the backend behind FastAPI, then build the five screens and the orb in Flutter.
   ◦ Done when: the whole assistant is used from the app with no terminal open.
8. Android app (2 weeks). Build the same Flutter app for Android, connect over Wi-Fi first and then over Tailscale.
   ◦ Done when: a command spoken into the phone outside your home locks the laptop.
   The optional EC2 relay comes after phase 8. Do the phases in this order, because each one depends on the one before it.
9. Costs and free limits
   The main plan adds no cost beyond the Claude plan you already pay for. The only extra paid item is the optional EC2 relay after its free period.
   Item
   Cost
   Limit to know
   Wake word, speech to text, voice, Ollama
   Free forever
   Run on your laptop, limited only by its RAM and speed
   Gemini Flash API
   Free tier
   Daily request limit, enough for one person. Limits change often, check Google AI Studio
   Groq API
   Free tier
   Daily request limit per model. Used as backup and for fast speech to text
   Flutter, FastAPI, SQLite, OpenCV
   Free, open source
   None
   Tailscale
   Free for personal use
   None for this project
   EC2 relay (optional)
   $100 to $200 AWS credits for new accounts
   Free plan ends after 6 months or when credits run out. A t3.micro running all day then costs roughly $12 a month
   Claude API (main brain and vision)
   Monthly API credit included with the Claude plan
   Must be linked once in Settings > Billing. Refills every billing cycle, unused credit expires, and requests stop when it runs out, with no charge. Roughly 80,000 Haiku commands or 25,000 Sonnet commands a month, far more than one person uses
   To stay inside the free limits, the code tries Claude first, switches to Gemini and then Groq if the credit runs out or you leave the plan, and falls back to offline Ollama when there is no internet.
   Switching between paid and free. You can move the assistant off the paid Claude API at any time, in three ways.
   Way
   What you do
   What happens
   Automatic
   Nothing
   If a Claude request fails (credit used up, key removed, plan ended, service down), the same command is retried on Gemini, then Groq, then Ollama. You hear the answer a little later and the app shows which one answered
   Settings switch
   Pick a mode in Settings: Auto, Paid only, Free only, or Offline only
   Free only never calls Claude, so nothing is spent. Offline only uses no internet at all
   Voice command
   Say "switch to free mode" or "switch to offline mode"
   Same as the settings switch, and it stays until you change it back
   This works because the code talks to every AI service through one small "provider" layer. Each service (Claude, Gemini, Groq, Ollama) is one file with the same three functions: answer a command, pick an action, and describe an image. Adding or removing a service later is one file and one line in the settings, with no change to the rest of the app.
   The free models pick the wrong action more often than Claude, so in Free only mode the assistant repeats back what it is about to do for more kinds of actions.
10. Risks and open questions
    Nine things could slow the project or work worse than expected, and each has a fallback.
    Risk
    Fallback
    Laptop too slow for local speech models
    Use Groq's free Whisper API for speech to text and keep only the wake word and voice local
    Hinglish is misheard
    Try the second Hinglish model, add a list of your common words and app names, show the transcript so you can spot errors
    Voice still sounds robotic in Hindi
    Switch from Kokoro to svara-TTS, or use an English-accented voice for English and svara for Hindi
    A free API limit is cut
    The fallback chain in section 9 keeps it working
    Android app is harder than expected
    Ship a simple web page served by the laptop that works in the phone browser first
    Voice lock is fooled by a recording, or rejects you in a noisy room
    Treat it as a filter only. Face unlock, the PIN and confirmations protect sensitive actions
    Replies take 3 to 6 seconds on a laptop without a GPU
    Streamed replies cut the wait before it starts speaking. Use the cloud speech API if local is too slow
    Android stops apps from listening in the background, so the wake word will not work on the phone
    Press a button in the phone app to talk. The wake word stays a laptop feature
    WhatsApp messaging breaks when WhatsApp Web changes, because personal accounts have no free official API
    Keep it as an optional action that can be switched off. The rest of the assistant does not depend on it
    Please check and answer before we start
    [ ] Laptop RAM, processor, and whether it has a graphics card
    [ ] Windows, Linux or Mac
    [ ] Your Python level: beginner, some projects, or comfortable
    [ ] Is this for college (deadline?) or a personal project
    [ ] Should it work from the phone when the laptop is off (decides the EC2 relay)
    [ ] Male or female voice, and the name it should answer to
    [ ] Anything in sections 1 and 4 to add or remove
11. Build brief for Claude
    This section is written for the Claude coding agent that builds the project. Give it this whole document. Where this section differs from an earlier one, this section wins for version 1.
    How to work
    • Build the whole of version 1 in one run. Do not stop to ask for approval between phases.
    • Where the plan gives a main choice and a backup, take the main choice. Where the plan is silent, take the simplest option that works and write one line about it in DECISIONS.md.
    • Stop and ask only for things the user alone can do: pasting API keys, allowing the mic and camera, recording voice samples and face photos.
    • If a step is blocked, leave a clear stub, add it to TODO.md, and continue with the next step.
    • After each phase: run the tests, commit to git, and add two lines to PROGRESS.md.
    • Never write outside the project folder, and never commit keys. Keys go in .env, with a .env.example in the repo.
    Decisions already made
    Question
    Decision for version 1
    Laptop hardware and OS
    Detect them first (OS, RAM, CPU, GPU) and choose model sizes to fit. Do not ask
    Default AI mode
    Auto, and every feature must also pass its tests in Free only mode, because the paid credit ends when the Claude plan ends
    Wake phrase
    "Hey Assistant", stored as one setting. Detect it with a small offline keyword spotter limited to that phrase (Vosk with a restricted word list), so any name works with no training. A push-to-talk hotkey is always available. openWakeWord is a later upgrade
    App UI
    A web app served by the FastAPI backend, opened in the laptop browser and installable on Android as a home-screen app. Flutter (section 3) moves to version 2. This removes the Android build tools from version 1
    Phone link
    Same Wi-Fi first, with setup notes for Tailscale in the README. No EC2
    Voice
    Kokoro, one English voice and one Hindi voice, picked by the language of the reply
    WhatsApp action
    Leave out of version 1
    Language of code and docs
    Python 3.11+, comments and README in simple English
    Build order
12. Project skeleton, settings file, provider layer (Claude, Gemini, Groq, Ollama) with the automatic fallback and the mode switch from section 9.
13. Action allowlist with the first ten laptop actions, the payment blocklist, the confirmation step and the action log.
14. Voice loop: mic, speech to text, streamed reply, voice output, stop command.
15. Wake phrase and push-to-talk.
16. Web UI: home screen with the orb and live transcript, then activity, camera, security and settings screens.
17. Camera and screen understanding.
18. Voice lock, face unlock and PIN.
19. Remaining actions, reminders and memory.
20. Phone access, README with setup and run steps, and a final test of every action in both Auto and Free only mode.
    Rules that must not be relaxed for speed
    • The AI can only trigger functions in the allowlist. It never runs shell commands it wrote.
    • No payment, banking or UPI function exists, and the blocklist is enforced in code.
    • Deleting, sending and closing unsaved work always ask for confirmation.
    • The server listens only on the local network or Tailscale and requires a token.
    What the user must do
    [ ] Create API keys: Claude Console, Google AI Studio (Gemini) and Groq
    [ ] Link the monthly API credit in Claude Settings > Billing before the plan ends
    [ ] Allow mic and camera access when asked
    [ ] Record the voice samples and face photos during setup
    [ ] Speak ten test commands in English and Hinglish and report any that fail
    Sources
    • Shunya Labs Hinglish speech model
    • Trelis Whisper Hinglish model
    • svara-TTS for Indian languages
    • Open source text-to-speech guide 2026
    • Free AI APIs, October 2026
    • AWS Free Tier FAQs and AWS Free Tier terms
    • Monthly API credits for Max, Ultra, and Team plans
    Tool choices and free limits are from web searches on 1 December 2026. The time estimates and the monthly EC2 cost are my own rough estimates.
