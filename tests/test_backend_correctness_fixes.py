import asyncio
import io
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from starlette.datastructures import UploadFile

import src.main as main_module
from src.async_jobs import AsyncJobStore
from src.background_worker import BackgroundWorker
from src.doc_collections import CollectionStore
from src.doc_store import DocumentStore
from src.document_processor import DocumentProcessor
from src.rag_pipeline import (
    EMPTY_DOCUMENT_MESSAGE,
    EmptyDocumentError,
    RAGPipeline,
)
from src.versioning import DocumentVersionStore


def _pipeline_with_real_retriever(real_retriever):
    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.doc_processor = DocumentProcessor()
    pipeline.retriever = real_retriever
    pipeline.doc_store = DocumentStore()
    pipeline.collection_store = CollectionStore()
    pipeline.version_store = DocumentVersionStore()
    return pipeline


def test_whitespace_upload_returns_422_without_creating_document_state(
    monkeypatch, tmp_path, real_retriever
):
    pipeline = _pipeline_with_real_retriever(real_retriever)
    monkeypatch.setattr(main_module, "DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(main_module, "rag", pipeline)
    before_counts = pipeline.retriever.get_user_chunk_counts("empty-user")

    upload = UploadFile(filename="blank.txt", file=io.BytesIO(b" \n\t  "))
    with pytest.raises(HTTPException) as error:
        asyncio.run(main_module.upload_document(upload, user_id="empty-user"))

    assert error.value.status_code == 422
    assert error.value.detail == EMPTY_DOCUMENT_MESSAGE
    assert pipeline.doc_store.list_summaries(user_id="empty-user") == []
    assert pipeline.collection_store.list_all(user_id="empty-user") == []
    assert pipeline.version_store.get_versions(user_id="empty-user", filename="blank.txt") == []
    assert pipeline.retriever.get_user_chunk_counts("empty-user") == before_counts
    assert list(tmp_path.glob("*_blank.txt")) == []


def test_normal_text_upload_still_succeeds(monkeypatch, tmp_path, real_retriever):
    pipeline = _pipeline_with_real_retriever(real_retriever)
    monkeypatch.setattr(main_module, "DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(main_module, "rag", pipeline)
    upload = UploadFile(filename="notes.txt", file=io.BytesIO(b"Readable document text."))

    response = asyncio.run(main_module.upload_document(upload, user_id="text-user"))

    assert response.success is True
    assert response.chunks > 0
    assert pipeline.doc_store.list_summaries(user_id="text-user")


@pytest.mark.asyncio
async def test_async_empty_document_job_fails_immediately_with_same_message(
    monkeypatch, tmp_path
):
    rag = MagicMock()
    rag.add_document.side_effect = EmptyDocumentError(EMPTY_DOCUMENT_MESSAGE)
    jobs = AsyncJobStore()
    worker = BackgroundWorker(rag=rag, job_store=jobs)
    source = tmp_path / "blank.txt"
    source.write_text(" \t\n", encoding="utf-8")
    job_id = jobs.create_job(user_id="async-user", filename=source.name)
    monkeypatch.setattr("src.background_worker.DOCUMENT_DIR", tmp_path)

    await worker._process_next_job()

    job = jobs.get_job(job_id)
    assert job["status"] == "failed"
    assert job["error"] == EMPTY_DOCUMENT_MESSAGE
    assert source.exists() is False
    assert worker._retries == {}


def test_dedup_keeps_identical_text_across_sources_but_collapses_same_source():
    pipeline = RAGPipeline.__new__(RAGPipeline)
    first = Document(page_content="same chunk", metadata={"source": "a.pdf"})
    same_source_duplicate = Document(page_content="same chunk", metadata={"source": "a.pdf"})
    second_source = Document(page_content="same chunk", metadata={"source": "b.pdf"})

    scored, unique = pipeline._dedup_and_filter(
        [(first, 90), (same_source_duplicate, 80), (second_source, 70)],
        sections=None,
        k=10,
    )

    assert len(scored) == 3
    assert [doc.metadata["source"] for doc, _ in unique] == ["a.pdf", "b.pdf"]


class _QueryAndStreamPipeline:
    def query(self, **kwargs):
        return {
            "question": kwargs["question"],
            "answer": "Synthetic answer",
            "context": [],
            "retrieval_trace": {},
            "confidence_score": {},
            "grounded": True,
            "success": True,
        }

    def stream_query(self, **kwargs):
        yield 'data: {"type":"done"}\n\n'


def test_query_and_stream_k_are_bounded_to_one_through_thirty(monkeypatch):
    monkeypatch.setattr(main_module, "rag", _QueryAndStreamPipeline())
    monkeypatch.setitem(
        main_module.app.dependency_overrides,
        main_module.get_current_user_id,
        lambda: "k-user",
    )
    client = TestClient(main_module.app)

    for invalid_k in (0, 31):
        assert client.post(
            "/api/query", json={"question": "synthetic question", "k": invalid_k}
        ).status_code == 422
        assert client.get(
            "/api/query/stream", params={"question": "synthetic question", "k": invalid_k}
        ).status_code == 422

    assert client.post(
        "/api/query", json={"question": "synthetic question", "k": 15}
    ).status_code == 200
    stream_response = client.get(
        "/api/query/stream", params={"question": "synthetic question", "k": 15}
    )
    assert stream_response.status_code == 200
    assert '"type":"done"' in stream_response.text


def test_retrieval_mode_reports_dense_only_when_user_has_no_bm25_chunks(real_retriever):
    real_retriever.add_documents([
        Document(page_content="synthetic dense content", metadata={
            "user_id": "dense-user", "source": "dense.txt",
        })
    ])
    real_retriever._bm25_docs.clear()
    real_retriever._bm25 = None
    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = real_retriever

    assert pipeline._get_retrieval_mode_display(user_id="dense-user") == "dense only"

