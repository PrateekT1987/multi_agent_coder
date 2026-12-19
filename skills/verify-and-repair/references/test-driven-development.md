Tests are proof, not decoration:
- Write the failing test first, then the smallest code that passes, then
  refactor with the test green.
- Test outcomes (state, output, exit code), not which internal methods ran.
- Cover the happy path plus the boundaries the spec names: empty input,
  duplicates, missing IDs, malformed data, persistence across calls.
- Prefer real implementations, then an in-memory fake, then stubs; mock only
  slow or non-deterministic boundaries.
- Each test sets up its own state (tmp_path/monkeypatch) and asserts
  something specific. No ordering assumptions, sleeps or shared globals.
