import asyncio
import importlib
from pathlib import Path

import pytest
from fastapi import HTTPException

import src.document_processor as document_processor
import src.main as main_module
import src.comparator as comparator_module
import src.rag_pipeline as rag_pipeline_module
import src.summarizer as summarizer_module
import src.suggested_questions as suggested_questions_module


def test_dockerignore_excludes_local_secrets_and_runtime_data():
    rules = Path(".dockerignore").read_text(encoding="utf-8")

    for required in (
        ".env",
        ".git",
        "venv/",
        "data/",
        "*.db",
        "*.sqlite",
        "chroma_db/",
        "logs/",
        "*cache*",
        "node_modules/",
    ):
        assert required in rules

    assert "requirements.txt" not in rules
    assert "src/" not in rules


class ChunkedUpload:
    def __init__(self, filename: str, content: bytes):
        self.filename = filename
        self.content = content
        self.read_sizes = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        chunk, self.content = self.content[:size], self.content[size:]
        return chunk


@pytest.mark.parametrize("endpoint", ["sync", "async"])
def test_upload_endpoints_reject_oversized_content_during_chunked_read(
    endpoint, monkeypatch, tmp_path
):
    monkeypatch.setattr(main_module, "DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(main_module, "MAX_FILE_SIZE", 4)
    upload = ChunkedUpload("too-large.txt", b"0123456789" * 10000)

    handler = (
        main_module.upload_document
        if endpoint == "sync"
        else main_module.upload_document_async
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(handler(upload, user_id="phase-zero-user"))

    assert error.value.status_code == 413
    assert upload.read_sizes == [5]
    assert list(tmp_path.glob("*_too-large.txt")) == []


def test_database_module_uses_environment_config_without_embedded_password(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_PASSWORD", "phase-zero-test-password")
    monkeypatch.setenv("POSTGRES_USER", "phase-zero-user")
    module = importlib.import_module("src.db.database")
    module = importlib.reload(module)

    assert module.engine.url.username == "phase-zero-user"
    assert module.engine.url.password == "phase-zero-test-password"


def test_pdf_extraction_logs_metadata_without_document_excerpt(monkeypatch):
    class CapturingLogger:
        def __init__(self):
            self.messages = []

        def info(self, message):
            self.messages.append(message)

    capture = CapturingLogger()
    monkeypatch.setattr(document_processor, "logger", capture)
    document_processor.DocumentProcessor._log_extraction_stats(
        Path("paper.pdf"),
        [{"page": 2, "text": "PRIVATE DOCUMENT CONTENT"}],
    )

    output = "\n".join(capture.messages)
    assert "paper.pdf" in output
    assert "page 2: 24 chars" in output
    assert "PRIVATE DOCUMENT CONTENT" not in output


def test_query_trace_logs_chunk_metadata_without_content(monkeypatch):
    class CapturingLogger:
        def __init__(self):
            self.messages = []

        def info(self, message, **kwargs):
            self.messages.append((message, kwargs))

    capture = CapturingLogger()
    monkeypatch.setattr(rag_pipeline_module, "logger", capture)
    monkeypatch.setattr(rag_pipeline_module.RAGPipeline, "_DEBUG_TRACE", True)
    doc = type(
        "Document",
        (),
        {
            "metadata": {
                "page": 2,
                "section_title": "Methods",
                "subsection_title": "Data collection",
                "content_type": "text",
            },
            "page_content": "PRIVATE RETRIEVED CHUNK CONTENT",
        },
    )()

    rag_pipeline_module.RAGPipeline._debug_log_chunk("FINAL", doc, 87.0)

    logged = repr(capture.messages)
    assert "PRIVATE RETRIEVED CHUNK CONTENT" not in logged
    assert "Methods" in logged
    assert capture.messages[0][1]["page"] == 3


@pytest.mark.parametrize(
    ("module", "invoke"),
    [
        (
            comparator_module,
            lambda llm: comparator_module.DocumentComparator(llm).compare(
                "a", "text a", "b", "text b"
            ),
        ),
        (
            summarizer_module,
            lambda llm: summarizer_module.DocumentSummarizer(llm).summarize_document(
                "document"
            ),
        ),
        (
            suggested_questions_module,
            lambda llm: suggested_questions_module.QuestionSuggester(llm).suggest(
                "document"
            ),
        ),
    ],
)
def test_document_feature_parse_errors_do_not_log_model_output(monkeypatch, module, invoke):
    class CapturingLogger:
        def __init__(self):
            self.messages = []

        def error(self, message):
            self.messages.append(message)

    class InvalidJsonLLM:
        def _invoke(self, prompt):
            return "PRIVATE GENERATED DOCUMENT EXCERPT {"

    capture = CapturingLogger()
    monkeypatch.setattr(module, "logger", capture)

    invoke(InvalidJsonLLM())

    assert capture.messages
    assert all("PRIVATE GENERATED DOCUMENT EXCERPT" not in message for message in capture.messages)
