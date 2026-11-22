import concurrent.futures
import threading
import time

from fastapi.testclient import TestClient


class QueryPipeline:
    def __init__(self, query):
        self.query = query


def make_client(monkeypatch, pipeline):
    from src import main as main_module

    monkeypatch.setattr(main_module, "rag", pipeline)
    monkeypatch.setitem(
        main_module.app.dependency_overrides,
        main_module.get_current_user_id,
        lambda: "test-user",
    )
    return TestClient(main_module.app)


def test_query_does_not_block_health_endpoint(monkeypatch):
    query_started = threading.Event()

    def slow_query(**kwargs):
        query_started.set()
        time.sleep(1.5)
        return {
            "question": kwargs["question"],
            "answer": "Synthetic answer",
            "context": [],
            "retrieval_trace": {},
            "confidence_score": {},
            "grounded": True,
            "success": True,
        }

    client = make_client(monkeypatch, QueryPipeline(slow_query))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        query_future = executor.submit(
            client.post, "/api/query", json={"question": "test question"}
        )
        assert query_started.wait(timeout=1)

        started = time.perf_counter()
        health_response = client.get("/api/health")
        elapsed = time.perf_counter() - started

        assert health_response.status_code == 200
        assert elapsed < 1.0
        assert query_future.result(timeout=3).status_code == 200


def test_query_internal_error_response_does_not_expose_exception(monkeypatch):
    def failed_query(**kwargs):
        raise Exception(r"secret path C:\data\x.pdf failed")

    client = make_client(monkeypatch, QueryPipeline(failed_query))

    response = client.post("/api/query", json={"question": "test question"})

    assert response.status_code == 500
    assert "secret" not in response.text
    assert "C:\\" not in response.text
