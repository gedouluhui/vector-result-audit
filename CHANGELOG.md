# Changelog

## 0.2.4 — 2026-11-30

- Add an explicit pytest retrieval-capture gate with SHA256-bound provenance manifests, bounded reads, and paired JSON/HTML publication with ordinary-failure rollback.
- Reuse validated/canonical contexts and call-scoped normalized vectors; add invariant corpus chunking to audit/compare.
- Add a fixed 10k-document/50-query/10-dimension benchmark with a conservative 30-second local threshold.

## Unreleased

- Add dependency-free CLI/API capture manifests with exact-byte SHA256, portable relative paths, timezone-qualified provenance, alias/incomparable-context rejection and vector-free metadata.
- Add PASS-artifact promotion that revalidates current baseline/candidate bytes and full comparison evidence, rejects one-byte mutations, and regenerates vector-free JSON/HTML plus a hash receipt.
- Preserve the existing single-manifest pytest gate through shared capture primitives and run CI on `v*` tags as well as branch pushes and pull requests.

## 0.2.3 — 2026-11-28

- Bound retrieval-audit memory and reject over-budget corpus/query fixtures before expansion.
- Strengthen the independent numerical oracle, corpus-dimension regression coverage, and delivery checks.
- Repair stale mutation-control anchors after the bounded top-k refactor; all 11 named assertion controls are verified.
- Align bilingual quickstarts, governance, support metadata, issue templates, and documentation validation.
- Record current-source verification separately from the historical v0.2.2 hosted CI receipts.

## 0.2.2

- Current source version at the time of this release. Publication status and supported environments are documented in [README.md](README.md).
