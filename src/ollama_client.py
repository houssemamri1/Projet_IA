"""Requests-based client for the local Ollama generate API."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

LOGGER = logging.getLogger(__name__)


class OllamaClientError(RuntimeError):
    """Base error for local model communication."""


class OllamaUnavailableError(OllamaClientError):
    """Ollama is not reachable or the model is unavailable."""


class InvalidModelResponseError(OllamaClientError):
    """The model response is not valid JSON data."""


class OllamaClient:
    """Small configurable client around Ollama's HTTP generate endpoint."""

    def __init__(
        self,
        host: str,
        model: str,
        *,
        timeout: int = 180,
        max_retries: int = 1,
        session: requests.Session | None = None,
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()

    def health(self) -> tuple[bool, str]:
        """Return Ollama API status and installed-model status."""
        try:
            response = self.session.get(f"{self.host}/api/tags", timeout=min(10, self.timeout))
            response.raise_for_status()
            names = {item.get("name") for item in response.json().get("models", [])}
        except (requests.RequestException, ValueError) as exc:
            return False, f"Ollama is unavailable at {self.host}: {exc}"
        if self.model not in names:
            return False, f"Model '{self.model}' is not installed (run: ollama pull {self.model})"
        return True, f"Ollama is ready with '{self.model}'"

    def extract_invoice(self, prompt: str, *, system: str) -> dict[str, Any]:
        """Generate a JSON-only response and decode it defensively."""
        payload = {
            "model": self.model,
            "system": system,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "seed": 7, "num_ctx": 4096, "num_predict": 900, "repeat_penalty": 1.35, "repeat_last_n": 128, "num_batch": 256},
        }
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.post(
                    f"{self.host}/api/generate", json=payload, timeout=self.timeout
                )
                response.raise_for_status()
                body = response.json()
                raw = body.get("response")
                if not isinstance(raw, str) or not raw.strip():
                    raise InvalidModelResponseError("Ollama returned an empty 'response'.")
                parsed, end = json.JSONDecoder().raw_decode(raw.strip())
                if not isinstance(parsed, dict):
                    raise InvalidModelResponseError("The model response must be a JSON object.")
                return parsed
            except json.JSONDecodeError as exc:
                raise InvalidModelResponseError(f"Invalid JSON returned by Ollama: {exc}") from exc
            except InvalidModelResponseError:
                raise
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = 2**attempt
                    LOGGER.warning("Ollama call failed; retrying in %s seconds", delay)
                    time.sleep(delay)
        raise OllamaUnavailableError(
            f"Could not reach or use Ollama at {self.host}: {last_error}"
        )
