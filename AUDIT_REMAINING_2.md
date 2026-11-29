# Aperture remaining audit: storage, tests, benchmark

Read-only inspection; no app, test suite, or install command was run. Secret values are withheld. Line numbers below refer to the inspected working tree.

## 5. Storage and configuration

### S1 — PostgreSQL is provisioned but not part of the application runtime

- **Severity:** Medium
- **Status:** Confirmed
- **Evidence:** `src/db/database.py`, module scope, lines 1–8:

  ```python
  from sqlalchemy import create_engine
  from sqlalchemy.orm import sessionmaker, declarative_base

  DATABASE_URL = (
      "[REDACTED: tracked hard-coded PostgreSQL credential URL]"
  )

  engine = create_engine(DATABASE_URL)
  ```

  `src/db/init_db.py`, module scope, lines 1–4:

  ```python
  from src.db.database import Base, engine
  from src.db.models import User

  Base.metadata.create_all(bind=engine)
  ```

  `docker-compose.yml`, service declarations, lines 15–25, declares a `pgvector/pgvector:pg16` service, port mapping `5432:5432`, and `postgres_data` volume. `requirements.txt` does not list SQLAlchemy or a PostgreSQL driver. A source search found no imports of `src.db` outside the `src/db` package itself; no application startup path invokes `init_db.py`.
- **Documentation/config cross-check:** README lines 398–404 documents SQLite and local JSON/Chroma/BM25 paths; a search found no PostgreSQL mention in README or `requirements.txt`. The PostgreSQL service appears in Compose and the isolated `src/db` package only.
- **Impact:** Compose starts and persists a PostgreSQL service that the FastAPI runtime does not use. The separate tracked module has a fixed connection URL rather than reading environment configuration. Users and application records therefore do not become PostgreSQL-backed by starting Compose.
- **Reproduction:** `git ls-files src/db/database.py src/db/init_db.py`; inspect `src/main.py` initialization and search `src/` for `src.db`, `create_engine`, and `DATABASE_URL`.
- **Recommended fix:** Decide whether PostgreSQL is a supported runtime. If yes, make the app use an environment-provided URL, declare dependencies, and migrate actual stores; if no, remove the unused service/module and the tracked credential literal after reviewing deployment expectations.
- **Verifying test:** A startup/storage integration test against a disposable configured database should prove the intended backend and persistence. No such test is present in the tracked test inventory.

### S2 — Actual application records use SQLite, JSON, local files, Chroma, and a pickle index

- **Severity:** Medium
- **Status:** Confirmed
- **Evidence:** `src/auth/database.py`, `DB_PATH` and `get_conn`, lines 7–8 and 26–33:

  ```python
  DB_PATH = DATA_DIR / "users.db"
  DB_PATH.parent.mkdir(parents=True, exist_ok=True)
  ```

  ```python
  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row
  ```

  `src/doc_store.py`, `DocumentStore.__init__`, lines 23–30, defaults to `documents.json`; `src/history.py`, `ConversationManager.__init__`, lines 17–24, defaults to `conversations.json`; `src/doc_collections.py`, `CollectionStore.__init__`, lines 17–24, defaults to `collections.json`; and `src/versioning.py`, `DocumentVersionStore.__init__`, lines 13–20, defaults to `doc_versions.json`. Each resolves its path under `config.DATA_DIR`.

  `src/config.py`, lines 13–19:

  ```python
  PROJECT_ROOT = Path(__file__).parent.parent
  DATA_DIR     = PROJECT_ROOT / "data"
  DOCUMENT_DIR = DATA_DIR / "documents"
  CHROMA_DB_DIR = DATA_DIR / "chroma_db"
  ```

  `src/retriever.py`, `VectorRetriever.__init__`, line 29 sets `self._bm25_path = Path(config.DATA_DIR) / "bm25_index.pkl"`; lines 52–65 load and pickle that index. `src/rag_pipeline.py`, `RAGPipeline.__init__`, lines 63–88, constructs the retriever, history, document, collection, and version stores.
