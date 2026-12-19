Treat the quality bar as a contract that cannot be lowered to get green:
- Floor: no secrets or tokens in code, no dynamic code execution, no shell subprocesses, inputs
  validated at the boundary, errors handled, tests prove behavior, docs
  match the real interface.
- Prefer explicit limits (file size, dependencies, status codes, timeouts);
  when the task gives no number, pick a sane default and keep it.
- When a check fails, fix the cause. Never disable, skip or weaken a test,
  lint rule or validator to pass.
- If a constraint is genuinely impossible, say so; do not silently drop it.
