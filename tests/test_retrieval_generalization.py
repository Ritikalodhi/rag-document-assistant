"""Synthetic regression tests for document-agnostic retrieval behavior."""

import importlib

import src.rag_pipeline as rag_pipeline_module
from src.confidence_scorer import _COMPLETENESS_TEMPLATE
from src.retriever import VectorRetriever


class SyntheticDocumentStore:
    def __init__(self, text):
        self.document = {
            "doc_id": "synthetic-doc",
            "filename": "synthetic.txt",
            "file_path": "synthetic.txt",
            "full_text": text,
        }

    def list_summaries(self, user_id):
        return [{"doc_id": self.document["doc_id"]}]

    def get(self, doc_id, user_id):
        return self.document if doc_id == self.document["doc_id"] else None


def exact_evidence(text, question):
    pipeline = rag_pipeline_module.RAGPipeline.__new__(rag_pipeline_module.RAGPipeline)
    pipeline.doc_store = SyntheticDocumentStore(text)
    results = pipeline._exact_fact_evidence(question, user_id="synthetic-user")
    return [doc.page_content for doc, _ in results]


def test_architecture_subqueries_use_generic_question_terms():
    question = "What are the model settings?"

    queries = rag_pipeline_module.RAGPipeline._architecture_subqueries(question)

    assert len(queries) == 3
    assert queries[0] == question
    forbidden = ("transformer", "encoder", "decoder", "attention", "feed-forward")
    assert all(not any(term in query.lower() for term in forbidden) for query in queries)


def test_debug_trace_defaults_to_off(monkeypatch):
    monkeypatch.delenv("RAG_DEBUG_TRACE", raising=False)
    reloaded_module = importlib.reload(rag_pipeline_module)

    assert reloaded_module.RAGPipeline._trace_enabled() is False


def test_exact_fact_evidence_finds_systems_benchmark_measurements():
    evidence = exact_evidence(
        "Average FPS: 30\nInference latency: 33 ms",
        "What is the average FPS?",
    )

    assert evidence
    assert "FPS" in evidence[0]
    assert "30" in evidence[0]


def test_exact_fact_evidence_finds_recipe_calories():
    evidence = exact_evidence(
        "Calories per serving: 420",
        "How many calories per serving?",
    )

    assert evidence
    assert "420" in evidence[0]


def test_exact_fact_evidence_finds_financial_revenue():
    evidence = exact_evidence(
        "Net revenue: 4.2 million",
        "What was the net revenue?",
    )

    assert evidence
    assert "4.2" in evidence[0]


def test_non_measurement_question_is_not_an_exact_fact_query():
    assert not rag_pipeline_module.RAGPipeline._is_exact_fact_query(
        "Who wrote the introduction?"
    )


def test_exact_fact_terms_keep_measurement_words_and_drop_ask_words():
    terms = rag_pipeline_module.RAGPipeline._exact_fact_terms(
        "What is the average FPS?"
    )

    assert "fps" in terms
    assert "average" in terms
    assert "what" not in terms


class RecordingRewriteManager:
    def __init__(self):
        self.calls = []

    def _invoke(self, prompt):
        self.calls.append(prompt)
        return "rewritten retrieval query"


def rewrite_pipeline():
    pipeline = rag_pipeline_module.RAGPipeline.__new__(rag_pipeline_module.RAGPipeline)
    pipeline.llm_manager = RecordingRewriteManager()
    return pipeline


def test_dataset_signal_bypasses_query_rewriter():
    pipeline = rewrite_pipeline()
    question = "What is the dataset size?"

    assert pipeline._rewrite_query(question) == question
    assert pipeline.llm_manager.calls == []


def test_design_does_not_match_removed_sign_substring():
    pipeline = rewrite_pipeline()

    assert pipeline._rewrite_query("What is the design goal?") == "rewritten retrieval query"
    assert len(pipeline.llm_manager.calls) == 1


def test_gesture_domain_name_does_not_bypass_query_rewriter():
    pipeline = rewrite_pipeline()

    assert pipeline._rewrite_query("How many gesture classes are there?") == "rewritten retrieval query"
    assert len(pipeline.llm_manager.calls) == 1


def test_results_section_queries_use_generic_metrics():
    pipeline = rag_pipeline_module.RAGPipeline.__new__(rag_pipeline_module.RAGPipeline)

    queries = pipeline._get_section_queries(["results"])

    assert "evaluation results metrics accuracy precision recall F1 performance" in queries
    assert all("bleu" not in query.lower() and "meteor" not in query.lower() for query in queries)


def test_completeness_template_uses_neutral_multi_part_example():
    template = " ".join(_COMPLETENESS_TEMPLATE.template.lower().split())

    assert "what dataset is used, how many samples does it contain, and how is it split?" in template
    assert "encoder" not in template
    assert "attention heads" not in template