- **Runtime locations:** users: `data/users.db` (SQLite); source uploads: `data/documents/`; vectors: `data/chroma_db/`; document metadata/full text and summaries: `data/documents.json`; conversations: `data/conversations.json`; collections and membership: `data/collections.json`; versions: `data/doc_versions.json`; sparse retrieval: `data/bm25_index.pkl`; async jobs: Redis if startup connection succeeds, otherwise process memory. These are the code-configured paths; whether a deployment mounts/persists them depends on its volume configuration.
- **Impact:** Local JSON and index files are not automatically shared or transactionally coordinated across multiple app replicas. In-memory async jobs disappear on restart. This is a single-host persistence architecture unless an external shared storage layer is added.
- **Reproduction:** Inspect the cited constructors and `config.py`; compare `docker-compose.yml` volume declarations.
- **Recommended fix:** Document the supported single-instance persistence model, and require a shared durable store and migration plan before scaling the app horizontally.
- **Verifying test:** Storage-path tests should inject a temporary `DATA_DIR` and assert each store writes only to its configured backend. No integrated storage-backend test is present.

### S3 — Redis is optional at startup, but a later outage does not fall back

- **Severity:** High
- **Status:** Confirmed
- **Evidence:** `src/main.py`, `_build_job_store`, lines 96–109:

  ```python
  if redis is None:
      return AsyncJobStore()
  redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
  try:
      client = redis.from_url(redis_url, decode_responses=True)
      client.ping()
      return AsyncJobStore(redis_client=client)
  except Exception as exc:
      return AsyncJobStore()
  ```

  `src/async_jobs.py`, `AsyncJobStore._save` and `_load`, lines 98–109:

  ```python
  if self.redis_client is not None:
      self.redis_client.set(job_id, json.dumps(job))
      return
  self._memory[job_id] = job
  ```

  ```python
  if self.redis_client is not None:
      raw = self.redis_client.get(job_id)
      if not raw:
          return None
      return json.loads(raw)
  return self._memory.get(job_id)
  ```

  `src/async_jobs.py`, `list_queued_jobs`, lines 64–75, similarly uses Redis `keys()`/`get()` when a client exists. No Redis use for cache or rate limiting was found in `src/`.
- **Impact:** Redis availability gates durable async-job tracking, not application startup. If Redis is unreachable during startup, jobs are process-local and lost on restart. If Redis becomes unreachable after a successful startup ping, Redis operations raise through job creation, status, or worker operations; there is no subsequent memory fallback. Compose's app service depends on Redis health, but local startup does not require it.
- **Reproduction:** Start with Redis absent to exercise the fallback path; separately construct a Redis-backed store, then make its client operations fail and call `create_job`/`get_job`. This audit did not run those experiments.
- **Recommended fix:** Decide and document whether Redis is required. If runtime fallback is intended, implement and test safe transition behavior; otherwise return a clear service-unavailable response and alert on Redis loss.
- **Verifying test:** Add tests for startup ping failure and a post-start Redis operation failure; assert the documented persistence/error behavior and user scoping.

### S4 — A tracked file contains hard-coded database credentials; `.env` is ignored

- **Severity:** High
- **Status:** Confirmed
- **Evidence:** `git ls-files` lists `src/db/database.py`; that tracked file has a hard-coded PostgreSQL URL at lines 4–6 (value intentionally withheld). `git ls-files` lists the root `.gitignore`, whose lines 36–42 include:

  ```gitignore
  # Environment Variables
  .env
  .env.test
  .env.local
  .env.*
  .env.*.local
  ```

  `git check-ignore -v .env` identified `.gitignore:38` as the matching rule. `.env` exists locally and is ignored; `.env.example` does not exist locally and neither `.env` nor `.env.example` is tracked. Tracked file names only: `src/db/database.py` is the credential-bearing candidate; no tracked `.env` file was found. No secret values are reproduced here.
- **Impact:** Anyone with repository access can read the fixed database credential from the tracked source. It appears attached to the unused PostgreSQL module (S1), but should still be treated as exposed if it ever authenticated to a reachable database.
- **Reproduction:** `git ls-files` plus inspection of `src/db/database.py` lines 4–8; the sensitive literal is omitted from this report.
- **Recommended fix:** Remove the credential from tracked source, use a required environment setting or secret manager, and rotate the credential if it was ever used outside disposable local development.
- **Verifying test:** A repository secret scan should report no credential literals in tracked files, while configuration tests verify missing production credentials fail safely. No secret-scan test was found.

### S5 — Compose and local setup persist data differently and do not consume the same port configuration

