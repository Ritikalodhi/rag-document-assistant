from src.rag_pipeline import RAGPipeline


class DummyDoc:
    def __init__(self, page_content: str, metadata: dict | None = None):
        self.page_content = page_content
        self.metadata = metadata or {}


def test_section_matches_with_section_path_and_titles():
    doc_parent = DummyDoc(
        page_content="Parent methodology content",
        metadata={
            "section_title": "Methodology",
            "subsection_title": "Model Design and Configuration",
            "section_path": "IV > Methodology > C > Model Design",
        },
    )
    assert RAGPipeline._section_matches(doc_parent, ["methodology"])

    doc_path_only = DummyDoc(
        page_content="Some content",
        metadata={
            "section_title": "",
            "subsection_title": "",
            "section_path": "IV > Methodology > C > Model Design",
        },
    )
    assert RAGPipeline._section_matches(doc_path_only, ["methodology"])

    doc_unrelated = DummyDoc(
        page_content="Implementation considerations and details",
        metadata={
            "section_title": "Implementation Considerations",
            "subsection_title": "Runtime Optimizations",
            "section_path": "V > Implementation > Runtime Optimizations",
        },
    )
    assert not RAGPipeline._section_matches(doc_unrelated, ["methodology"])


def test_dedup_and_filter_applies_filter_after_full_dedup_pool():
    pipeline = RAGPipeline.__new__(RAGPipeline)

    # Construct 20+ candidate docs. First 15 are methodology-related.
    docs = []
    for i in range(20):
        section = "methodology" if i < 15 else "results"
        docs.append((
            DummyDoc(
                page_content=f"chunk {i} content",
                metadata={
                    "section_title": section.title(),
                    "section_path": f"I > {section.title()}" if i < 15 else "II > Results",
                },
            ),
            90.0 - i,
        ))

    scored_docs, unique_scored = pipeline._dedup_and_filter(docs, ["results"], k=15)

    # The filtered list should include the results chunk from position 20.
    assert any(doc.metadata.get("section_title") == "Results" for doc, _ in unique_scored)
    assert len(unique_scored) <= 15
    assert len(scored_docs) == len(docs)


def test_retrieve_skips_decompose_query_when_section_queries_are_sufficient():
    class DummyRetriever:
        def retrieve_with_scores(self, query, k=4, filter=None):
            return []

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = DummyRetriever()
    pipeline.use_reranker = False
    pipeline._detect_sections = lambda question: ["methodology"]
    pipeline._get_section_queries = lambda sections: ["a", "b", "c", "d"]
    called = {"decompose": 0}
    def decompose(query, sections=None):
        called["decompose"] += 1
        return [query]
    pipeline._decompose_query = decompose

    pipeline._retrieve("Explain methodology", k=10, filter=None)
    assert called["decompose"] == 0


def test_multi_section_query_retrieves_each_requested_section():
    class DummyRetriever:
        def __init__(self):
            self.queries = []

        def retrieve_with_scores(self, query, k=4, filter=None):
            self.queries.append(query)
            return []

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = DummyRetriever()
    pipeline.use_reranker = False
    pipeline._get_section_queries = lambda sections: ["limitations discussion", "future work"]
    pipeline._is_table_query = lambda question: False
    pipeline._is_exact_fact_query = lambda question: False
    pipeline._is_architecture_detail_query = lambda question: False

    pipeline._retrieve(
        "What are the limitations and what future improvements are suggested?",
        k=8,
        filter=None,
    )

    assert pipeline.retriever.queries == ["limitations discussion", "future work"]


def test_second_multi_section_query_retrieves_architecture_and_workflow():
    class DummyRetriever:
        def __init__(self):
            self.queries = []

        def retrieve_with_scores(self, query, k=4, filter=None):
            self.queries.append(query)
            return []

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = DummyRetriever()
    pipeline.use_reranker = False
    pipeline._get_section_queries = lambda sections: [
        "model architecture design",
        "methodology overview",
    ]
    pipeline._is_table_query = lambda question: False
    pipeline._is_exact_fact_query = lambda question: False
    pipeline._is_architecture_detail_query = lambda question: False

    pipeline._retrieve(
        "Explain the architecture and workflow described in the document.",
        k=8,
        filter=None,
    )

    assert pipeline.retriever.queries == [
        "model architecture design",
        "methodology overview",
    ]


