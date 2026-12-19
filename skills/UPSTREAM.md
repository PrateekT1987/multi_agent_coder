# Skill suite provenance and licensing

The engineering cards in `agentic-delivery-toolkit/cards/` and the duplicated
cards in stage `references/` directories are distilled from the Addy Osmani
agent-skills project at commit `301b02b12bff98e4688e6984af6556802322bbde`
(MIT). The full MIT license text is in
`agentic-delivery-toolkit/LICENSE-agent-skills.txt`, with copies alongside each
derived skill and attribution notes in `agentic-delivery-toolkit/UPSTREAM.md`
and `agentic-delivery-toolkit/cards/UPSTREAM.md`.

The deterministic scripts are standalone ports of the tools in this repository:
`app/skills/router.py`, `app/skills/registry.py`, `app/tools/gates.py`,
`app/tools/coherence.py`, `app/tools/acceptance.py`, `app/tools/sandbox.py`, and
the deterministic repair routing in `app/agents/nodes.py`. They intentionally
carry no dependency on the web service, LangGraph, or pydantic settings so any
coding agent can run them.

No upstream vendored hook, installer, or script file is executed by the skill
suite. The upstream snapshot under `app/skills/vendored/` remains provenance
only.
