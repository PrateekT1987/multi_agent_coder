A pipeline is the project's quality gate:
- Stages in order: install -> lint/format -> type check (if configured) ->
  tests -> build -> security audit.
- Pin dependencies and honour the lockfile; install with frozen/locked mode
  where the project expects it.
- Fail the build on any failing stage. Never use `|| true`, skips or xfail
  to get green.
- Cache only reproducible inputs; never cache secrets or workspace state.
- Run the same commands locally that CI runs, so failures are explainable.
