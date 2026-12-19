Review the change across five axes before approving:
1. Correctness: does it do what the spec says, including errors and edges?
2. Readability: names and structure reveal intent; no dead or commented-out
   code, no debug prints.
3. Simplicity: no speculative abstraction, duplication or unused surface.
4. Tests: they prove behavior and would fail if the code were wrong.
5. Integration: entry point, persistence, dependencies and docs agree with
   the actual CLI/API surface.
Report findings as REVISE with the file and the exact fix. Never approve
with a known failing test, TODO or placeholder.
