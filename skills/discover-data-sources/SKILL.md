---
name: discover-data-sources
description: "Find, evaluate, verify, profile, and document the data sources an agentic product needs. Use when a task requires datasets, open data, APIs, CSV/JSON/JSONL files, seed data, or when deciding where data should come from, how it is licensed, how it is accessed, what its schema is, and what fallback applies. Also use before planning any product that depends on real-world data."
license: MIT
version: 0.1.0
tags:
  - data-discovery
  - data-profiling
  - open-data
  - provenance
  - licensing
use_cases:
  - Find and verify datasets, APIs, or files for a new product
  - Profile CSV, TSV, JSON, JSONL, or text data sources
  - Document source licensing, schema, freshness, and fallback plans
  - Decide that no external data is required
---

# Discover Data Sources

Turn a data need into a verified, licensed, profiled, and documented source
decision before code is written. The output is `DATA_SOURCES.md` (and optional
machine-readable `data_sources.json`). Do not invent sources, licenses, rows, or
API behavior.

## Steps

1. **State the data need.** From the task, list required entities/fields,
   freshness, volume, update frequency, privacy sensitivity, and whether the
   data can be bundled, fetched at runtime, or only used for development.
2. **Search candidates.** Look for official/open data portals, public APIs,
   package datasets, and user-provided files. Prefer authoritative, stable,
   documentation-backed sources. Record exact URLs and access dates.
3. **Verify each candidate.** Confirm it is reachable from the current
   environment (or note the blocker). Check terms/license, authentication,
   rate limits, size, schema, and sample content. Never claim a source works
   without a response or file check.
4. **Profile local or remote data.** Run the standalone profiler script:
   ```bash
   python scripts/profile_data.py --source <path-or-url> --sample 5 --json
   ```
   Capture format, size, row count, columns, inferred types, null counts, and a
   small sample. For remote APIs, prefer a tiny documented request or saved
   sample; respect auth and rate limits.
5. **Choose and justify.** Pick the simplest reliable source. State why
   alternatives were rejected and what fallback is used (cached sample, local
   fixture, deterministic generator, or explicit failure). For sensitive data,
   avoid personal data and document redaction.
6. **Document.** Write `DATA_SOURCES.md` using
   `references/data-source-template.md`. Include provenance, license/terms,
   access/setup, schema, sample, retrieval date, refresh/fallback plan, and
   security/privacy notes.

## Rules

- A source is not "found" until you have verified access or clearly marked it
  unverified with the blocker.
- Record the license/terms and any attribution required; do not assume public
  means unrestricted.
- Keep secrets out of `DATA_SOURCES.md`; record environment variable names only.
- Store small samples/fixtures in a predictable path (for example `data/` or
  `tests/fixtures/`) and never commit large/private raw datasets.
- If no external data is needed, still write a short `DATA_SOURCES.md` saying so.

## References

- `references/data-source-checklist.md` - evaluation criteria and red flags
- `references/data-source-template.md` - required output format
