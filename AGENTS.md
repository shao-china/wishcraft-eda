# AGENTS.md — WishCraft-EDA Guide for Coding & Hardware Agents (DSH / Claude Code / Codex / Antigravity)

Welcome to **WishCraft-EDA** (`#嘉立创EDA AI生态热身赛` · AI Agent Track).

## Quick Commands

- Check EasyEDA Pro (`lceda-pro`) environment:
  `python -m wishcraft.cli check-env`
- Synthesize a board from a single natural-language wish:
  `python -m wishcraft.cli wish "<一句话硬件需求>" --out ./output_board`
- Apply true incremental ECO revision (with designator locking & auto-rollback on physical violation):
  `python -m wishcraft.cli eco "<增量变更需求>" --project ./output_board`
- Run full unit test suite:
  `python -m unittest discover -s tests -v`
- Run all 4 competition benchmark cases:
  `python examples/run_benchmark_suite.py --all`
- Start MCP Server (`stdio` JSON-RPC 2.0):
  `python -m wishcraft.mcp_server`

## Agent Skill Entrypoint

Read `skills/wishcraft-hardware-agent/SKILL.md` for full tool orchestration rules, open-ended arbitrary chip grounding via `reflect_custom_chip` / `synthesize_from_netlist_json`, and zero-DRC verification workflows.
