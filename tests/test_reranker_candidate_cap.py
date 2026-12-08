"""The configured cross-encoder input cap applies after dense/sparse fusion."""

from langchain_core.documents import Document

import src.retriever as retriever_module
from src.retriever import VectorRetriever


class RecordingReranker:
    available = True

    def __init__(self):
        self.received = []

    def rerank(self, query, candidates, top_k=None):
        self.received.append(list(candidates))
        return []


def test_hybrid_fused_union_is_capped_before_cross_encoder(monkeypatch):
    monkeypatch.setattr(retriever_module, "RERANKER_MAX_INPUT_CANDIDATES", 30)
    retriever = VectorRetriever.__new__(VectorRetriever)
    retriever._reranker = RecordingReranker()
    retriever.retrieve_with_scores = lambda query, k, filter=None: [
        (Document(page_content=f"candidate {index}"), 100.0 - index)
        for index in range(164)
    ]

    retriever.retrieve_reranked("query", k=12)

    assert len(retriever._reranker.received) == 1
    assert len(retriever._reranker.received[0]) == 30
    assert retriever._reranker.received[0][0][0].page_content == "candidate 0"
    assert retriever._reranker.received[0][-1][0].page_content == "candidate 29"


def test_table_candidates_are_capped_before_cross_encoder(monkeypatch):
    monkeypatch.setattr(retriever_module, "RERANKER_MAX_INPUT_CANDIDATES", 30)
    retriever = VectorRetriever.__new__(VectorRetriever)
    retriever._reranker = RecordingReranker()
    retriever._combine_filter = lambda *conditions: None
    retriever.retrieve_with_scores = lambda query, k, filter=None: [
        (Document(page_content=f"table candidate {index}"), 100.0 - index)
        for index in range(164)
    ]

    retriever.retrieve_tables("table query", k=3)

    assert len(retriever._reranker.received) == 1
    assert len(retriever._reranker.received[0]) == 30
    assert retriever._reranker.received[0][0][0].page_content == "table candidate 0"
