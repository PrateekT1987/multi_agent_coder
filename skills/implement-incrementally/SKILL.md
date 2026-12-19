---
name: implement-incrementally
description: "Implement a planned product in thin, runnable vertical slices while applying incremental delivery, API/interface design, security hardening, and contract-aware prompting. Use when writing files from a manifest, extending an existing app, implementing a CLI/API module, or repairing code without breaking the public API."
license: MIT
version: 0.1.0
tags:
  - implementation
  - incremental-delivery
  - api-design
  - security
  - coding
use_cases:
  - Implement a planned product in thin runnable slices
  - Extend an existing app without breaking its public API
  - Write CLI or API modules with boundary validation
  - Repair implementation files with contract-aware guidance
---

# Implement Incrementally

Write one thin, complete slice at a time in manifest order. Keep the project
importable and existing tests passing after every step; do not build
speculative abstractions.

## Before writing a file

1. Get deterministic guidance for this exact step:
   ```bash
   python <toolkit>/scripts/skill_guidance.py --node coder --task "<task>" --file <path> --render
   ```
2. Get the authoritative public API of already-written source modules:
   ```bash
   python <toolkit>/scripts/check_coherence.py --project . --api-summary
   ```
3. If using a model pass, fill `assets/coder_prompt.txt` with `{task}`,
   `{architecture}`, `{plan}`, `{file_path}`, `{purpose}`, `{api_summary}`,
   `{skills}`, `{existing_files}`, and `{context}`. Otherwise apply the same
   rules directly.

## Implementation rules

- Apply `references/incremental-implementation.md`,
  `references/api-and-interface-design.md`, and
  `references/security-and-hardening.md`.
- Define request/response/error and CLI shapes before implementing them.
- Validate all input at the boundary; never hardcode secrets, never use
  dynamic code execution, direct OS command invocation, shell subprocesses,
  unsafe YAML loading, pickle/marshal on untrusted data, or disabled TLS
  verification.
- Import every name you use. In tests, reference only names in the API summary
  with exactly the listed parameters; never invent constants, functions,
  attributes, or keyword arguments.
- Never hide unfinished work with `# TODO`/`FIXME`; write the complete slice or
  leave the file for the next iteration.
- `requirements.txt` uses real current package names with `>=` pins (for example
  `fastapi>=0.110`, `python-dotenv`, not `dotenv`). Never invent versions.
- Validate Python syntax before persisting a file; discard/rewrite invalid output.
- Prefer real implementations in tests, then in-memory fakes, then mocks only at
  slow/non-deterministic boundaries.

## After writing

- If the file is Python source, run `check_coherence.py` on the project and
  `check_gates.py --project . --task "<task>" --security-only --json`.
- If it is a test, run `check_coherence.py --project . --file <path> --strict --json`.
- Hand the file to `review-and-harden` before considering the slice done.

## References

- `assets/coder_prompt.txt` - coder prompt template
- `references/incremental-implementation.md`
- `references/api-and-interface-design.md`
- `references/security-and-hardening.md`
