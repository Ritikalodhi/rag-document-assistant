# Remaining RAG Audit

**Scope:** Static inspection of extraction/chunking, context construction, citations, and UI-visible scores/percentages only. I did not inspect `.env`, print secret values, run tests, or modify implementation files. Line references below point to the inspected source. Runtime environment overrides and infrastructure outside this repository are marked **unverified**.

**Prompt boundary:** The received request ends mid-sentence after the example `calling a heuristic "confidence" or`; any omitted continuation is **unverified** and is not covered below.

## 1. Extraction and chunking

### Loaders and upload path

`DocumentProcessor.load_document` dispatches PDFs to its PDF handler and other supported extensions through `_LOADERS` ([src/document_processor.py:37-44](src/document_processor.py#L37-L44), [src/document_processor.py:351-369](src/document_processor.py#L351-L369)):

```python
_LOADERS = {".txt": TextLoader, ".docx": Docx2txtLoader, ".md": TextLoader}
if ext == ".pdf":
    return self._load_pdf(path)
loader_cls = _LOADERS[ext]
```

The upload endpoint accepts PDF, TXT, DOCX, and Markdown, reads the upload, then calls `rag.add_document`; ingestion loads, splits, embeds, and indexes the file ([src/config.py:87-95](src/config.py#L87-L95), [src/main.py:254-279](src/main.py#L254-L279), [src/rag_pipeline.py:90-109](src/rag_pipeline.py#L90-L109)). The upload size limit is 50 MiB. A document’s actual processing strategy can be changed by environment variables; their runtime values were not inspected.

### PDF extraction, tables, empty files, OCR

The normal PDF path uses `pdfplumber`, extracts words and detected tables separately, removes prose words inside detected table bounding boxes, and reinserts formatted table rows at their vertical position ([src/document_processor.py:215-275](src/document_processor.py#L215-L275)):

```python
table_bboxes = [t.bbox for t in page.find_tables()]
for t in page.find_tables():
    rows = t.extract() or []
    table_texts.append(_format_table_rows(rows))
words = page.extract_words(x_tolerance=3, y_tolerance=3)
prose_words = [w for w in words if not _in_any_bbox(w, table_bboxes)]
```

The fallback branches are explicit ([src/document_processor.py:403-422](src/document_processor.py#L403-L422)):

```python
except Exception as e:
    logger.error(f"pdfplumber extraction failed for {path.name!r}: {e}")
    return self._fallback_pdf_load(path)
```

This usually retains detected tables, but a table can be silently omitted if `find_tables()` identifies a bounding box while `extract()` yields no rows: its words are excluded from prose and `_format_table_rows([])` returns an empty string ([src/document_processor.py:167-177](src/document_processor.py#L167-L177)). Tables missed by layout detection instead become prose and can be split as ordinary text. Blank PDF pages are skipped when page documents are assembled (`if p["text"].strip()`, [src/document_processor.py:392-402](src/document_processor.py#L392-L402)).

Scanned-PDF detection is only `len(text.strip()) < 100`; on a pdfplumber exception the implementation falls back to `PyPDFLoader` without another OCR detection pass ([src/ocr_processor.py:22-26](src/ocr_processor.py#L22-L26), [src/document_processor.py:371-408](src/document_processor.py#L371-L408)). If OCR dependencies are unavailable, the OCR helper logs and returns an empty list; OCR execution exceptions are re-raised ([src/document_processor.py:279-287](src/document_processor.py#L279-L287), [src/ocr_processor.py:35-52](src/ocr_processor.py#L35-L52)). Thus scanned or partially extractable files can yield no text or incomplete text; PDFs with at least 100 extracted characters will not be classified as scanned even if some pages are images.

**Claim (a): verified.** OCR returns one `Document` for the whole file and assigns metadata page zero ([src/document_processor.py:384-389](src/document_processor.py#L384-L389)):

```python
return [Document(
    page_content="\n".join(p["text"] for p in ocr_pages),
    metadata={"source": str(path), "ocr": True, "page": 0},
)]
```

`ocr_pdf` does embed textual `[Page N]` markers while joining page OCR text, but that does not set chunk page metadata ([src/ocr_processor.py:40-49](src/ocr_processor.py#L40-L49)). All OCR chunks inherit metadata `page: 0`, so the source-card page conversion displays Page 1 for every OCR chunk; later printed-page markers remain only inside chunk text.

Empty extraction is logged for the pdfplumber page path, but is not rejected there. The ingestion flow splits and calls `add_documents` without checking that `chunks` is nonempty, then stores document metadata with that chunk count ([src/document_processor.py:392-402](src/document_processor.py#L392-L402), [src/rag_pipeline.py:104-109](src/rag_pipeline.py#L104-L109), [src/rag_pipeline.py:135-144](src/rag_pipeline.py#L135-L144)). The upload may therefore be recorded successfully with zero searchable chunks. Empty behavior of each third-party loader at the installed version is **unverified**.

### Chunk sizes, boundaries, and metadata

Defaults are 1,000 characters per recursive chunk, 200-character overlap, minimum chunk size 150, and strategy `recursive` ([src/config.py:49-57](src/config.py#L49-L57)). `DocumentProcessor` receives `CHUNK_STRATEGY`; recursive splitting prefers paragraph breaks, then newlines, spaces, then arbitrary characters ([src/rag_pipeline.py:64-64](src/rag_pipeline.py#L64-L64), [src/document_processor.py:300-347](src/document_processor.py#L300-L347)):

```python
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "1000"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "200"))
CHUNK_STRATEGY = os.getenv("CHUNK_STRATEGY", "recursive").lower().strip()
...
separators=["\n\n", "\n", " ", ""]
```

These are target limits, not universal maximums: the optional sentence strategy uses a token splitter; semantic chunking uses semantic breakpoints. The current PDF table path deliberately stores each detected table as one atomic chunk ([src/document_processor.py:439-444](src/document_processor.py#L439-L444), [src/document_processor.py:556-580](src/document_processor.py#L556-L580)). An atomic table can exceed the configured chunk size. If table detection fails, the fallback prose splitter can divide table rows/cells. Prose splitting does not use sentence punctuation as a separator, so it can split a sentence at a space; the final empty-string separator permits character-level splitting when necessary. Tiny prose chunks may be merged into a prior chunk up to 1.5 times the configured size ([src/document_processor.py:607-650](src/document_processor.py#L607-L650)).

PDF page documents receive 0-based page metadata; the section-aware splitter detects headings and adds `page`, section/subsection numbers and titles, `section_path`, and source ([src/document_processor.py:392-399](src/document_processor.py#L392-L399), [src/document_processor.py:439-523](src/document_processor.py#L439-L523)). However, this section-aware path runs only when an input document has a `page` key ([src/document_processor.py:654-667](src/document_processor.py#L654-L667)); non-PDF loader output without page metadata will not receive those parsed section fields. Whether a deployed third-party loader version supplies page metadata is **unverified**.

```python
if documents and any("page" in d.metadata for d in documents):
    chunks = self._section_aware_split(documents)
else:
    chunks = self.text_splitter.split_documents(documents)
```

### Requested claim checks

| Claim | Audit result | Code evidence |
|---|---|---|
| (a) OCR returns one whole-file `Document` with `page=0`. | **Verified.** Page text markers exist only in content; metadata is page zero. | `metadata={"source": str(path), "ocr": True, "page": 0}` ([src/document_processor.py:384-389](src/document_processor.py#L384-L389)); `texts.append(f"[Page {i+1}]\n{text}")` ([src/ocr_processor.py:43-47](src/ocr_processor.py#L43-L47)). |
| (b) BM25-only results get fixed relevance 50.0 in hybrid mode. | **Refuted as stated.** BM25 results are normalized against the highest BM25 score in that result set. The `50.0` branch is the fallback when a fused item matches neither score map; pure BM25 mode has a separate `bm25_fallback` value of 60.0 for that exceptional lookup case. | `score / max_bm25_score` ([src/retriever.py:224-242](src/retriever.py#L224-L242)); fallback selection ([src/retriever.py:247-256](src/retriever.py#L247-L256)). |
| (c) Summary, notes, suggested questions, compare, and cross-analysis slice raw text at the stated sizes. | **Verified with per-operation details.** Summary uses 12,000 chars; notes 12,000; suggested questions 8,000; comparison independently uses 8,000 chars from each document; cross-analysis extracts concepts from the first 6,000 chars of each document before its synthesis prompt. | [src/summarizer.py:33-40](src/summarizer.py#L33-L40), [src/study_notes.py:48-50](src/study_notes.py#L48-L50), [src/suggested_questions.py:27-30](src/suggested_questions.py#L27-L30), [src/comparator.py:37-50](src/comparator.py#L37-L50), [src/cross_document.py:46-48](src/cross_document.py#L46-L48), [src/cross_document.py:72-88](src/cross_document.py#L72-L88). |
| (d) There is no rate limiting anywhere. | **Verified in the inspected application code; deployment edge controls are unverified.** The app has CORS middleware, but the search found no limiter/throttling implementation in the inspected `src` or `frontend/src`; API docs also state there is no current rate limiting. | API docs: “Currently no rate limiting.” ([API_DOCS.md:190](API_DOCS.md#L190)); app middleware registration ([src/main.py:135-141](src/main.py#L135-L141)). |

## 2. Context construction

`RAGPipeline._dedup_and_filter` hashes chunk content, removes duplicate content, applies section routing/rescue, and caps the final list to `k`; for multi-section requests it first reserves strong candidates for the requested sections, then fills by score ([src/rag_pipeline.py:1251-1338](src/rag_pipeline.py#L1251-L1338)). The default `TOP_K` is 15 ([src/config.py:57-57](src/config.py#L57-L57)), but `QueryRequest.k` is a plain integer with no `Field` bounds ([src/main.py:154-158](src/main.py#L154-L158)). Therefore `k` is a chunk-count cap, not a fixed prompt-size limit, and clients can request a larger value.

Deduplication is content-only, not source-aware:

```python
h = self._stable_content_hash(doc.page_content.strip())
if h not in seen:
    seen.add(h)
    deduped.append((doc, score))
```

([src/rag_pipeline.py:1260-1265](src/rag_pipeline.py#L1260-L1265)). Identical text from different files/pages collapses to the first occurrence, losing the other source’s metadata and source-card entry.

The LLM context is built from the final `unique_scored` list and includes all of its chunk text. It groups by `section_path` and sorts groups/chunks by page; there is no character or token budget or truncation in `_assemble_context` ([src/rag_pipeline.py:1381-1422](src/rag_pipeline.py#L1381-L1422)):

```python
for doc, _ in items_sorted:
    sections.append(f"<retrieved_document>\n{doc.page_content}\n</retrieved_document>")
```

The only explicit cap in this stage is chunk count. Large atomic tables, a high requested `k`, and the fixed grounding/security prompt can make the assembled prompt large; whether a provider rejects or truncates it is **unverified**.

There is an attribution gap in the prompt representation. The context heading includes a section path and a page number, but not the source filename, source ID, or a per-chunk number ([src/rag_pipeline.py:1412-1422](src/rag_pipeline.py#L1412-L1422)). Chunks from different files with the same section path can be grouped together without a source boundary. The UI context entries separately preserve basename, page, section, and subsection ([src/rag_pipeline.py:1346-1379](src/rag_pipeline.py#L1346-L1379)).

## 3. Citations and source cards

The backend source-card list is made from `unique_scored` after retrieval filtering and the final `k` cap ([src/rag_pipeline.py:1346-1379](src/rag_pipeline.py#L1346-L1379)); that same list is passed to `_assemble_context` before answer generation ([src/rag_pipeline.py:1818-1823](src/rag_pipeline.py#L1818-L1823)). Thus the cards represent the final prompt evidence pool, not the earlier full candidate pool. They are not claim-level citations: no code maps an answer sentence to a particular chunk, and the prompt does not assign source numbers.

The frontend’s so-called citation chips are just `i + 1` indices over `message.context` ([frontend/src/components/chat/MessageBubble.tsx:101-114](frontend/src/components/chat/MessageBubble.tsx#L101-L114)). The answer prompts explicitly prohibit source lists/citation markers ([src/llm.py:92-92](src/llm.py#L92-L92), [src/llm.py:173-173](src/llm.py#L173-L173)). In addition, `_assemble_context` reorders chunks by section/page while the context-card list remains in `unique_scored` order, and the prompt lacks the source numbers needed to connect those orders. The chips therefore identify displayed source cards, not citations attached to claims; a card may be present without supporting a particular answer claim.

```tsx
{message.context.map((source, i) => (
  <button ... aria-label={`Source ${i + 1}: ${source.source}`}>
    {i + 1}
  </button>
))}
```

For page labels, `_build_context_entries` takes `doc.metadata["page"]` and adds one for display ([src/rag_pipeline.py:1354-1367](src/rag_pipeline.py#L1354-L1367)). This is appropriate for normal 0-based PDF pages, but for OCR all pages carry metadata zero, so all OCR cards show Page 1 despite `[Page N]` markers in the text.

## 4. Scores, percentages, and dashboard labels

### Chat confidence badge

The badge receives `confidence_score.composite_score` and `grade`; it labels scores `>=70` “High confidence,” `>=50` “Medium confidence,” and lower scores “Low confidence,” and displays the rounded composite as a percentage ([frontend/src/components/chat/ConfidenceBadge.tsx:9-65](frontend/src/components/chat/ConfidenceBadge.tsx#L9-L65)). The backend composite uses the top-two average retrieval relevance (35%), grounding (40%), and completeness (25%), multiplies by a grounding gate, and caps some material omissions ([src/confidence_scorer.py:88-99](src/confidence_scorer.py#L88-L99), [src/confidence_scorer.py:118-179](src/confidence_scorer.py#L118-L179)). Completeness is heuristic for many questions and may use an LLM judge for broad/multi-part questions ([src/confidence_scorer.py:101-122](src/confidence_scorer.py#L101-L122)); grounding is a lexical/numeric-support heuristic ([src/confidence_scorer.py:762-779](src/confidence_scorer.py#L762-L779)).

```tsx
if (compositeScore >= 70) return 'high';
...
label: 'High confidence',
...
{Math.round(compositeScore)}%
```

The backend explicitly calls this a quality score, “not a calibrated probability” ([src/confidence_scorer.py:130-147](src/confidence_scorer.py#L130-L147)). The tooltip says “composite score,” which is appropriately qualified, but “High confidence” and the `%` badge can still be read as a probability or calibrated certainty. The label claims more than the score establishes.

### Source-card relevance percentage

The API exposes `retrieval_relevance` and the backwards-compatible alias `confidence_percent`, both copied from each final retrieval score ([src/rag_pipeline.py:1357-1365](src/rag_pipeline.py#L1357-L1365)). The drawer labels the value “Relevance”; the collapsed card shows only a percentage ([frontend/src/components/chat/SourceDrawer.tsx:126-129](frontend/src/components/chat/SourceDrawer.tsx#L126-L129), [frontend/src/components/chat/SourceCards.tsx:26-30](frontend/src/components/chat/SourceCards.tsx#L26-L30)).

```tsx
{source.confidence_percent !== undefined && (
  <span>· {source.confidence_percent}%</span>
)}
```

First-stage dense values are a clipped linear transform of Chroma distance; BM25 values are normalized against the maximum BM25 score in that result set ([src/retriever.py:218-242](src/retriever.py#L218-L242)). If the cross-encoder runs, its sigmoid outputs are rescaled within the candidate batch and combined with first-stage relevance; the reranker documents the result as a ranking score, not a calibrated probability ([src/reranker.py:101-145](src/reranker.py#L101-L145), [src/reranker.py:201-240](src/reranker.py#L201-L240)). Therefore “relevance” is a defensible label, but the percentage is a relative heuristic/ranking signal and must not be interpreted as “percent chance this chunk is relevant.” The legacy field name `confidence_percent` is semantically misleading even though the frontend drawer relabels it.

### “How I found this” and advanced trace

“How I found this” displays `message.context.length` as a chunk count and opens the same source-card list ([frontend/src/components/chat/MessageBubble.tsx:120-150](frontend/src/components/chat/MessageBubble.tsx#L120-L150)). It does not show a separate quality score. The separate “Advanced Trace” uses a generic key/value renderer ([frontend/src/components/chat/MessageBubble.tsx:154-170](frontend/src/components/chat/MessageBubble.tsx#L154-L170), [frontend/src/components/chat/MessageBubble.tsx:208-245](frontend/src/components/chat/MessageBubble.tsx#L208-L245)). Backend `retrieval_relevance_scores` and legacy `scores` are both per-chunk retrieval values; `scores` is copied from `confidence_percent`, not answer confidence ([src/rag_pipeline.py:1825-1836](src/rag_pipeline.py#L1825-L1836)). The raw `scores` key is ambiguous, but the renderer does not append a percent sign or relabel it as answer confidence.

### Analytics and dashboard numbers

Analytics UI fields and their backend derivation ([frontend/src/pages/AnalyticsPage.tsx:41-99](frontend/src/pages/AnalyticsPage.tsx#L41-L99), [src/rag_pipeline.py:2150-2227](src/rag_pipeline.py#L2150-L2227)):

| UI label / field | Backend computation | Audit |
|---|---|---|
| Total Documents / `total_documents` | `len(doc_store.list_summaries(user_id))` | User-scoped document count. |
| Total Chunks / `total_chunks` | User-filtered Chroma chunk count | Does not include BM25-only count; that is separately exposed as `bm25_indexed_chunks`. |
| Total Queries / `total_queries` | Counts user messages (or legacy conversation records) | Counts stored user query messages. |
| Queries Today / `queries_today` | User-message timestamps interpreted as UTC dates | A UTC-day count, not the browser’s local date. |
| Documents Summarized / `documents_summarized` | Counts user documents whose `summary` is non-null | A count, not summary quality. |
| Most Queried Document / `most_queried_document` | Counts every source entry in assistant-message contexts, then chooses the most frequent filename | **Label overstates the metric:** it counts source-chunk occurrences, not distinct queries that queried a document. Repeated chunks can contribute repeatedly. |
| Retrieval Mode / `retrieval_mode` | Literal string `"hybrid (dense + BM25)"` | **Not runtime telemetry:** it is hard-coded even though the retriever has dense-only and BM25 fallback modes. |
| Additional Telemetry | `bm25_indexed_chunks`, `total_collections`, `llm_provider`, `llm_model` | Numeric counts and configured provider/model strings, not quality scores. |

The most-queried and retrieval-mode issues are evidenced by ([src/rag_pipeline.py:2171-2175](src/rag_pipeline.py#L2171-L2175), [src/rag_pipeline.py:2196-2227](src/rag_pipeline.py#L2196-L2227)):

```python
for ctx in entries or []:
    src = ctx.get("source") or "Unknown"
    source_counts[src] = source_counts.get(src, 0) + 1
...
"retrieval_mode": "hybrid (dense + BM25)",
```

The Dashboard’s document/conversation/collection figures are frontend array lengths; “Study Notes” is a distinct-document count stored in browser localStorage, not a server-wide or cross-device count ([frontend/src/pages/DashboardPage.tsx:164-170](frontend/src/pages/DashboardPage.tsx#L164-L170), [frontend/src/pages/DashboardPage.tsx:590-610](frontend/src/pages/DashboardPage.tsx#L590-L610), [frontend/src/utils/notesProgress.ts:1-25](frontend/src/utils/notesProgress.ts#L1-L25)).

The Dashboard’s “% completed” reading indicator is set to `progress: 100` whenever the document detail page is opened, without recording pages read ([frontend/src/pages/DocumentDetailPage.tsx:34-42](frontend/src/pages/DocumentDetailPage.tsx#L34-L42)); it is therefore not a measured reading-completion percentage ([frontend/src/pages/DashboardPage.tsx:164-170](frontend/src/pages/DashboardPage.tsx#L164-L170), [frontend/src/pages/DashboardPage.tsx:373-379](frontend/src/pages/DashboardPage.tsx#L373-L379)). Upload percentages are also stage milestones, not continuously measured work: the job store maps `queued/parsing/chunking/embedding/indexing/completed` to fixed values `0/15/30/50/75/100` ([src/async_jobs.py:13-29](src/async_jobs.py#L13-L29)); the upload UI displays `status.progress` ([frontend/src/pages/UploadPage.tsx:118-136](frontend/src/pages/UploadPage.tsx#L118-L136)). These percentages indicate the current pipeline stage, not a validated fraction of elapsed or remaining work.

### Compare and cross-analysis labels

Compare displays `comparison.overall_match_percent` as “Overall Match Score” and calls it a “Similarity index” ([frontend/src/pages/ComparePage.tsx:193-216](frontend/src/pages/ComparePage.tsx#L193-L216)). The backend asks the LLM to return `"overall_match_percent": 0` and forwards that value from parsed JSON without a deterministic similarity computation or calibration ([src/comparator.py:12-25](src/comparator.py#L12-L25), [src/comparator.py:37-62](src/comparator.py#L37-L62)). This is an LLM-generated estimate, not a measured similarity index; the UI wording overstates its quantitative basis. Cross-analysis’s `concept.relevance` is an LLM-generated explanatory sentence, not a numeric score ([src/cross_document.py:27-36](src/cross_document.py#L27-L36), [frontend/src/pages/CrossAnalysisPage.tsx:145-153](frontend/src/pages/CrossAnalysisPage.tsx#L145-L153)).

```python
"overall_match_percent": data.get("overall_match_percent", 0)
```

## Audit summary

- OCR whole-file `Document` with `page=0`: **verified**; downstream source cards consequently show page 1 for all OCR chunks.
- Fixed BM25-only relevance of 50.0: **refuted as stated**; BM25 results are normalized; 50.0 is only a fallback for unmatched score-map keys outside the BM25 fallback mode.
- Raw-text truncation claims: **verified**, with limits of 12k summary, 12k notes, 8k suggestions, 8k per compared document, and 6k per document for concept extraction.
- Rate limiting: **none found in the inspected repository app code**; external proxy/WAF enforcement is **unverified**.
- Prompt construction has a chunk-count cap but no explicit prompt character/token budget; the prompt omits source filenames/IDs, and source chips are not claim-linked citations.
- UI score labels with the clearest overclaim risk: “High confidence”/percentage for an uncalibrated composite; “Overall Match Score”/“Similarity index” for an LLM-emitted number; “Most Queried Document” for source-context occurrence counts; and Dashboard reading `% completed` for a value set to 100 merely on opening a document.

**Verification limits:** This report is based on source inspection only. Actual configured chunk strategy/size, OCR availability and quality, provider-side prompt truncation, third-party loader metadata behavior, and any rate limiting outside this repository are **unverified**.
