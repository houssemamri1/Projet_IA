"""Central configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings for the invoice processing pipeline."""

    base_dir: Path
    invoice_dir: Path
    output_dir: Path
    log_dir: Path
    ollama_host: str
    ollama_model: str
    ollama_timeout: int
    ollama_max_retries: int
    tesseract_cmd: str | None
    ocr_language: str
    min_text_chars: int
    max_prompt_chars: int
    decimal_tolerance: str
    ocr_engine: str
    rag_index_dir: Path
    rag_embedding_model: str
    rag_top_k: int

    @classmethod
    def load(cls, base_dir: Path | None = None) -> "Settings":
        root = (base_dir or Path(__file__).resolve().parents[1]).resolve()
        load_dotenv(root / ".env")
        return cls(
            base_dir=root,
            invoice_dir=_path(root, "INVOICE_DIR", "factures"),
            output_dir=_path(root, "OUTPUT_DIR", "output"),
            log_dir=_path(root, "LOG_DIR", "logs"),
            ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:0.5b"),
            ollama_timeout=int(os.getenv("OLLAMA_TIMEOUT", "180")),
            ollama_max_retries=max(0, int(os.getenv("OLLAMA_MAX_RETRIES", "1"))),
            tesseract_cmd=os.getenv("TESSERACT_CMD") or None,
            ocr_language=os.getenv("OCR_LANGUAGE", "fra+eng"),
            min_text_chars=max(1, int(os.getenv("MIN_TEXT_CHARS", "50"))),
            max_prompt_chars=max(1000, int(os.getenv("MAX_PROMPT_CHARS", "24000"))),
            decimal_tolerance=os.getenv("DECIMAL_TOLERANCE", "0.01"),
            ocr_engine=os.getenv("OCR_ENGINE", "paddleocr").strip().lower(),
            rag_index_dir=_path(root, "RAG_INDEX_DIR", "output/.rag_index"),
            rag_embedding_model=os.getenv("RAG_EMBEDDING_MODEL", "nomic-embed-text"),
            rag_top_k=max(1, int(os.getenv("RAG_TOP_K", "5"))),
        )

    def ensure_directories(self) -> None:
        self.invoice_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


def _path(root: Path, variable: str, default: str) -> Path:
    value = Path(os.getenv(variable, default))
    return value if value.is_absolute() else root / value
