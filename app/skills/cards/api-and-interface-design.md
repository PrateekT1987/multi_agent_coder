Design the contract before the implementation:
- Name resources and operations from the task's vocabulary; one way to do
  each thing.
- Define request, response and error shapes first, then implement them.
- Validate at the boundary; choose 400/404/409/422 deliberately and never
  leak internals or stack traces to callers.
- List endpoints paginate; filters are query parameters; updates are partial
  (PATCH) when the spec allows.
- Do not expose helpers or storage details as public API.
- Keep status codes, field names and error codes consistent everywhere.
