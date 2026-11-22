import src.llm as llm_module


def test_audit_and_normalize_answer_is_noop_for_learning_rate_value():
    answer = "**Learning Rate:** 0.001 with a cosine schedule"

    assert llm_module.LLMManager.audit_and_normalize_answer(
        "What is the learning rate?", answer, ""
    ) == answer


def test_audit_and_normalize_answer_is_noop_for_multiline_answer():
    answer = "Summary\n- First supported point\n- Second supported point"

    assert llm_module.LLMManager.audit_and_normalize_answer(
        "Summarize the document", answer, "context"
    ) == answer


def test_both_prompt_templates_include_derivation_rule_and_context_delimiters():
    derivation_rule = (
        "Simple derivations from explicitly stated numbers are allowed "
        "(e.g. '30 frames, each a 63-dimensional vector' gives an input shape "
        "of (30, 63)). Label them 'Derived:' and show the source numbers. "
        "Never derive anything that needs outside knowledge or assumptions."
    )

    for template in (llm_module._QA_TEMPLATE, llm_module._MEMORY_QA_TEMPLATE):
        assert derivation_rule in template.template
        assert "<retrieved_context>" in template.template
        assert "</retrieved_context>" in template.template


class FakeResponse:
    content = "fallback answer"


class FakeLLM:
    def __init__(self, model_name):
        self.model_name = model_name

    def invoke(self, prompt):
        if self.model_name == "bad-primary":
            raise RuntimeError("model unavailable")
        return FakeResponse()

    def stream(self, prompt):
        if self.model_name == "bad-primary":
            raise RuntimeError("model unavailable")
        yield FakeResponse()


class CapturingLLM:
    def __init__(self):
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return FakeResponse()

    def stream(self, prompt):
        self.prompts.append(prompt)
        yield FakeResponse()


class CountingLLM:
    def __init__(self, failures=None):
        self.failures = list(failures or [])
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return FakeResponse()


def _make_manager(primary, fallbacks=None, max_retries=3):
    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.provider = "gemini"
    manager.max_retries = max_retries
    manager.model_name = "primary"
    manager.llm = primary
    manager._fallback_llms = fallbacks or []
    return manager


def test_invoke_uses_configured_fallback(monkeypatch):
    monkeypatch.setattr(llm_module, "LLM_FALLBACK_MODEL", "good-fallback")
    monkeypatch.setattr(llm_module, "_GEMINI_FALLBACK_MODELS", ())

    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.provider = "gemini"
    manager.temperature = 0
    manager.max_retries = 1
    manager.request_timeout = 1
    manager.model_name = "bad-primary"
    manager.llm = FakeLLM("bad-primary")
    manager.fallback_model_name = None
    manager._fallback_llm = None
    manager._fallback_llms = []
    manager._build_llm = lambda model_name: FakeLLM(model_name)
    manager._configure_default_fallbacks()

    assert manager._invoke("question") == "fallback answer"


def test_quota_exhaustion_does_not_retry_same_model(monkeypatch):
    primary = CountingLLM([RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")])
    manager = _make_manager(primary, max_retries=3)
    sleeps = []
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)

    assert manager._invoke_with_retry(primary, "question") is None
    assert primary.calls == 1
    assert sleeps == []


def test_quota_exhaustion_moves_to_next_fallback_model():
    primary = CountingLLM([RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")])
    fallback = CountingLLM()
    manager = _make_manager(primary, [("fallback", fallback)], max_retries=3)

    assert manager._invoke("question") == "fallback answer"
    assert primary.calls == 1
    assert fallback.calls == 1


def test_not_found_error_skips_retries_and_uses_fallback(monkeypatch):
    class NotFoundError(RuntimeError):
        status_code = 404

    primary = CountingLLM([NotFoundError("model not found")])
    fallback = CountingLLM()
    manager = _make_manager(primary, [("fallback", fallback)], max_retries=3)
    sleeps = []
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)

    assert manager._invoke("question") == "fallback answer"
    assert primary.calls == 1
    assert fallback.calls == 1
    assert sleeps == []


def test_permission_error_is_not_retried(monkeypatch):
    class PermissionError(RuntimeError):
        status_code = 401

    primary = CountingLLM([PermissionError("permission denied")])
    manager = _make_manager(primary, max_retries=3)
    sleeps = []
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)

    assert manager._invoke_with_retry(primary, "question") is None
    assert primary.calls == 1
    assert sleeps == []


def test_transient_failure_keeps_existing_retry_behavior(monkeypatch):
    primary = CountingLLM([RuntimeError("503 service unavailable")])
    manager = _make_manager(primary, max_retries=3)
    sleeps = []
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)

    assert manager._invoke_with_retry(primary, "question") == "fallback answer"
    assert primary.calls == 2
    assert sleeps == [1.0]


