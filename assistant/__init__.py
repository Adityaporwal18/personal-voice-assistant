"""Personal Voice Assistant, version 1.

The package is split into small parts:

- config, crypto, db, settings: storage and settings
- providers: the AI services (Claude, Gemini, Groq, Ollama) and the fallback
- actions: the fixed list of things the assistant is allowed to do
- safety: the gate every action must pass
- brain: turns one command into a reply and actions
- audio: microphone, speech to text, voice output, wake phrase
- security: voice lock, face unlock, PIN, phone devices
- server: the FastAPI backend and the web app
"""

__version__ = "1.0.0"
