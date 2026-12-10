# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Students, researchers, and analysts who work with long documents such as research papers, reports, and policy or technical documents. They need to ask questions and verify answers against the original source without reading every document in full.

## Product Purpose

Help people get correct, source-backed answers from long documents and check those answers against the original page. Success means answers are grounded in the documents and are honest when the requested information is not provided.

## Positioning

The product combines hybrid retrieval (dense search and BM25), reranking, and source-backed answers. Its research workflow also supports table-aware answers, multi-document analysis, and version comparison.

## Operating Context

Users work in an authenticated web research workspace. They upload PDF, TXT, DOCX, and Markdown files, organize documents into collections, ask questions across one or more sources, inspect cited page numbers and source text, and use document analysis and export features.

## Capabilities and Constraints

- Preserve all existing functionality and API contracts; requested product work is UI-only unless the user says otherwise.
- Do not fabricate metrics or mock data. Displayed numbers must come from real data.
- Confidence is a heuristic quality score, not a probability or accuracy measurement. Do not label it as accuracy or use overclaiming labels such as "High confidence %".
- Source cards must display real page numbers and real chunk text.
- Preserve the terminology: documents, collections, sources, confidence, and conversations.
- Existing capabilities include summaries, suggested questions, study notes, table extraction, document comparison, cross-document analysis, version comparison, analytics, and exports.

## Brand Commitments

- Confirmed palette direction: minimal and modern, white with a green/pine accent, with excellent light and dark modes.
- No brand logo or assets are established yet.
- Tone and typography remain undecided.

## Evidence on Hand

- The repository contains a FastAPI backend and a React/Vite frontend with an authenticated research workspace.
- Implemented source inspection includes page numbers and retrieved chunk text; preserve the real source content in this experience.
- The repository README documents the application's capabilities and API workflow. Do not invent testimonials, benchmarks, or other unsupported proof.

## Product Principles

- Ground answers in the user's documents and make sources verifiable.
- Be explicit when requested information is absent from the source.
- Represent confidence as a heuristic, not as certainty or measured accuracy.
- Keep analysis scoped to the user's selected documents and preserve tenant isolation.
- Preserve existing functionality and API contracts during UI work.

## Accessibility & Inclusion

- Meet WCAG AA contrast requirements.
- Support full keyboard navigation and visible focus states.
