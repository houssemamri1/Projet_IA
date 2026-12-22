"""Command-line entry point for local invoice automation."""

from __future__ import annotations

import logging
import sys
from collections import Counter
from pathlib import Path

from src.config import Settings
from src.file_manager import FileManager, OutputExistsError
from src.invoice_processor import InvoiceProcessor
from src.ollama_client import OllamaClient, OllamaClientError


def configure_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[
            logging.FileHandler(log_dir / "invoice_automation.log", encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


def run() -> int:
    settings = Settings.load()
    settings.ensure_directories()
    configure_logging(settings.log_dir)
    logger = logging.getLogger("invoice-automation")

    client = OllamaClient(
        settings.ollama_host,
        settings.ollama_model,
        timeout=settings.ollama_timeout,
        max_retries=settings.ollama_max_retries,
    )
    available, health_message = client.health()
    logger.info(health_message)
    if not available:
        logger.error("Cannot start processing: %s", health_message)
        print(f"ERROR: {health_message}")
        return 2

    files = FileManager(settings.invoice_dir, settings.output_dir)
    processor = InvoiceProcessor(settings, client, files)
    pdfs = files.pdf_files()
    summary: Counter[str] = Counter()
    if not pdfs:
        print(f"No PDF found in {settings.invoice_dir}")
        return 0

    for pdf_path in pdfs:
        try:
            result = processor.process(pdf_path)
            summary[result.status] += 1
            if result.status == "processed":
                print(f"OK       {pdf_path.name} -> {result.output}")
            else:
                print(f"SKIPPED  {pdf_path.name}: {result.message}")
        except (OllamaClientError, OutputExistsError) as exc:
            summary["failed"] += 1
            logger.exception("Expected processing failure for %s", pdf_path.name)
            print(f"ERROR    {pdf_path.name}: {exc}")
        except Exception:
            summary["failed"] += 1
            logger.exception("Unexpected processing failure for %s", pdf_path.name)
            print(f"ERROR    {pdf_path.name}: see logs/invoice_automation.log")

    print(
        f"Summary: processed={summary['processed']} "
        f"skipped={summary['skipped']} failed={summary['failed']}"
    )
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(run())
