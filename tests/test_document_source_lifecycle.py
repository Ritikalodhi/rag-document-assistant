"""Source files remain available until a document is deleted."""

import asyncio
import io
from pathlib import Path

import pytest
from fastapi import HTTPException
from langchain_core.documents import Document
from starlette.datastructures import UploadFile

import src.main as main_module
from src.async_jobs import AsyncJobStore
from src.rag_pipeline import RAGPipeline


def test_sync_upload_keeps_source_file(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(
        main_module,
        "rag",
        type("FakeRag", (), {"add_document": lambda self, **kwargs: {
            "success": True, "chunks": 1, "doc_id": "doc", "collection_id": "collection"
        }})(),
    )
    upload = UploadFile(filename="source.txt", file=io.BytesIO(b"source"))

    response = asyncio.run(main_module.upload_document(upload, user_id="user"))

    assert response.success is True
    source = next(tmp_path.glob("*.txt"))
    assert source.read_bytes() == b"source"


def test_async_upload_keeps_source_file(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "DOCUMENT_DIR", tmp_path)
    jobs = AsyncJobStore()
    monkeypatch.setattr(main_module, "job_store", jobs)
    upload = UploadFile(filename="source.txt", file=io.BytesIO(b"source"))

    response = asyncio.run(main_module.upload_document_async(upload, user_id="user"))

    assert response.status == "queued"
    assert (tmp_path / f"{next(iter(jobs._memory.values()))['filename']}").read_bytes() == b"source"


def test_delete_document_removes_file_chunks_and_collection_membership(real_retriever, tmp_path):
    rag = RAGPipeline()
    rag.retriever = real_retriever
    source = tmp_path / "indexed.txt"
    source.write_text("indexed content", encoding="utf-8")
    doc_id = rag.doc_store.add(
        user_id="user", filename=source.name, file_path=str(source),
        full_text="indexed content", chunk_count=1,
    )
    chunk = Document(
        page_content="indexed content",
        metadata={"source": str(source), "user_id": "user"},
    )
    rag.retriever.add_documents([chunk])
    collection_id = rag.collection_store.create("user", "Research")
    rag.collection_store.add_document(collection_id, doc_id, user_id="user")
    assert rag.retriever.get_user_chunk_counts("user")["bm25_chunks"] == 1

    result = rag.delete_document("user", doc_id)

    assert result["success"] is True
    assert not source.exists()
    assert rag.retriever.get_user_chunk_counts("user")["chroma_chunks"] == 0
    assert rag.retriever.get_user_chunk_counts("user")["bm25_chunks"] == 0
    assert rag.doc_store.get(doc_id, user_id="user") is None
    assert doc_id not in rag.collection_store.get(collection_id, user_id="user")["doc_ids"]


def test_tables_endpoint_returns_clear_404_for_missing_source(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "rag",
        type("FakeRag", (), {"get_document_tables": lambda self, **kwargs: {
            "success": False,
            "error": "Source PDF is unavailable. Please re-upload the document.",
        }})(),
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(main_module.get_tables("doc", user_id="user"))

    assert error.value.status_code == 404
    assert error.value.detail == "Source PDF is unavailable. Please re-upload the document."
