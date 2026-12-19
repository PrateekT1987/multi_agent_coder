# Definition of done

A deliverable is done only when all applicable checks pass:

- [ ] Python syntax valid across all project files
- [ ] Test/source coherence passes (no invented names, signatures, modules, or
      bad mock targets)
- [ ] Security gate passes (no dynamic code execution, shell subprocesses, unsafe deserialization,
      unsafe YAML, disabled TLS, hardcoded secrets)
- [ ] No TODO/FIXME markers in shipped code
- [ ] Tests exist and prove documented behavior (happy paths + edge cases)
- [ ] CLI acceptance tests generated from the spec pass unchanged
- [ ] `--help`, missing-argument errors, persistence, and documented commands
      match the spec
- [ ] README documents install, run, test, env vars, data sources, and commands
- [ ] Dockerfile present, runnable, non-root when requested
- [ ] Dependencies declared with real package names
- [ ] Runnable entry point exists (`__main__` block or FastAPI/Flask app)
- [ ] `.env.example` lists secret names only; `.env` is untracked
- [ ] Final `validate_delivery.py` reports `"passed": true`
- [ ] `REPORT.md` records commands, results, data sources, and limitations
