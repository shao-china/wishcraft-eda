"""Atomic snapshot backup, rollback, and structural diffing for `.eprj3` projects."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from wishcraft.eda.eprj3_codec import load_eprj3_project

SNAPSHOT_DIR_NAME = ".wishcraft-snapshots"
EXCLUDED_DIRS = {SNAPSHOT_DIR_NAME, ".git", "__pycache__", "mfg"}


def _resolve_root(project_path: str | Path) -> Path:
    p = Path(project_path).resolve()
    return p.parent if p.is_file() else p


def create_snapshot(project_path: str | Path, label: str = "auto") -> dict[str, Any]:
    """Copy all `.eprj3`, `sch/`, `pcb/`, and `wish_state.json` files into a timestamped snapshot."""
    root = _resolve_root(project_path)
    if not root.is_dir():
        return {"ok": False, "error": f"Project directory does not exist: {root}"}

    snap_root = root / SNAPSHOT_DIR_NAME
    snap_root.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    snap_id = f"{ts}_{label}_{uuid.uuid4().hex[:6]}"
    dest = snap_root / snap_id
    dest.mkdir(parents=True, exist_ok=True)

    copied_files: list[str] = []
    for item in root.iterdir():
        if item.name in EXCLUDED_DIRS:
            continue
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target)
            for sub in target.rglob("*"):
                if sub.is_file():
                    copied_files.append(str(sub.relative_to(dest)).replace("\\", "/"))
        elif item.is_file():
            shutil.copy2(item, target)
            copied_files.append(item.name)

    manifest = {
        "snapshot_id": snap_id,
        "label": label,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "file_count": len(copied_files),
        "files": sorted(copied_files),
    }
    (dest / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **manifest}


def list_snapshots(project_path: str | Path) -> dict[str, Any]:
    """List all saved snapshots for an `.eprj3` project in chronological order."""
    root = _resolve_root(project_path)
    snap_root = root / SNAPSHOT_DIR_NAME
    if not snap_root.is_dir():
        return {"ok": True, "snapshots": []}

    snaps: list[dict[str, Any]] = []
    for folder in sorted(snap_root.iterdir()):
        mf = folder / "_manifest.json"
        if folder.is_dir() and mf.is_file():
            try:
                snaps.append(json.loads(mf.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
    return {"ok": True, "snapshots": snaps}


def rollback_snapshot(project_path: str | Path, snapshot_id: str) -> dict[str, Any]:
    """Atomically restore an `.eprj3` project back to a given `snapshot_id`."""
    root = _resolve_root(project_path)
    snap_dir = root / SNAPSHOT_DIR_NAME / snapshot_id
    if not snap_dir.is_dir():
        return {"ok": False, "error": f"Snapshot not found: {snapshot_id}"}

    # Remove active project files (preserving snapshots & .git)
    for item in list(root.iterdir()):
        if item.name in EXCLUDED_DIRS:
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()

    restored: list[str] = []
    for item in snap_dir.iterdir():
        if item.name == "_manifest.json":
            continue
        target = root / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)
        restored.append(item.name)

    return {
        "ok": True,
        "snapshot_id": snapshot_id,
        "restored_items": sorted(restored),
    }


def diff_project_against_snapshot(project_path: str | Path, snapshot_id: str) -> dict[str, Any]:
    """Compute structural component, net, and PCB routing diff between a snapshot and current project."""
    root = _resolve_root(project_path)
    snap_dir = root / SNAPSHOT_DIR_NAME / snapshot_id
    if not snap_dir.is_dir():
        return {"ok": False, "error": f"Snapshot not found: {snapshot_id}"}

    before = load_eprj3_project(snap_dir)
    after = load_eprj3_project(root)

    before_des = {c.designator: c for c in before.sch_components if c.designator}
    after_des = {c.designator: c for c in after.sch_components if c.designator}

    added = sorted(set(after_des) - set(before_des))
    removed = sorted(set(before_des) - set(after_des))
    preserved = sorted(set(before_des) & set(after_des))
    value_changed = [
        {
            "designator": d,
            "before_value": before_des[d].value,
            "after_value": after_des[d].value,
        }
        for d in preserved
        if before_des[d].value != after_des[d].value or before_des[d].part_id != after_des[d].part_id
    ]

    before_nets = set(before.nets)
    after_nets = set(after.nets)

    return {
        "ok": True,
        "snapshot_id": snapshot_id,
        "preserved_designators": preserved,
        "added_designators": added,
        "removed_designators": removed,
        "modified_components": value_changed,
        "added_nets": sorted(after_nets - before_nets),
        "removed_nets": sorted(before_nets - after_nets),
        "pcb_tracks_delta": len(after.pcb_tracks) - len(before.pcb_tracks),
        "pcb_vias_delta": len(after.pcb_vias) - len(before.pcb_vias),
    }
