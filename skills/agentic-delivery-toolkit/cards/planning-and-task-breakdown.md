Plan before writing files:
1. List the artifacts and their dependency order (models -> storage ->
   CLI/API -> tests -> docs -> packaging).
2. Slice vertically: every step leaves a runnable, testable path, not
   "all models, then all endpoints".
3. Keep tasks to 1-3 files; split anything touching two independent subsystems.
4. For each task note the files, the acceptance check, and the risk.
5. Every planned file must be justified by the spec; merge small modules.
The plan is the ordered file manifest: no orphan files, no code written
during planning.
