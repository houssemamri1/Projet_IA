"""LangChain-based retrieval-augmented question answering over output/*.json.

Each processed invoice is flattened into one retrievable Document, embedded with
Ollama and stored in a local FAISS index. Answers are generated only from the
retrieved context; the system prompt forbids inventing figures not present in it.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import faiss
import numpy as np
from langchain_core.documents import Document
from langchain_ollama import ChatOllama, OllamaEmbeddings

from .config import Settings

LOGGER = logging.getLogger(__name__)

_MANIFEST_NAME = "indexed_sha256.json"
_FAISS_INDEX_NAME = "index.faiss"
_DOCSTORE_NAME = "docstore.json"

_ANSWER_SYSTEM = (
    "You answer questions about already-processed invoices using ONLY the provided context. "
    "Never invent amounts, dates or names that are not in the context. "
    "If the answer is not in the context, say so explicitly. "
    "Always mention the source filename(s) you relied on."
)


def _invoice_to_document(payload: dict[str, Any], filename: str) -> Document:
    """Flatten one invoice JSON into a single retrievable text chunk."""
    invoice = payload.get("invoice") or {}
    supplier = payload.get("supplier") or {}
    customer = payload.get("customer") or {}
    totals = payload.get("totals") or {}
    source = payload.get("source") or {}
    lines = payload.get("lines") or []

    line_summaries = [
        f"- {group.get('description')} ({group.get('agency_code')}): "
        f"{group.get('amount_ht')} EUR HT, {group.get('item_count')} article(s)"
        for group in lines
    ]
    text = "\n".join(
        [
            f"Facture n°{invoice.get('number')} du {invoice.get('date')} (échéance {invoice.get('due_date')})",
            f"Fournisseur: {supplier.get('name')} ({supplier.get('siret')})",
            f"Client: {customer.get('name')}",
            f"Totaux: {totals.get('subtotal_ht')} HT, {totals.get('vat')} TVA, "
            f"{totals.get('total_ttc')} TTC, reste dû {totals.get('amount_due')}",
            "Lignes:",
            *line_summaries,
        ]
    )
    metadata = {
        "filename": filename,
        "invoice_number": invoice.get("number"),
        "invoice_date": invoice.get("date"),
        "supplier": supplier.get("name"),
        "total_ttc": totals.get("total_ttc"),
        "sha256": source.get("sha256"),
    }
    return Document(page_content=text, metadata=metadata)


def load_invoice_documents(output_dir: Path, *, skip_hashes: set[str] | None = None) -> list[Document]:
    """Read every processed invoice JSON and turn it into a retrievable document."""
    skip_hashes = skip_hashes or set()
    documents: list[Document] = []
    for path in sorted(output_dir.glob("*.json")):
        if path.name == ".processed.json":
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("Skipping %s: %s", path.name, exc)
            continue
        if not isinstance(payload, dict):
            continue
        sha256 = (payload.get("source") or {}).get("sha256")
        if sha256 and sha256 in skip_hashes:
            continue
        documents.append(_invoice_to_document(payload, path.name))
    return documents


def _manifest_path(settings: Settings) -> Path:
    return settings.rag_index_dir / _MANIFEST_NAME


def _load_manifest(settings: Settings) -> set[str]:
    path = _manifest_path(settings)
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return set()


def _save_manifest(settings: Settings, hashes: set[str]) -> None:
    _manifest_path(settings).write_text(json.dumps(sorted(hashes)), encoding="utf-8")


def embeddings(settings: Settings) -> OllamaEmbeddings:
    return OllamaEmbeddings(model=settings.rag_embedding_model, base_url=settings.ollama_host)


def _store_paths(settings: Settings) -> tuple[Path, Path]:
    return settings.rag_index_dir / _FAISS_INDEX_NAME, settings.rag_index_dir / _DOCSTORE_NAME


def _load_docstore(settings: Settings) -> list[Document]:
    _, docstore_path = _store_paths(settings)
    if not docstore_path.exists():
        return []
    raw_docs = json.loads(docstore_path.read_text(encoding="utf-8"))
    return [Document(page_content=item["text"], metadata=item["metadata"]) for item in raw_docs]


def _save_index(settings: Settings, documents: list[Document], vectors: list[list[float]]) -> None:
    settings.rag_index_dir.mkdir(parents=True, exist_ok=True)
    matrix = np.array(vectors, dtype="float32")
    index = faiss.IndexFlatL2(matrix.shape[1])
    index.add(matrix)
    index_path, docstore_path = _store_paths(settings)
    faiss.write_index(index, str(index_path))
    raw_docs = [{"text": doc.page_content, "metadata": doc.metadata} for doc in documents]
    docstore_path.write_text(json.dumps(raw_docs, ensure_ascii=False), encoding="utf-8")


def reindex_invoices(settings: Settings) -> dict[str, Any]:
    """Embed every processed invoice not already indexed and persist the FAISS index."""
    indexed_hashes = _load_manifest(settings)
    new_documents = load_invoice_documents(settings.output_dir, skip_hashes=indexed_hashes)
    if not new_documents:
        return {"indexed": 0, "total_indexed": len(indexed_hashes)}

    existing_documents = _load_docstore(settings)
    embedder = embeddings(settings)
    all_documents = existing_documents + new_documents
    vectors = embedder.embed_documents([doc.page_content for doc in all_documents])
    _save_index(settings, all_documents, vectors)

    new_hashes = {doc.metadata["sha256"] for doc in new_documents if doc.metadata.get("sha256")}
    updated_hashes = indexed_hashes | new_hashes
    _save_manifest(settings, updated_hashes)
    return {"indexed": len(new_documents), "total_indexed": len(updated_hashes)}


def _search(settings: Settings, question: str, *, k: int) -> list[Document]:
    index_path, _ = _store_paths(settings)
    documents = _load_docstore(settings)
    if not index_path.exists() or not documents:
        return []

    index = faiss.read_index(str(index_path))
    query_vector = embeddings(settings).embed_query(question)
    k = min(k, index.ntotal)
    if k <= 0:
        return []
    _, neighbor_indices = index.search(np.array([query_vector], dtype="float32"), k)
    return [documents[position] for position in neighbor_indices[0] if 0 <= position < len(documents)]


def ask_invoices(question: str, settings: Settings) -> dict[str, Any]:
    """Answer a question about processed invoices via retrieval-augmented generation."""
    if not question.strip():
        raise ValueError("question must not be empty")

    reindex_invoices(settings)  # keep the index fresh before answering
    docs = _search(settings, question, k=settings.rag_top_k)
    if not docs:
        return {"answer": "Aucune facture indexée ne correspond à cette question.", "sources": []}

    context = "\n\n---\n\n".join(doc.page_content for doc in docs)
    prompt = f"Contexte:\n{context}\n\nQuestion: {question}\nRéponse:"
    chat = ChatOllama(model=settings.ollama_model, base_url=settings.ollama_host, temperature=0)
    response = chat.invoke([("system", _ANSWER_SYSTEM), ("human", prompt)])

    sources = sorted({doc.metadata["filename"] for doc in docs if doc.metadata.get("filename")})
    return {"answer": response.content, "sources": sources}
