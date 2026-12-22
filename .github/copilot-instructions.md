# Project instructions

- This is a Python 3.11+ Model Context Protocol stdio server using the official Python MCP SDK.
- The server exposes `ask_qwen` and `ollama_health` tools backed by the local Ollama API.
- Keep stdout reserved for MCP protocol traffic; use logging to stderr for diagnostics.
- Keep the model configurable through `OLLAMA_MODEL`, defaulting to `qwen3.5:0.8b`.
- Keep the Ollama endpoint configurable through `OLLAMA_HOST`, defaulting to `http://127.0.0.1:11434`.
- Add or update tests under `tests/` when changing tool behavior.
- Refer to the official Python SDK documentation: https://py.sdk.modelcontextprotocol.io/
- Refer to the server execution guide: https://py.sdk.modelcontextprotocol.io/run/
- Refer to the SDK source and examples: https://github.com/modelcontextprotocol/python-sdk
