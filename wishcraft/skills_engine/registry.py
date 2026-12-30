"""Skill Registry and Declarative Multi-Skill Workflow Runner."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wishcraft.skills_engine.base import SkillBase
from wishcraft.skills_engine.skills_01_to_04 import (
    Skill01WishSpecPlanner,
    Skill02ChipGroundingDatasheet,
    Skill03NetlistGuardrail,
    Skill04SchematicErc,
)
from wishcraft.skills_engine.skills_05_to_08 import (
    Skill05PcbPlacement,
    Skill06PcbAutoroute,
    Skill07PcbDrcMfgExport,
    Skill08IncrementalEco,
)

ALL_SKILLS: tuple[SkillBase, ...] = (
    Skill01WishSpecPlanner(),
    Skill02ChipGroundingDatasheet(),
    Skill03NetlistGuardrail(),
    Skill04SchematicErc(),
    Skill05PcbPlacement(),
    Skill06PcbAutoroute(),
    Skill07PcbDrcMfgExport(),
    Skill08IncrementalEco(),
)

_SKILL_INDEX: dict[str, SkillBase] = {}
for _sk in ALL_SKILLS:
    _SKILL_INDEX[_sk.skill_id] = _sk
    _SKILL_INDEX[f"{_sk.step:02d}"] = _sk
    _SKILL_INDEX[str(_sk.step)] = _sk
    _SKILL_INDEX[_sk.mcp_tool_name] = _sk


def list_all_skills() -> list[dict[str, Any]]:
    return [s.descriptor() for s in ALL_SKILLS]


def get_skill(identifier: str) -> SkillBase | None:
    return _SKILL_INDEX.get(identifier.strip())


def run_workflow_file(workflow_path: str | Path, project_dir: str | Path, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    wf_p = Path(workflow_path).resolve()
    wf = json.loads(wf_p.read_text(encoding="utf-8"))
    steps_cfg = wf.get("steps") or []
    step_results: list[dict[str, Any]] = []
    global_params = dict(overrides or {})

    for item in steps_cfg:
        sid = str(item["skill_id"])
        sk = get_skill(sid)
        if sk is None:
            return {"ok": False, "error": f"Unknown skill in workflow: {sid}", "completed_steps": step_results}
        merged_params = {**dict(item.get("params") or {}), **global_params}
        res = sk.run(project_dir, merged_params)
        step_results.append(res.to_dict())
        if not res.ok:
            return {
                "ok": False,
                "workflow": wf.get("name", wf_p.stem),
                "failed_skill": sk.skill_id,
                "steps": step_results,
            }

    return {
        "ok": True,
        "workflow": wf.get("name", wf_p.stem),
        "project_dir": str(Path(project_dir).resolve()).replace("\\", "/"),
        "steps": step_results,
    }
