---
name: review-and-harden
description: "Statically review generated or edited files across correctness, readability, simplicity, tests, integration, security, and definition-of-done, producing exact REVISE findings and a repair queue. Use after implementing a slice, before accepting a file, before merging, or when asked to review code for quality and security."
license: MIT
version: 0.1.0
tags:
  - code-review
  - security-review
  - quality-assurance
  - hardening
use_cases:
  - Review a newly implemented file or feature slice
  - Find correctness, security, and integration defects before merging
  - Produce exact REVISE findings and a repair queue
  - Apply deterministic security and definition-of-done gates
---

# Review and Harden

Review each file deterministically first, then apply the five review axes. A
finding is not a vague opinion: it names the file and the exact fix.

## Review procedure

1. **Deterministic gates (no model call needed):**
   ```bash
   # Security rules across source files
   python <toolkit>/scripts/check_gates.py --project . --task "<task>" --security-only --json

   # Test/source coherence for a test file (strict for pre-sandbox review)
   python <toolkit>/scripts/check_coherence.py --project . --file <path> --strict --json

   # Full cybersecurity + definition-of-done checklist
   python <toolkit>/scripts/check_gates.py --project . --task "<task>" --manifest manifest.json --json
   ```
   Any finding is `REVISE`: set `passed=false`, give the file + exact message,
   and queue the file for repair via the returned `repair_queue`.
2. **Reviewer pass.** If deterministic checks are clean, fill
   `assets/reviewer_prompt.txt` with `{file_path}`, `{api_summary}`, `{skills}`,
   and `{content}`, or evaluate the same axes manually:
   - Correctness against spec, including error paths and edges
   - Readability: intent-revealing names, no dead/commented code or debug output
   - Simplicity: no speculative abstraction, duplication, or unused surface
   - Tests: prove behavior, would fail if code were wrong, no ordering/sleep
   - Integration: entry point, persistence, dependencies, docs match the surface
   - Security: input validation, no injection/unsafe deserialization, no
     hardcoded secrets, safe error bodies, TLS verified
3. **Fail closed.** If the review cannot produce a parseable/complete verdict,
   do not approve; mark `REVISE` with the missing verdict.
4. **Record findings.** Keep `review.json` or a `REVIEW.md` containing
   `{passed, feedback, issues, repair_queue}`. Repairs go back to
   `implement-incrementally`; re-run the deterministic checks after each repair.

## Important constraints

- Read the applicable cards: `references/code-review-and-quality.md` and
  `references/security-and-hardening.md`.
- Never approve with a known failing test, `TODO`/`FIXME` marker, placeholder,
  or hardcoded secret.
- Deterministic acceptance tests (`tests/test_acceptance_spec.py`) are read-only;
  failures target the app entry point.
- Deterministic gate failures take precedence over model reviewer approval.
- Limit repeated review loops per file (default 2) to avoid infinite churn while
  never auto-approving unresolved deterministic failures.

## References

- `assets/reviewer_prompt.txt` - reviewer prompt template
- `references/code-review-and-quality.md`
- `references/security-and-hardening.md`
