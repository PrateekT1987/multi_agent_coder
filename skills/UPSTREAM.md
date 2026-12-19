# Skill suite provenance and licensing

The engineering cards in `agentic-delivery-toolkit/cards/` and the duplicated
cards in stage `references/` directories are distilled from
[`addyosmani/agent-skills`](https://github.com/addyosmani/agent-skills) at
commit `301b02b12bff98e4688e6984af6556802322bbde` (MIT). See
`LICENSE-addyosmani-agent-skills` in this directory.

The deterministic scripts are standalone ports of the tools in this repository:
`app/skills/router.py`, `app/skills/registry.py`, `app/tools/gates.py`,
`app/tools/coherence.py`, `app/tools/acceptance.py`, `app/tools/sandbox.py`, and
the deterministic repair routing in `app/agents/nodes.py`. They intentionally
carry no dependency on the web service, LangGraph, or pydantic settings so any
coding agent can run them.

No upstream vendored hook, installer, or script file is executed by the skill
suite. The upstream snapshot under `app/skills/vendored/` remains provenance
only.
