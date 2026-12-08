from src.retriever import VectorRetriever


class DummyDoc:
    def __init__(self, text: str):
        self.page_content = text
        self.metadata = {}


def test_empty_dense_falls_back_to_sparse():
    dense = []
    sparse = [(DummyDoc("Sparse doc"), 11.0)]

    fused, mode = VectorRetriever._compose_results(dense, sparse, k=4)

    assert mode == "bm25_fallback"
    assert [doc.page_content for doc, _ in fused] == ["Sparse doc"]


def test_dense_and_sparse_uses_hybrid_mode():
    dense = [(DummyDoc("Dense doc"), 0.9)]
    sparse = [(DummyDoc("Sparse doc"), 0.8)]

    fused, mode = VectorRetriever._compose_results(dense, sparse, k=4)

    assert mode == "hybrid"
    assert len(fused) == 2


def test_rrf_keeps_identical_text_from_different_sources_distinct():
    from langchain_core.documents import Document

    source_a = Document(
        page_content="Shared excerpt",
        metadata={"source": "paper-a.pdf", "page": 2},
    )
    source_b = Document(
        page_content="Shared excerpt",
        metadata={"source": "paper-b.pdf", "page": 2},
    )

    fused = VectorRetriever._rrf(
        [(source_a, 0.2), (source_b, 0.3)],
        [(source_b, 5.0), (source_a, 4.0)],
    )

    assert {doc.metadata["source"] for doc, _ in fused} == {
        "paper-a.pdf",
        "paper-b.pdf",
    }


def test_hybrid_retrieval_uses_fused_rank_scores_and_empty_mode():
    from langchain_core.documents import Document

    retriever = VectorRetriever.__new__(VectorRetriever)
    preferred = Document(
        page_content="preferred",
        metadata={"source": "paper.pdf", "page": 0},
    )
    second = Document(
        page_content="second",
        metadata={"source": "paper.pdf", "page": 1},
    )
    retriever._bm25 = object()
    retriever.last_retrieval_mode = "unknown"
    retriever._dense_retrieve = lambda query, k, filter=None: [
        (preferred, 0.7),
        (second, 0.9),
    ]
    retriever._sparse_retrieve = lambda query, k, filter=None: [
        (preferred, 5.0),
        (second, 1.0),
    ]

    results = retriever.retrieve_with_scores("question")

    assert retriever.last_retrieval_mode == "hybrid"
    assert results[0][0].page_content == "preferred"
    assert results[0][1] > results[1][1]

    retriever._dense_retrieve = lambda query, k, filter=None: []
    retriever._sparse_retrieve = lambda query, k, filter=None: []
    assert retriever.retrieve_with_scores("question") == []
    assert retriever.last_retrieval_mode == "empty"


def test_retrieval_uses_sparse_fallback_when_dense_returns_no_candidates():
    retriever = VectorRetriever.__new__(VectorRetriever)
    sparse_doc = DummyDoc("Sparse result")
    retriever._bm25 = object()
    retriever.last_retrieval_mode = "unknown"
    retriever._dense_retrieve = lambda query, k, filter=None: []
    retriever._sparse_retrieve = lambda query, k, filter=None: [(sparse_doc, 3.0)]

    results = retriever.retrieve_with_scores("question")

    assert retriever.last_retrieval_mode == "bm25_fallback"
    assert results == [(sparse_doc, 100.0)]
