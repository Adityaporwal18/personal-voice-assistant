# Progress

Two lines per build step (the steps are the build order in section 11 of the plan).

## Step 1: skeleton, settings, provider layer

- Done: project layout, encrypted storage, settings, hardware detection, and the four providers (Claude, Gemini, Groq, Ollama) behind one router with Auto, Paid only, Free only and Offline only modes.
- Tests: 41 pass. Fallback is tested for used-up credit, wrong key, no internet and server errors.