def test_transient_timeout_uses_all_configured_attempts(monkeypatch):
    primary = CountingLLM([TimeoutError("request timed out") for _ in range(3)])
    manager = _make_manager(primary, max_retries=3)
    sleeps = []
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)

    assert manager._invoke_with_retry(primary, "question") is None
    assert primary.calls == 3
    assert sleeps == [1.0, 2.0]


def test_all_quota_exhausted_models_keep_final_error_behavior():
    primary = CountingLLM([RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")])
    fallback_a = CountingLLM([RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")])
    fallback_b = CountingLLM([RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")])
    manager = _make_manager(
        primary,
        [("fallback-a", fallback_a), ("fallback-b", fallback_b)],
        max_retries=3,
    )

    try:
        manager._invoke("question")
    except RuntimeError as error:
        assert str(error) == "LLM invocation failed after all retries and fallbacks"
    else:
        raise AssertionError("Expected all-fallback invocation to fail")

    assert primary.calls == 1
    assert fallback_a.calls == 1
    assert fallback_b.calls == 1


def test_stream_uses_configured_fallback(monkeypatch):
    monkeypatch.setattr(llm_module, "LLM_FALLBACK_MODEL", "good-fallback")
    monkeypatch.setattr(llm_module, "_GEMINI_FALLBACK_MODELS", ())

    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.provider = "gemini"
    manager.temperature = 0
    manager.max_retries = 1
    manager.request_timeout = 1
    manager.model_name = "bad-primary"
    manager.llm = FakeLLM("bad-primary")
    manager.fallback_model_name = None
    manager._fallback_llm = None
    manager._fallback_llms = []
    manager._build_llm = lambda model_name: FakeLLM(model_name)
    manager._configure_default_fallbacks()

    assert "".join(manager.stream_answer("context", "question")) == "fallback answer"


def test_normal_answer_prompt_requires_multi_chunk_synthesis():
    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.model_name = "capturing"
    manager.llm = CapturingLLM()
    manager._fallback_llms = []
    manager.max_retries = 1

    assert manager.generate_answer("chunk one\nchunk two", "multi-part question") == "fallback answer"

    prompt = manager.llm.prompts[0]
    assert "one evidence set, not as a single best-match excerpt" in prompt
    assert "Combine complementary facts across chunks" in prompt
    assert "only when it is supported by the retrieved context" in prompt
    assert "provenance claims" in prompt
    assert "Expected" in prompt
    assert "atomic coverage check" in prompt


def test_stream_answer_prompt_requires_multi_chunk_synthesis():
    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.model_name = "capturing"
    manager.llm = CapturingLLM()
    manager._fallback_llms = []

    assert "".join(manager.stream_answer("chunk one\nchunk two", "multi-part question")) == "fallback answer"

    prompt = manager.llm.prompts[0]
    assert "one evidence set, not as a single best-match excerpt" in prompt
    assert "Combine complementary facts across chunks" in prompt
    assert "only when it is supported by the retrieved context" in prompt
    assert "provenance claims" in prompt
    assert "Expected" in prompt
    assert "atomic coverage check" in prompt


def test_memory_answer_prompt_preserves_history_and_shared_guidance():
    manager = llm_module.LLMManager.__new__(llm_module.LLMManager)
    manager.model_name = "capturing"
    manager.llm = CapturingLLM()
    manager._fallback_llms = []
    manager.max_retries = 1

    answer = manager.generate_answer(
        "chunk one\nchunk two",
        "follow-up question",
        history="User: earlier question\nAssistant: earlier answer",
    )

    assert answer == "fallback answer"
    prompt = manager.llm.prompts[0]
    assert "User: earlier question" in prompt
    assert "one evidence set, not as a single best-match excerpt" in prompt
    assert "Output clean, well-formatted Markdown" in prompt
    assert "Do not repeat or rephrase the user's question" in prompt
    assert "provenance claims" in prompt
    assert "Expected" in prompt
    assert "atomic coverage check" in prompt
