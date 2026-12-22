import json
from types import SimpleNamespace

import pytest

from src.ollama_client import InvalidModelResponseError, OllamaClient


class Session:
    def __init__(self, response: str) -> None:
        self.response = response
        self.last_payload = None

    def post(self, url, json, timeout):
        self.last_payload = json
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"response": self.response},
        )


def test_generate_requests_json_format() -> None:
    session = Session(json.dumps({"invoice_number": "A-1"}))
    client = OllamaClient("http://localhost:11434", "qwen2.5:0.5b", session=session)  # type: ignore[arg-type]
    result = client.extract_invoice("invoice", system="system")
    assert result["invoice_number"] == "A-1"
    assert session.last_payload["format"] == "json"
    assert session.last_payload["stream"] is False


def test_invalid_model_json_is_rejected() -> None:
    client = OllamaClient("http://localhost:11434", "model", session=Session("not json"))  # type: ignore[arg-type]
    with pytest.raises(InvalidModelResponseError):
        client.extract_invoice("invoice", system="system")
