# Vendored agent skills

Source: https://github.com/addyosmani/agent-skills
Commit: `301b02b12bff98e4688e6984af6556802322bbde`
License: MIT — see [LICENSE](LICENSE)
Vendored: 2026-11-10

Only the `SKILL.md` files selected by `app/skills/router.py` and the reference
checklists used by `app/tools/gates.py` are included. Runtime loads the
distilled cards in `../cards`, not these files: the snapshot keeps provenance
and makes regeneration auditable. Do not execute anything from this tree.
