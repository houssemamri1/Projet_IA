"""MCP stdio server backed by a local Ollama model."""

from __future__ import annotations

import os
from typing import Any

from mcp.server import MCPServer
from ollama import Client, ResponseError

from src.config import Settings
from src.rag import ask_invoices as _ask_invoices
from src.rag import reindex_invoices as _reindex_invoices

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.5:0.8b")

_settings = Settings.load()

mcp = MCPServer(
    "qwen-ollama",
    instructions=(
        "Ask the locally running Ollama model qwen3.5:0.8b for concise answers. "
        "Use ollama_health first if model requests fail. "
        "Use ask_invoices to answer questions about already-processed invoices (output/*.json)."
    ),
)


def _client() -> Client:
    return Client(host=OLLAMA_HOST)


def _message_content(response: Any) -> str:
    content = response.message.content
    if not content:
        raise RuntimeError("Ollama returned an empty response")
    return content


@mcp.tool()
def ask_qwen(prompt: str, system: str = "", temperature: float = 0.2) -> str:
    """Ask the configured local Ollama model a question and return its answer."""
    if not prompt.strip():
        raise ValueError("prompt must not be empty")
    if not 0 <= temperature <= 2:
        raise ValueError("temperature must be between 0 and 2")

    messages: list[dict[str, str]] = []
    if system.strip():
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    try:
        response = _client().chat(
            model=OLLAMA_MODEL,
            messages=messages,
            options={"temperature": temperature},
        )
    except ResponseError as exc:
        raise RuntimeError(f"Ollama could not run {OLLAMA_MODEL}: {exc}") from exc
    except Exception as exc:
        raise RuntimeError(
            f"Could not connect to Ollama at {OLLAMA_HOST}. "
            "Start Ollama and verify the model with 'ollama list'."
        ) from exc

    return _message_content(response)


@mcp.tool()
def ollama_health() -> dict[str, Any]:
    """Check the local Ollama API and whether the configured model is installed."""
    try:
        tags = _client().list()
    except Exception as exc:
        return {
            "ok": False,
            "host": OLLAMA_HOST,
            "model": OLLAMA_MODEL,
            "error": str(exc),
        }

    names = [model.model for model in tags.models]
    return {
        "ok": True,
        "host": OLLAMA_HOST,
        "model": OLLAMA_MODEL,
        "model_installed": OLLAMA_MODEL in names,
        "models": names,
    }


@mcp.tool()
def ask_invoices(question: str) -> dict[str, Any]:
    """Answer a question about already-processed invoices (output/*.json) using local RAG."""
    return _ask_invoices(question, _settings)


@mcp.tool()
def reindex_invoices() -> dict[str, Any]:
    """Embed newly processed invoices into the local FAISS index without rereading unchanged ones."""
    return _reindex_invoices(_settings)


if __name__ == "__main__":
    mcp.run()
