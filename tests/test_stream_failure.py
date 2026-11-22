"""Stream generation failures must not become scored conversation answers."""

import json

import pytest
from langchain_core.documents import Document

from src.llm import (
    STREAM_ALL_MODELS_FAILED_MESSAGE,
    STREAM_INTERRUPTED_MESSAGE,
)
from src.rag_pipeline import RAGPipeline


class RecordingHistory:
    def __init__(self):
        self.entries = []

    def add_entry(self, **kwargs):
        self.entries.append(kwargs)
        return {"id": "conversation-1"}

    def rename_conversation(self, **kwargs):
        pass


class RecordingScorer:
    def __init__(self):
        self.calls = []

    def score(self, **kwargs):
        self.calls.append(kwargs)
        return {"composite_score": 90}


class StreamingLLM:
    def __init__(self, tokens):
        self.tokens = tokens

    def stream_answer(self, **kwargs):
        yield from self.tokens

    def audit_and_normalize_answer(self, question, answer, context):
        return answer


def make_pipeline(tokens):
    pipe = RAGPipeline.__new__(RAGPipeline)
    pipe.history = RecordingHistory()
    pipe.confidence_scorer = RecordingScorer()
    pipe.llm_manager = StreamingLLM(tokens)
    pipe.strict_grounding = False
    pipe.relevance_threshold = 70.0
    pipe.use_reranker = False
    pipe.memory_window = 10
    pipe._intercept_metadata_query = lambda *args: None
    pipe._rewrite_query = lambda question: question
    pipe._detect_sections = lambda question: []
    pipe._build_conversation_context = lambda *args, **kwargs: ""
    pipe._build_metadata_filter = lambda *args, **kwargs: None
    pipe._is_table_query = lambda question: False
    pipe._is_exact_fact_query = lambda question: False
    pipe._is_architecture_detail_query = lambda question: False
    pipe._exact_fact_evidence = lambda **kwargs: []
    pipe._retrieve = lambda *args, **kwargs: [
        (Document(page_content="evidence", metadata={"source": "source.pdf"}), 90.0)
    ]
    pipe._dedup_and_filter = lambda docs, sections, k, keep_predicate=None: (docs, docs)
    pipe._trace_enabled = lambda: False
    pipe._build_context_entries = lambda docs: [
        {
            "source": "source.pdf",
            "retrieval_relevance": 90.0,
            "confidence_percent": 90.0,
        }
    ]
    pipe._assemble_context = lambda docs: "evidence"
    pipe._get_retrieval_mode_display = lambda: "hybrid (dense + bm25)"
    pipe.generate_conversation_title = lambda question, answer: "Question title"
    return pipe


def parse_events(frames):
    return [
        json.loads(frame.split("data: ", 1)[1])
        for frame in frames
        if frame.startswith("data: ")
    ]


@pytest.mark.parametrize(
    "failure_message",
    [STREAM_INTERRUPTED_MESSAGE, STREAM_ALL_MODELS_FAILED_MESSAGE],
)
def test_stream_failure_is_sent_but_not_scored_or_persisted(failure_message):
    pipe = make_pipeline([failure_message])

    events = parse_events(list(pipe.stream_query(user_id="user", question="Question?")))

    assert events[0] == {"type": "context", "context": [{
        "source": "source.pdf",
        "retrieval_relevance": 90.0,
        "confidence_percent": 90.0,
    }]}
    assert events[1] == {"type": "token", "content": failure_message}
    assert events[-1] == {"type": "done", "conversation_id": None}
    assert pipe.confidence_scorer.calls == []
    assert pipe.history.entries == []


def test_successful_stream_still_scores_and_persists_answer():
    pipe = make_pipeline(["A supported answer."])

    events = parse_events(list(pipe.stream_query(user_id="user", question="Question?")))

    assert events[-1]["type"] == "done"
    assert events[-1]["conversation_id"] == "conversation-1"
    assert events[-1]["confidence_score"] == {"composite_score": 90}
    assert len(pipe.confidence_scorer.calls) == 1
    assert len(pipe.history.entries) == 1
    assert pipe.history.entries[0]["answer"] == "A supported answer."
