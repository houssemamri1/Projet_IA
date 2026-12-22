from types import SimpleNamespace
from unittest.mock import patch

import pytest

import server


def test_ask_qwen_builds_messages_and_returns_content() -> None:
    response = SimpleNamespace(message=SimpleNamespace(content="Bonjour"))
    client = SimpleNamespace(chat=lambda **kwargs: response)

    with patch.object(server, "_client", return_value=client):
        result = server.ask_qwen(
            "Dis bonjour", system="Réponds en français", temperature=0.1
        )

    assert result == "Bonjour"


def test_ask_qwen_rejects_empty_prompt() -> None:
    with pytest.raises(ValueError, match="prompt"):
        server.ask_qwen("   ")


def test_health_reports_installed_model() -> None:
    tags = SimpleNamespace(models=[SimpleNamespace(model=server.OLLAMA_MODEL)])
    client = SimpleNamespace(list=lambda: tags)

    with patch.object(server, "_client", return_value=client):
        result = server.ollama_health()

    assert result["ok"] is True
    assert result["model_installed"] is True


def test_health_reports_connection_failure() -> None:
    with patch.object(server, "_client", side_effect=ConnectionError("offline")):
        result = server.ollama_health()

    assert result["ok"] is False
    assert "offline" in result["error"]
