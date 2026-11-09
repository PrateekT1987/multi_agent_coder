Write the spec before the code, and keep it one page:
- Objective: one sentence on the user-visible outcome.
- Scope: what is in, and what is explicitly out.
- Surface: exact commands or endpoints, their inputs, outputs and errors.
- Data: where state lives, its schema, and the file/table name.
- Success criteria: testable conditions a stranger could check.
- Boundaries: always do X, ask first Y, never Z.
Do not add capabilities the task did not ask for. When the spec is ambiguous,
choose the simplest defensible reading and state the assumption in the plan.
