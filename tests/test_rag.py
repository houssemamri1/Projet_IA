import json
from pathlib import Path
from unittest.mock import patch

from src import rag
from src.config import Settings


def _write_invoice(output_dir: Path, name: str, *, number: str, sha256: str, total_ttc: float = 100.0) -> None:
    payload = {
        "invoice": {"number": number, "date": "2026-01-01", "due_date": "2026-02-01"},
        "supplier": {"name": "ACME", "siret": "123"},
        "customer": {"name": "Client SA"},
        "totals": {"subtotal_ht": 80.0, "vat": 20.0, "total_ttc": total_ttc, "amount_due": total_ttc},
        "lines": [{"description": "Ligne 1", "agency_code": "A1", "amount_ht": 80.0, "item_count": 1}],
        "source": {"sha256": sha256},
    }
    (output_dir / name).write_text(json.dumps(payload), encoding="utf-8")


def _settings(tmp_path: Path) -> Settings:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    return Settings(
        base_dir=tmp_path,
        invoice_dir=tmp_path / "factures",
        output_dir=output_dir,
        log_dir=tmp_path / "logs",
        ollama_host="http://127.0.0.1:11434",
        ollama_model="qwen2.5:0.5b",
        ollama_timeout=180,
        ollama_max_retries=1,
        tesseract_cmd=None,
        ocr_language="fra+eng",
        min_text_chars=50,
        max_prompt_chars=24000,
        decimal_tolerance="0.01",
        ocr_engine="paddleocr",
        rag_index_dir=tmp_path / "rag_index",
        rag_embedding_model="nomic-embed-text",
        rag_top_k=5,
    )


def test_load_invoice_documents_flattens_fields(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _write_invoice(settings.output_dir, "a.json", number="A-1", sha256="hash-a")

    documents = rag.load_invoice_documents(settings.output_dir)

    assert len(documents) == 1
    assert documents[0].metadata == {
        "filename": "a.json",
        "invoice_number": "A-1",
        "invoice_date": "2026-01-01",
        "supplier": "ACME",
        "total_ttc": 100.0,
        "sha256": "hash-a",
    }
    assert "A-1" in documents[0].page_content
    assert "ACME" in documents[0].page_content


def test_load_invoice_documents_skips_known_hashes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _write_invoice(settings.output_dir, "a.json", number="A-1", sha256="hash-a")
    _write_invoice(settings.output_dir, "b.json", number="B-1", sha256="hash-b")

    documents = rag.load_invoice_documents(settings.output_dir, skip_hashes={"hash-a"})

    assert [doc.metadata["filename"] for doc in documents] == ["b.json"]


def test_reindex_and_ask_invoices_roundtrip(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _write_invoice(settings.output_dir, "a.json", number="A-1", sha256="hash-a", total_ttc=150.0)

    fake_vector = [0.1, 0.2, 0.3]

    class FakeEmbeddings:
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [fake_vector for _ in texts]

        def embed_query(self, text: str) -> list[float]:
            return fake_vector

    class FakeResponse:
        content = "La facture A-1 totalise 150.0 TTC (source: a.json)."

    class FakeChat:
        def __init__(self, **kwargs: object) -> None:
            pass

        def invoke(self, messages: list[object]) -> FakeResponse:
            return FakeResponse()

    with patch.object(rag, "embeddings", return_value=FakeEmbeddings()), patch.object(rag, "ChatOllama", FakeChat):
        result = rag.ask_invoices("Quel est le montant TTC de la facture A-1 ?", settings)

    assert result["sources"] == ["a.json"]
    assert "150.0" in result["answer"]
    assert json.loads((settings.rag_index_dir / "indexed_sha256.json").read_text(encoding="utf-8")) == ["hash-a"]


def test_ask_invoices_without_index_returns_no_match(tmp_path: Path) -> None:
    settings = _settings(tmp_path)

    class FakeEmbeddings:
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return []

        def embed_query(self, text: str) -> list[float]:
            return [0.0]

    with patch.object(rag, "embeddings", return_value=FakeEmbeddings()):
        result = rag.ask_invoices("Une question quelconque", settings)

    assert result["sources"] == []
    assert "Aucune facture" in result["answer"]
