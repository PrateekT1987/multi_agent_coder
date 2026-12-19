Build one thin, complete slice at a time:
- Simplest thing that works first; no speculative abstraction or features.
- Touch only files the task requires. Note unrelated defects, do not fix them.
- One logical change per step; keep the project importable and existing
  tests passing after every step.
- Reuse the public API you already generated instead of re-implementing it.
- Keep modules small (under ~300 lines); split by responsibility.
- Finish the slice end to end (entry point + persistence + one test) before
  polishing docs, Docker or packaging.
