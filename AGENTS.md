# AGENTS.md — WishCraft-EDA 8-Skill Guide for Coding & Hardware Agents (DSH / Claude Code / Codex / Antigravity)

Welcome to **WishCraft-EDA** (`#嘉立创EDA AI生态热身赛` · AI Agent Track).

## 8 Standalone Verifiable Hardware Skills

Read `skills/wishcraft-hardware-agent/SKILL.md` for routing rules, or load any individual step Skill directly:

1. `skills/01-wish-spec-planner/SKILL.md` (`skill_01_plan_wish_spec`)
2. `skills/02-chip-grounding-datasheet/SKILL.md` (`skill_02_ground_chips`)
3. `skills/03-netlist-guardrail/SKILL.md` (`skill_03_build_guarded_netlist`)
4. `skills/04-schematic-erc/SKILL.md` (`skill_04_build_schematic_erc`)
5. `skills/05-pcb-placement/SKILL.md` (`skill_05_place_pcb`)
6. `skills/06-pcb-autoroute/SKILL.md` (`skill_06_autoroute_pcb` — **100% self-developed 45° Octilinear A\* autorouter**)
7. `skills/07-pcb-drc-mfg-export/SKILL.md` (`skill_07_verify_drc_and_export`)
8. `skills/08-incremental-eco/SKILL.md` (`skill_08_apply_incremental_eco`)

## Quick CLI Commands

- List all 8 modular skills:
  `python -m wishcraft.cli list-skills`
- Test any single skill step-by-step:
  `python -m wishcraft.cli run-skill 01-wish-spec-planner --project ./test_board --params "{\"wish\": \"...\"}"`
  `python -m wishcraft.cli run-skill 06-pcb-autoroute --project ./test_board`
- Run full 7-step declarative workflow:
  `python -m wishcraft.cli run-workflow workflows/01_full_wish_to_gerber.json --project ./test_board`
- Run full unit tests & 4 competition benchmark cases:
  `python -m unittest discover -s tests -v`
  `python examples/run_benchmark_suite.py --all`
