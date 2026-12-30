"""Base classes and pipeline artifact store for the 8 modular WishCraft-EDA Skills."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class SkillResult:
    ok: bool
    skill_id: str
    step: int
    name: str
    summary: str
    project_dir: str
    output_files: dict[str, str] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    diagnosis: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "skill_id": self.skill_id,
            "step": self.step,
            "name": self.name,
            "summary": self.summary,
            "project_dir": self.project_dir,
            "output_files": self.output_files,
            "metrics": self.metrics,
            "error": self.error,
            "diagnosis": self.diagnosis,
        }


def pipeline_dir(project_dir: str | Path) -> Path:
    p = Path(project_dir).resolve() / "pipeline"
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json_atomic(target: Path, payload: dict[str, Any]) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    return str(target).replace("\\", "/")


def read_json_file(target: Path) -> dict[str, Any]:
    return json.loads(target.read_text(encoding="utf-8"))


class SkillBase:
    """Abstract base class for an independently runnable and verifiable hardware development Skill."""

    skill_id: str = ""
    step: int = 0
    name: str = ""
    description: str = ""
    mcp_tool_name: str = ""
    default_params: dict[str, Any] = {}

    def descriptor(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "step": self.step,
            "name": self.name,
            "description": self.description,
            "mcp_tool_name": self.mcp_tool_name,
            "skill_md_path": f"skills/{self.skill_id}/SKILL.md",
            "default_params": self.default_params,
        }

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        raise NotImplementedError
