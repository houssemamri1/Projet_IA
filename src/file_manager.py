"""PDF discovery, duplicate detection, processing registry and safe JSON output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

STATE_FILENAME = ".processed.json"


class OutputExistsError(FileExistsError):
    """The generated output path already exists."""


class FileManager:
    """Coordinate file identity, duplicate invoices and atomic outputs."""

    def __init__(self, invoice_dir: Path, output_dir: Path) -> None:
        self.invoice_dir = invoice_dir
        self.output_dir = output_dir
        self.state_path = output_dir / STATE_FILENAME

    def pdf_files(self) -> list[Path]:
        return sorted(
            path for path in self.invoice_dir.iterdir() if path.is_file() and path.suffix.lower() == ".pdf"
        )

    def sha256(self, pdf_path: Path) -> str:
        digest = hashlib.sha256()
        with pdf_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def load_state(self) -> dict[str, str]:
        if not self.state_path.exists():
            return {}
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            hashes = payload.get("processed_sha256", {})
            return hashes if isinstance(hashes, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def is_processed(self, file_hash: str) -> bool:
        if file_hash in self.load_state():
            return True
        for path in self.output_dir.glob("*.json"):
            if path.name == STATE_FILENAME:
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                source = payload.get("source") if isinstance(payload, dict) else None
                if isinstance(source, dict) and source.get("sha256") == file_hash:
                    return True
            except (OSError, json.JSONDecodeError, AttributeError):
                continue
        return False

    def mark_processed(self, file_hash: str, output_name: str) -> None:
        state = self.load_state()
        state[file_hash] = output_name
        self._atomic_json(self.state_path, {"processed_sha256": state}, overwrite=True)

    def existing_invoice_keys(self) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        for path in self.output_dir.glob("*.json"):
            if path.name == STATE_FILENAME:
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                key = invoice_key(payload)
                if key != ("", ""):
                    keys.add(key)
            except (OSError, json.JSONDecodeError, AttributeError):
                continue
        return keys

    def is_duplicate_invoice(self, invoice_number: str | None, supplier_name: str | None) -> bool:
        key = invoice_key({"invoice": {"number": invoice_number}, "supplier": {"name": supplier_name}})
        return key != ("", "") and key in self.existing_invoice_keys()

    def output_path_for(self, invoice_path: Path) -> Path:
        return self.output_dir / f"{safe_stem(invoice_path.stem)}.json"

    def write_invoice(self, output_path: Path, payload: dict[str, Any]) -> None:
        if output_path.exists():
            raise OutputExistsError(f"Refusing to overwrite existing output: {output_path}")
        self._atomic_json(output_path, payload)

    @staticmethod
    def _atomic_json(path: Path, payload: dict[str, Any], overwrite: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.write("\n")
            if not overwrite:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    raise OutputExistsError(f"Refusing to overwrite existing output: {path}") from None
            else:
                os.replace(temporary, path)
            os.unlink(temporary) if not overwrite else None
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise


def invoice_key(payload: dict[str, Any]) -> tuple[str, str]:
    invoice = payload.get("invoice") or {}
    supplier = payload.get("supplier") or {}
    number = invoice.get("number") if isinstance(invoice, dict) else ""
    supplier_name = supplier.get("name") if isinstance(supplier, dict) else ""
    return normalize_key(str(number or "")), normalize_key(str(supplier_name or ""))


def normalize_key(value: str) -> str:
    return re.sub(r"[^\w]", "", value.casefold(), flags=re.UNICODE)


def safe_stem(value: str) -> str:
    result = re.sub(r"[^\w.-]", "_", value, flags=re.UNICODE).strip("._")
    return result or "facture"