def test_retrieve_tables_uses_generic_query_seed():
    retriever = VectorRetriever.__new__(VectorRetriever)
    captured = {}

    def capture_query(query, k, filter):
        captured.update(query=query, k=k, filter=filter)
        return []

    retriever.retrieve_with_scores = capture_query
    retriever.retrieve_tables("What is the metric?", k=3, filter={"user_id": "u"})

    query = captured["query"].lower()
    assert "table columns row" in query
    assert "metric" in query
    for paper_specific in ("braj", "hindi", "bleu", "training set", "paper title"):
        assert paper_specific not in query
    assert captured["k"] == 8
    assert captured["filter"] == {"$and": [{"user_id": "u"}, {"content_type": "table"}]}


def test_table_query_keeps_generic_range_and_comparison_routes():
    is_table_query = rag_pipeline_module.RAGPipeline._is_table_query

    assert is_table_query("What is the BLEU range for the model?") is True
    assert is_table_query("Compare the baseline and the proposed model") is True


def test_non_table_question_does_not_trigger_table_route():
    assert not rag_pipeline_module.RAGPipeline._is_table_query(
        "Who wrote the introduction?"
    )


def test_paper_specific_example_phrases_do_not_trigger_table_route():
    is_table_query = rag_pipeline_module.RAGPipeline._is_table_query

    for question in (
        "What does braj input mean?",
        "What is the reference hindi?",
        "What is BLEU similarity?",
    ):
        assert not is_table_query(question)


def test_sentence_pair_count_alone_does_not_trigger_table_route():
    assert not rag_pipeline_module.RAGPipeline._is_table_query(
        "How many sentence pairs are there?"
    )


def test_dataset_split_still_triggers_table_route():
    assert rag_pipeline_module.RAGPipeline._is_table_query(
        "What is the dataset split?"
    )


def test_architecture_detail_detection_covers_model_configurations():
    is_architecture_query = rag_pipeline_module.RAGPipeline._is_architecture_detail_query
    positive_questions = (
        "How many LSTM units are in each layer?",
        "What kernel size and stride does the CNN use?",
        "What is the batch size and number of epochs?",
        "How many encoder layers does it have?",
    )

    assert all(is_architecture_query(question) for question in positive_questions)


def test_architecture_detail_detection_ignores_unrelated_questions_and_substrings():
    is_architecture_query = rag_pipeline_module.RAGPipeline._is_architecture_detail_query
    negative_questions = (
        "Who wrote the introduction?",
        "What is the main contribution?",
        "Is the design goal clear?",
        "The word reshaping appears",
    )

    assert all(not is_architecture_query(question) for question in negative_questions)


def test_architecture_evidence_terms_cover_lstm_chunk_and_reject_unrelated_chunk():
    class SyntheticChunk:
        def __init__(self, page_content):
            self.page_content = page_content

    matches_evidence = rag_pipeline_module.RAGPipeline._looks_like_architecture_evidence

    assert matches_evidence(SyntheticChunk("two stacked LSTM layers with 64 hidden units"))
    assert not matches_evidence(SyntheticChunk("The committee met on Tuesday."))


def test_multi_part_query_keeps_detailed_procedure_section():
    from langchain_core.documents import Document

    overview = Document(
        page_content="The device model uses a sensor and provides stable recognition.",
        metadata={"section_title": "System Architecture"},
    )
    detail = Document(
        page_content=(
            "To clean the filter, rinse it under running water and allow it to dry "
            "fully before reuse. This prevents residue from affecting operation."
        ),
        metadata={"section_title": "Maintenance Procedure"},
    )

    def answer_context(question):
        pipeline = rag_pipeline_module.RAGPipeline.__new__(rag_pipeline_module.RAGPipeline)
        pipeline._intercept_metadata_query = lambda *args: None
        pipeline._rewrite_query = lambda value: value
        pipeline._detect_sections = lambda value: ["model"] if "model" in value.lower() else []
        pipeline._build_conversation_context = lambda *args, **kwargs: ""
        pipeline._build_metadata_filter = lambda *args, **kwargs: None
        pipeline._is_table_query = lambda value: False
        pipeline._is_exact_fact_query = lambda value: False
        pipeline._retrieve = lambda *args, **kwargs: [(overview, 95.0), (detail, 90.0)]
        pipeline._exact_fact_evidence = lambda *args, **kwargs: []
        pipeline._is_architecture_detail_query = lambda value: False
        pipeline._trace_enabled = lambda: False
        pipeline.strict_grounding = False
        pipeline.history = type("History", (), {"add_entry": lambda self, **kwargs: None})()
        pipeline.llm_manager = type(
            "LLM", (), {"generate_answer": lambda self, **kwargs: "Synthetic answer"}
        )()
        pipeline.confidence_scorer = type(
            "Scorer", (), {"score": lambda self, **kwargs: {"composite_score": 90.0}}
        )()
        pipeline._get_retrieval_mode_display = lambda user_id=None: "synthetic"
        result = pipeline.query(user_id="synthetic-user", question=question)
        return result["context"]

    multipart_context = answer_context(
        "What is the device model, how is its filter cleaned, and why should it dry before reuse?"
    )
    assert any("rinse it under running water" in item["content"] for item in multipart_context)

    single_part_context = answer_context("What is the device model?")
    assert any("sensor" in item["content"] for item in single_part_context)
    assert all("rinse it under running water" not in item["content"] for item in single_part_context)