def test_simple_factual_query_keeps_single_retrieval_path():
    class DummyRetriever:
        def __init__(self):
            self.queries = []

        def retrieve_with_scores(self, query, k=4, filter=None):
            self.queries.append((query, k))
            return []

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = DummyRetriever()
    pipeline.use_reranker = False
    pipeline._detect_sections = lambda question: ["results"]
    pipeline._is_table_query = lambda question: False
    pipeline._is_exact_fact_query = lambda question: True
    pipeline._is_architecture_detail_query = lambda question: False

    pipeline._retrieve("What is the reported accuracy?", k=15, filter=None)

    assert pipeline.retriever.queries == [("What is the reported accuracy?", 6)]


def test_multi_section_context_selection_reserves_each_section():
    pipeline = RAGPipeline.__new__(RAGPipeline)
    docs = [
        (
            DummyDoc(
                "high scoring limitations chunk",
                {"section_title": "Limitations", "section_path": "VI > Limitations"},
            ),
            95.0,
        ),
        (
            DummyDoc(
                "another limitations chunk",
                {"section_title": "Limitations", "section_path": "VI > Limitations"},
            ),
            90.0,
        ),
        (
            DummyDoc(
                "lower scoring future enhancements chunk",
                {
                    "section_title": "Future Enhancements",
                    "section_path": "VII > Future Enhancements",
                },
            ),
            40.0,
        ),
    ]

    _, selected = pipeline._dedup_and_filter(
        docs,
        ["limitations", "future_work"],
        k=2,
    )

    selected_sections = {doc.metadata["section_title"] for doc, _ in selected}
    assert selected_sections == {"Limitations", "Future Enhancements"}
    assert len(selected) == 2


def test_suggested_questions_returns_list_not_json_string():
    class DummyLLM:
        def _invoke(self, prompt):
            return '["What is the methodology?", "What are the main results?"]'

    from src.suggested_questions import QuestionSuggester
    suggester = QuestionSuggester(DummyLLM())
    questions = suggester.suggest("Test document text")
    assert isinstance(questions, list)
    assert questions == ["What is the methodology?", "What are the main results?"]


def test_literature_review_process_uses_prose_retrieval_not_table_only():
    question = (
        "How did the authors conduct their literature review? Report initial "
        "results, relevant articles, databases, and supplementary search methods."
    )

    assert not RAGPipeline._is_table_query(question)
    assert RAGPipeline._is_table_query(
        "Show the literature review table with paper titles and drawbacks."
    )


def test_query_decomposition_caps_and_deduplicates_generated_queries():
    class DecompositionLLM:
        def __init__(self):
            self.prompt = ""

        def _invoke(self, prompt):
            self.prompt = prompt
            return '["search counts", "screening criteria", "databases", "snowballing", "extra", "extra"]'

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.llm_manager = DecompositionLLM()

    queries = pipeline._decompose_query("How was the literature reviewed?")

    assert len(queries) == 4
    assert queries == ["search counts", "screening criteria", "databases", "snowballing"]
    assert "2-4 non-redundant, focused sub-queries" in pipeline.llm_manager.prompt


def test_empty_table_retrieval_falls_back_to_text_support():
    class TableFallbackRetriever:
        def retrieve_tables(self, query, k=3, filter=None):
            return []

        def retrieve_with_scores(self, query, k=4, filter=None):
            return [(
                DummyDoc(
                    "The review used backward snowballing.",
                    {"source": "paper.pdf", "page": 2},
                ),
                75.0,
            )]

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = TableFallbackRetriever()
    pipeline.use_reranker = False
    pipeline._detect_sections = lambda question: []
    pipeline._is_table_query = lambda question: True

    results = pipeline._retrieve("Show the literature review table.", k=8)

    assert len(results) == 1
    assert "backward snowballing" in results[0][0].page_content


