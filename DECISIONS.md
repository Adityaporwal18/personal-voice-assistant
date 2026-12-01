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
