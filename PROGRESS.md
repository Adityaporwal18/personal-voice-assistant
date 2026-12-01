# Progress

Two lines per build step (the steps are the build order in section 11 of the plan).

## Step 1: skeleton, settings, provider layer

- Done: project layout, encrypted storage, settings, hardware detection, and the four providers (Claude, Gemini, Groq, Ollama) behind one router with Auto, Paid only, Free only and Offline only modes.
- Tests: 41 pass. Fallback is tested for used-up credit, wrong key, no internet and server errors.

## Step 2: action allowlist, blocklist, confirmation, action log

- Done: the action registry (allowlist), the safety gate, the payment blocklist, yes/no confirmation read in code, the encrypted action log, the brain, a terminal chat, and the first actions (apps, volume, brightness, lock, screenshot, battery, web, files).
- Tests: 148 pass. Unknown actions and payment apps and sites are refused, close and delete wait for "yes", and text from a web page cannot start an action. The real macOS layer was checked with read-only calls.