- **Severity:** Medium
- **Status:** Confirmed
- **Evidence:** `docker-compose.yml`, app service, lines 26–42:

  ```yaml
  app:
    build: .
    ports:
      - "8000:8000"
    depends_on:
      redis:
        condition: service_healthy
    environment:
      # app environment entries omitted here where they contain credentials
      - REDIS_URL=redis://redis:6379/0
    volumes:
      - app_data:/app/data
  ```

  Compose declares named `app_data`, `redis_data`, and `postgres_data` volumes at lines 49–52; it does not bind-mount the repository's `data/` directory. `Dockerfile`, lines 23–28, exposes 8000 and runs Uvicorn on 8000. Local `src/main.py`, lines 652–654, also runs Uvicorn on 8000. However, `src/config.py` line 67 reads `API_PORT`, while the local `uvicorn.run` call does not use that setting. Compose publishes Redis 6379 and PostgreSQL 5432 as well as API 8000; the local app does not itself start those services. Compose app service depends on Redis, not Postgres (compose lines 30–32). Compose also does not define the React frontend service.
- **Impact:** Docker and local execution can use different data sets: local storage is under repository `data/`, while Compose stores `/app/data` in a named Docker volume. Compose does not automatically import local data. `API_PORT` in the documented/local environment is not honored by the `__main__` Uvicorn call. Starting Postgres does not make the app use Postgres (S1).
- **Reproduction:** Compare `docker-compose.yml` volumes and ports with `src/config.py` and the `__main__` block in `src/main.py`.
- **Recommended fix:** Document the deliberate data separation or bind-mount a chosen host data directory; make the local server consume the configured port; keep Compose service descriptions aligned with actual runtime dependencies.
- **Verifying test:** A deployment smoke test should verify port selection, persistent data across container recreation, and that app startup has only the declared required services. No Docker integration test is present.

## 6. Test coverage map

The tracked test inventory includes the files named below. The quoted test declarations are evidence of what is explicitly exercised; this audit did not run tests.

| Pipeline or service stage | Existing coverage | Assessment |
|---|---|---|
| Ingestion / upload lifecycle and rollback | `tests/test_document_source_lifecycle.py::test_sync_upload_keeps_source_file`, `test_async_upload_keeps_source_file`, delete/missing-source tests; `tests/test_ingestion_rollback.py`; `tests/test_background_worker_retry.py`; `tests/test_duplicate_upload.py`; `tests/test_upload_path_traversal.py` | Present for lifecycle/rollback and selected boundaries. |
| Extraction / table extraction | `tests/test_table_extractor.py` | Present for table schema and a few file cases; broader extraction was audited previously and is out of scope here. |
| Chunking | No dedicated chunk boundary/metadata test file or chunk-strategy test was found in the tracked test inventory. | **No direct dedicated test identified.** |
| Dense retrieval | `tests/test_retriever_fallback.py` tests fusion/fallback through synthetic lists; it does not exercise a persisted Chroma query. | Partial; no explicit dense index integration test identified. |
| BM25 and RRF | `tests/test_retriever_fallback.py::test_empty_dense_falls_back_to_sparse` and `test_dense_and_sparse_uses_hybrid_mode` | Basic fallback/mode coverage exists; no direct RRF rank/score calibration or persisted BM25 reload test identified. |
| Reranking | `tests/test_reranker_scoring.py` | Present for score combination, unavailable mode, demotion, and top-k behavior. |
| Context assembly | `tests/test_rag_pipeline_section_filtering.py` includes section-aware selection; `tests/test_conversation_memory.py` checks memory separation | No direct prompt-context ordering, token/character budget, or source-to-context trace test identified; context construction itself was audited previously and is not re-audited here. |
| Generation | `tests/test_llm_fallbacks.py` exercises fallback/retry and prompt properties with fakes | Provider failure behavior covered; no live provider integration test identified. |
| Grounding / confidence | `tests/test_grounding_score.py`, `tests/test_completeness_score.py`, `tests/test_composite_score.py`, `tests/test_llm_judge_routing.py`, `tests/test_answerability_completeness.py` | Substantial unit coverage. |
| Citations | No citation-specific test file or test name was found in the tracked test inventory. | **No direct citation generation/validation test identified.** |
| Streaming | `tests/test_stream_failure.py`, `tests/test_conversation_memory.py` | Failure handling and history behavior covered; no end-to-end SSE protocol/client-consumption test identified. |
| Auth | `tests/test_auth_duplicate_username.py`, `tests/test_secret_key_centralization.py`, `tests/test_stats_security.py`, plus authenticated version endpoint tests | Present for selected auth and access paths; no full signup/login/token lifecycle integration test identified. |
| Multi-tenancy | `tests/test_multi_tenant_isolation.py`, plus analytics/stats/version tests | Present for core JSON stores and selected endpoints; no two-user end-to-end retrieval/index isolation test identified. |
| Async jobs | `tests/test_async_jobs.py`, `tests/test_background_worker_retry.py` | Memory store and worker retry covered; Redis startup failure/outage behavior is not directly tested. |
| Exports | `tests/test_conversation_memory.py` tests history export schema/fallback | History export covered; summary/study-note export formats and HTTP download headers have no dedicated test identified. |
| Compare / cross-document analysis | No dedicated comparison or cross-analysis test file was found in the tracked test inventory. | **No direct stage test identified.** |
| Deployment/storage backends | No Docker/PostgreSQL/Redis integration test file was found in the tracked test inventory. | **No deployment integration test identified.** |

