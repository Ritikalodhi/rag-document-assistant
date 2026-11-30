# RAG Document Assistant API

## Base URL and version

The default local base URL is `http://localhost:8000`. The FastAPI application declares version **0.5.0**.

## Authentication

Register with `POST /api/auth/register` or log in with `POST /api/auth/login`. Both return a bearer access token and user details. Send that token on protected routes as:

```http
Authorization: Bearer <ACCESS_TOKEN>
```

`GET /` and `GET /api/health` are public health routes. The authentication endpoints (`POST /api/auth/register`, `POST /api/auth/login`, hidden Swagger helper `POST /api/auth/token`) are public. `GET /api/auth/me` and every other data route require a valid token. Every data route is scoped to the authenticated user; callers cannot choose another user through a request field.

Registration JSON fields: `email` (email format), `username` (3–32 characters), and `password` (at least 8 characters). Login JSON fields: `email` and `password`. Both return `access_token`, `token_type` (`bearer`), and `user` (`id`, `email`, `username`, `created_at`). Duplicate registration returns 400; invalid login returns 401. The `/api/auth/token` helper accepts OAuth2 form fields `username` (the account email) and `password`; it is excluded from the generated OpenAPI schema.

Example registration:

```bash
curl -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"user@example.com","username":"example-user","password":"<PASSWORD>"}'
```

Example protected request:

```bash
curl http://localhost:8000/api/documents \
  -H "Authorization: Bearer <ACCESS_TOKEN>"
```

## Health

### `GET /`

Public root health response: `status`, `message`, and the declared application `version`.

### `GET /api/health`

Public minimal health check. The current handler returns `status` and `rag_initialized`.

## Documents and uploads

All routes in this section require bearer authentication.

### `POST /api/upload`

Upload and synchronously ingest one multipart `file`. Optional query parameter: `collection_id`. Accepted file extensions are `.pdf`, `.txt`, `.docx`, and `.md`; the maximum size is 50 MiB. A successful response has `filename`, `success`, `message`, `chunks`, `doc_id`, and `collection_id` fields (nullable/defaults as declared by `UploadResponse`). An empty or unextractable document returns 422. Invalid filename or unsupported type returns 400; a file over the limit returns 413.

```bash
curl -X POST "http://localhost:8000/api/upload" \
  -H "Authorization: Bearer <ACCESS_TOKEN>" \
  -F "file=@document.pdf"
```

### `POST /api/upload/async`

Same multipart file types, 50 MiB limit, and optional `collection_id`; accepts upload and queues ingestion, returning HTTP 202 with `job_id`, `status`, and `message`. Invalid filename/type returns 400 and oversized file returns 413. The handler does not itself extract the document; job processing status, including processing errors, is available by polling the job route below. A dedicated 422 response for no extractable text is not emitted by this enqueue handler; downstream job behavior for that condition is not represented as an HTTP 422 here.

### `GET /api/upload/async/{job_id}`

Poll an authenticated user's async upload job. Returns `job_id`, `status`, `stage`, `progress`, `filename`, `collection_id`, `result`, and `error`. A missing job or a job owned by another user returns 404.

### `GET /api/documents`

List the authenticated user's documents. Response structure beyond the `documents` wrapper is unverified.

### `GET /api/documents/{doc_id}`

Get one of the authenticated user's documents. Missing document returns 404. Returned document fields are unverified.

### `DELETE /api/documents/{doc_id}`

Delete a document belonging to the authenticated user. A document not found by the pipeline returns 404. Success response fields are unverified.

### `POST /api/documents/{doc_id}/summarize`

Summarize a user's document. Response model fields: `success`, `filename`, `summary`, `cached`, and `error`. Missing document returns 404.

### `GET /api/documents/{doc_id}/suggested-questions`

Generate suggested questions for a user's document. Response model fields: `success`, `filename`, `questions`, and `error`. A missing document returns 404; other generation failures are returned in the response body with `success: false` and an empty `questions` list.

### `GET /api/documents/{doc_id}/study-notes`

Generate study notes for a user's document. Response structure is unverified. Missing document returns 404.

### `GET /api/documents/{doc_id}/tables`

Extract tables for a user's document. Response structure is unverified. The handler maps an unavailable PDF source to 404 and other table extraction failures to 400.

### `POST /api/documents/compare`