def test_multi_part_retrieval_reranks_one_balanced_candidate_pool():
    class RecordingRetriever:
        def __init__(self):
            self.queries = []
            self.rerank_calls = []

        def retrieve_with_scores(self, query, k=4, filter=None):
            self.queries.append(query)
            return [(
                DummyDoc(
                    f"evidence for {query}",
                    {"source": "paper.pdf", "page": 2, "section_title": "Background"},
                ),
                80.0,
            )]

        def rerank_candidates(self, query, candidates, top_k=None):
            self.rerank_calls.append((query, list(candidates), top_k))
            return list(candidates)

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.retriever = RecordingRetriever()
    pipeline.use_reranker = True
    pipeline._detect_sections = lambda question: ["background"]
    pipeline._is_table_query = lambda question: False
    pipeline._is_exact_fact_query = lambda question: False
    pipeline._is_architecture_detail_query = lambda question: False
    pipeline._get_section_queries = lambda sections: ["background related work"]
    pipeline._decompose_query = lambda question, sections=None: [
        "initial search results and screening criteria",
        "relevant articles remaining after exclusions",
        "research databases and supplementary search methods",
    ]

    question = (
        "How did the authors conduct their literature review? Report the initial "
        "results, articles after criteria, databases, and supplementary search methods."
    )
    results = pipeline._retrieve(question, k=15)

    assert len(pipeline.retriever.queries) == 3
    assert len(pipeline.retriever.rerank_calls) == 1
    assert pipeline.retriever.rerank_calls[0][2] is None
    assert len(results) == 3
    assert {doc.page_content for doc, _ in results} == {
        f"evidence for {query}" for query in pipeline.retriever.queries
    }


def test_dedup_keeps_adjacent_complementary_chunks_from_same_page():
    pipeline = RAGPipeline.__new__(RAGPipeline)
    first = DummyDoc(
        "Initial searches returned 500 records.",
        {"source": "paper.pdf", "page": 2, "section_title": "Background"},
    )
    adjacent = DummyDoc(
        "After exclusions, 231 relevant articles remained; searches used Scopus.",
        {"source": "paper.pdf", "page": 2, "section_title": "Background"},
    )
    duplicate = DummyDoc(
        first.page_content,
        {"source": "paper.pdf", "page": 2, "section_title": "Background"},
    )

    _, selected = pipeline._dedup_and_filter(
        [(first, 90.0), (adjacent, 85.0), (duplicate, 80.0)],
        sections=[],
        k=3,
    )

    assert [doc.page_content for doc, _ in selected] == [
        first.page_content,
        adjacent.page_content,
    ]


def test_document_id_and_collection_filters_resolve_to_indexed_sources():
    class DocStore:
        docs = {
            "doc-a": {"file_path": "C:\\documents\\a.pdf"},
            "doc-b": {"file_path": "C:\\documents\\b.pdf"},
        }

        def get(self, doc_id, user_id=None):
            return self.docs.get(doc_id)

        def get_by_filename(self, filename, user_id=None):
            return None

    class CollectionStore:
        def get(self, collection_id, user_id=None):
            if collection_id == "collection-a" and user_id == "user-a":
                return {"doc_ids": ["doc-a", "doc-b"]}
            return None

    pipeline = RAGPipeline.__new__(RAGPipeline)
    pipeline.doc_store = DocStore()
    pipeline.collection_store = CollectionStore()

    doc_filter = pipeline._build_metadata_filter(
        {"document_id": "doc-a"},
        user_id="user-a",
    )
    collection_filter = pipeline._build_metadata_filter(
        {"collection": "collection-a"},
        user_id="user-a",
    )
    missing_filter = pipeline._build_metadata_filter(
        {"doc_ids": ["missing"]},
        user_id="user-a",
    )

    assert doc_filter == {
        "$and": [
            {"user_id": "user-a"},
            {"source": {"$in": ["C:\\documents\\a.pdf"]}},
        ]
    }
    assert collection_filter == {
        "$and": [
            {"user_id": "user-a"},
            {"source": {"$in": ["C:\\documents\\a.pdf", "C:\\documents\\b.pdf"]}},
        ]
    }
    assert missing_filter == {
        "$and": [
            {"user_id": "user-a"},
            {"source": {"$in": [""]}},
        ]
    }