Example declarations from the tracked suite:

```python
# tests/test_async_jobs.py:4–5
def test_async_job_store_tracks_status_and_result():
    store = AsyncJobStore(redis_client=None)
```

```python
# tests/test_retriever_fallback.py:20–24
def test_dense_and_sparse_uses_hybrid_mode():
    dense = [(DummyDoc("Dense doc"), 0.9)]
    sparse = [(DummyDoc("Sparse doc"), 0.8)]
    fused, mode = VectorRetriever._compose_results(dense, sparse, k=4)
```

```python
# tests/test_reranker_scoring.py:118
def test_rerank_cross_encoder_can_demote_top_candidate(monkeypatch):
```

### High-value missing tests to add (proposal only)

1. **`test_redis_startup_unavailable_uses_documented_mode`** — simulate `ping()` failure and assert startup selects the documented fallback/error policy; use a fake Redis client.
2. **`test_redis_outage_after_startup_is_controlled`** — make `get`/`set`/`keys` fail after successful setup and assert no uncaught raw backend error leaks; fake client only.
3. **`test_compose_data_volume_persists_runtime_stores`** — start a disposable app container, write a synthetic user/document record, recreate it, and assert the intended persistence; isolated temporary volume.
4. **`test_configured_database_backend_is_used`** — if PostgreSQL is intended, provide a disposable test URL and assert actual user persistence uses it; otherwise assert the unused backend is absent from app startup.
5. **`test_reranker_order_is_stable_for_ties`** — assert deterministic ranking for tied scores; synthetic chunks with stable IDs.
6. **`test_citations_reference_prompted_chunks`** — assert every emitted source/citation ID maps to a chunk actually passed to generation; synthetic chunks with page metadata.
7. **`test_sse_stream_protocol_end_to_end`** — assert event sequence, JSON shape, terminal event, and failure framing with a fake generator.
8. **`test_two_user_retrieval_filters_dense_and_bm25`** — index synthetic chunks for two users and verify each query returns only its owner's content in both stores.
9. **`test_export_summary_and_notes_download_contract`** — assert status, media type, filename header, and content shape for synthetic document outputs.
10. **`test_chunk_boundaries_preserve_synthetic_table_rows_and_metadata`** — create synthetic prose/table pages at chunk boundaries and assert stable page, section, and chunk identity metadata.

These are proposals; none was implemented or run during this audit.

## 7. Benchmark template and runner design

The companion `benchmark_template.csv` has 20 placeholder-only rows: two per requested category. `required answer points` and `relevant pages/chunks` are intentionally blank for human annotation. The placeholder questions and document labels contain no document facts.

**Runner design (not implemented):** Read the filled CSV, assign a run ID, and submit each question through the same authenticated query pipeline used by the app. Add instrumentation around dense retrieval, BM25, RRF, reranking, section filtering, final selection, context assembly, and generation to record elapsed time from a monotonic clock and ordered chunk IDs at each stage. Record the model/provider identifier and token usage only when returned by the provider; where unavailable, leave token fields empty rather than fabricate values. Store raw observed results in JSONL/CSV with the query, document/user scope, run settings, per-stage measurements, answer, source IDs, and errors. Compare outputs against the human-filled required points and page/chunk references using explicit criteria; report measured results separately from judgments. Repeat runs and record configuration/version metadata so latency and retrieval changes can be compared.

## Three findings that matter most

1. **S4 — Tracked hard-coded database credential:** treat it as exposed if it was ever used beyond disposable local development; remove/rotate it.
2. **S3 — Redis outage after startup:** current fallback applies only at startup; later Redis loss breaks job operations without switching to memory or returning a deliberate service-unavailable result.
3. **S1 — PostgreSQL is disconnected from app runtime:** Compose provisions it, while application state remains in SQLite/JSON/local vector/index files; deployment expectations can therefore be wrong.