Compare two identifiers supplied in JSON as `document_a` and `document_b`. Response model fields: `success`, `document_a`, `document_b`, `comparison`, and `error`. Missing/invalid document according to the pipeline returns 404.

### `POST /api/documents/cross-analysis`

JSON body has optional `doc_ids` (array of strings). Response structure is unverified. Pipeline-reported failure returns 400.

## Query

### `POST /api/query`

Authenticated JSON request fields:

- `question` (string)
- `k` (integer, default is `TOP_K` from configuration; must be 1–30 inclusive)
- `filter` (optional object with `document_id`, `filename`, `collection`, `tags`, and/or `user`)
- `conversation_id` (optional string)

Values of `k` outside 1–30 are rejected with 422. Response model fields: `question`, `answer`, `context`, `retrieval_trace`, `confidence_score`, `grounded`, and `success`. Context entries contain `content`, `source`, optional `retrieval_relevance`, optional `confidence_percent`, and optional `page`.

```bash
curl -X POST http://localhost:8000/api/query \
  -H "Authorization: Bearer <ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"question":"Ask about your document","k":15}'
```

### `GET /api/query/stream`

Authenticated server-sent event stream. Query parameters: required `question`; `k` (default from `TOP_K`, range 1–30 inclusive); optional `filter` (JSON-encoded filter object) and `conversation_id`. A `k` outside the range returns 422. Invalid JSON in `filter` is ignored by the handler. Stream event schema is unverified.

```bash
curl -N "http://localhost:8000/api/query/stream?question=Ask%20about%20your%20document&k=15" \
  -H "Authorization: Bearer <ACCESS_TOKEN>"
```

## System

### `GET /api/stats`

Authenticated, per-user statistics. The response model contains only `collection_name`, `document_count`, and `bm25_docs`; it exposes no filesystem paths.

### `GET /api/analytics`

Authenticated, per-user analytics. Response structure is unverified.

## Collections

All routes require bearer authentication. Pipeline response field details are unverified unless stated.

- `POST /api/collections` — JSON body `{ "name": "..." }`; creates a collection.
- `GET /api/collections` — lists the authenticated user's collections.
- `GET /api/collections/{collection_id}` — gets a collection; missing collection returns 404.
- `PATCH /api/collections/{collection_id}` — JSON body `{ "name": "..." }`; renames a collection; missing collection returns 404.
- `DELETE /api/collections/{collection_id}` — deletes a collection; missing collection returns 404.

## Conversations

All routes require bearer authentication.

- `GET /api/conversations` — query parameter `limit`, default 100, range 1–1000; returns a `conversations` list and its `count`. Invalid limit returns 422.
- `DELETE /api/conversations/{entry_id}` — deletes one of the authenticated user's entries; missing entry returns 404.
- `PATCH /api/conversations/{entry_id}/title` — JSON body must contain nonempty `title`; empty title returns 422, missing entry returns 404. Success returns `success` and `title`.
- `POST /api/conversations/clear` — clears the authenticated user's conversation history.

## Export

Both routes require bearer authentication. Response payload depends on the selected format; the handlers return Markdown by default and PDF when `format=pdf`.

- `GET /api/documents/{doc_id}/export/summary` — query parameter `format` defaults to `markdown`; a missing document returns 404.
- `GET /api/export/history` — query parameters `format` (default `markdown`) and `limit` (default 100; no explicit range is declared in this handler).

## Versioning

Both routes require bearer authentication.

- `GET /api/documents/{doc_id}/versions` — list versions for a user's document; missing document returns 404. Response fields include `doc_id`, `filename`, and `versions`.
- `GET /api/documents/{doc_id}/versions/compare` — query parameters `v1` (default 1) and `v2` (default 2). Returns HTTP 400 for invalid or identical version numbers and 404 for a missing document or version, as mapped by the handler.

## Errors and operational notes

Authentication failures return 401 with `detail: "Could not validate credentials"` and a Bearer challenge. Unexpected server errors handled through the application's internal error helper return HTTP 500 with the generic message `Something went wrong while processing your request.`; details are logged on the server. Some handlers map pipeline errors to endpoint-specific 400 or 404 responses as noted above.

The application itself has no rate limiting. Put a reverse proxy or API gateway in front of it for production rate limiting.

Interactive Swagger UI is available at `/docs` when the server is running.
