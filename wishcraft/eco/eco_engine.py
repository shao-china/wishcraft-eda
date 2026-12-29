"""Closed-loop project builder & True Incremental ECO Engine (`ECO_Report.md` + Snapshot Auto-Rollback)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from wishcraft.eda.cli_driver import EasyEdaCliDriver
from wishcraft.eda.eprj3_codec import write_eprj3_skeleton
from wishcraft.eda.snapshot import create_snapshot, rollback_snapshot
from wishcraft.grounding.design_guardrails import apply_electrical_guardrails
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.drc_healer import compile_pcb_and_verify_drc
from wishcraft.synthesis.erc_healer import run_erc_check_and_heal
from wishcraft.synthesis.mfg_exporter import export_all_manufacturing_deliverables
from wishcraft.synthesis.pcb_autorouter import autoroute_pcb
from wishcraft.synthesis.pcb_placer import BoardAreaInfeasibleError, place_pcb_components


def build_full_project_from_netlist(
    project_dir: str | Path,
    netlist: NetlistIR,
    reflector: PartReflector | None = None,
    cli_driver: EasyEdaCliDriver | None = None,
    live_session_id: str = "",
) -> dict[str, Any]:
    """Run full closed-loop synthesis: Guardrails -> ERC -> Place -> A* Autoroute -> DRC -> .eprj3 -> Mfg."""
    t0 = time.perf_counter()
    ref = reflector or PartReflector()
    root = Path(project_dir).resolve()

    guard = apply_electrical_guardrails(netlist, ref, auto_fix=True)
    if not guard.ok:
        return {"ok": False, "stage": "electrical_guardrails", "guardrails": guard.to_dict()}

    erc = run_erc_check_and_heal(netlist, cli_driver=cli_driver, live_session_id=live_session_id)
    if not erc.ok:
        return {"ok": False, "stage": "schematic_erc", "erc": erc.to_dict()}

    try:
        place_info = place_pcb_components(netlist)
    except BoardAreaInfeasibleError as exc:
        return {"ok": False, "stage": "pcb_feasibility", "error": exc.to_dict()}

    route_res = autoroute_pcb(netlist)
    if not route_res.ok:
        return {"ok": False, "stage": "pcb_autoroute", "autoroute": route_res.to_dict()}

    drc = compile_pcb_and_verify_drc(
        netlist,
        route_res,
        cli_driver=cli_driver,
        live_session_id=live_session_id,
    )
    if not drc.ok:
        return {"ok": False, "stage": "pcb_drc", "drc": drc.to_dict()}

    eprj3_files = write_eprj3_skeleton(
        project_dir=root,
        project_name=netlist.project_name,
        sch_lines=erc.compiled.esch_lines,
        pcb_lines=drc.epcb_lines,
        board_title=netlist.spec.title,
    )
    mfg_files = export_all_manufacturing_deliverables(root, netlist, erc, route_res, drc)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    return {
        "ok": True,
        "project_name": netlist.project_name,
        "elapsed_ms": elapsed_ms,
        "component_count": len(netlist.components),
        "net_count": len(netlist.nets),
        "guardrails": guard.to_dict(),
        "erc": erc.to_dict(),
        "placement": place_info,
        "autoroute": route_res.to_dict(),
        "drc": drc.to_dict(),
        "eprj3": eprj3_files,
        "deliverables": mfg_files,
    }


def load_saved_netlist(project_dir: str | Path) -> NetlistIR:
    state_path = Path(project_dir).resolve() / "wish_state.json"
    if not state_path.is_file():
        raise FileNotFoundError(f"wish_state.json not found in {project_dir}")
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    return NetlistIR.from_dict(payload["netlist"])


def apply_incremental_eco(
    project_dir: str | Path,
    eco_wish: str,
    mutator_fn: Callable[[NetlistIR, PartReflector], NetlistIR],
    reflector: PartReflector | None = None,
) -> dict[str, Any]:
    """Execute True Incremental ECO with snapshot guard, designator/position locking, and auto-rollback on error."""
    root = Path(project_dir).resolve()
    ref = reflector or PartReflector()
    old_nl = load_saved_netlist(root)
    old_bom_cny = old_nl.estimate_bom_cost_cny()

    snap = create_snapshot(root, label="before_eco")
    if not snap.get("ok"):
        return {"ok": False, "error": "Failed to create safety snapshot before ECO", "snapshot": snap}
    snap_id = snap["snapshot_id"]

    # Clone old netlist as mutable candidate and lock all pre-existing components by default
    candidate_nl = NetlistIR.from_dict(old_nl.to_dict())
    for comp in candidate_nl.components.values():
        comp.locked_in_eco = True

    try:
        updated_nl = mutator_fn(candidate_nl, ref)
    except Exception as exc:
        rb = rollback_snapshot(root, snap_id)
        return {
            "ok": False,
            "rolled_back": True,
            "snapshot_id": snap_id,
            "rollback_result": rb,
            "stage": "eco_mutation",
            "error": str(exc),
        }

    # Re-lock unchanged components (matching designator + LCSC code) to preserve Unique ID & coordinates!
    locked_designators: list[str] = []
    added_designators: list[str] = []
    modified_designators: list[str] = []
    removed_designators = sorted(set(old_nl.components) - set(updated_nl.components))

    for des, new_comp in updated_nl.components.items():
        old_comp = old_nl.components.get(des)
        if old_comp and old_comp.part.lcsc_code == new_comp.part.lcsc_code:
            new_comp.unique_id = old_comp.unique_id
            new_comp.sch_x = old_comp.sch_x
            new_comp.sch_y = old_comp.sch_y
            new_comp.pcb_x_mil = old_comp.pcb_x_mil
            new_comp.pcb_y_mil = old_comp.pcb_y_mil
            new_comp.pcb_angle = old_comp.pcb_angle
            new_comp.locked_in_eco = True
            locked_designators.append(des)
        elif old_comp:
            new_comp.unique_id = old_comp.unique_id
            new_comp.locked_in_eco = False
            modified_designators.append(des)
        else:
            new_comp.locked_in_eco = False
            added_designators.append(des)

    build_res = build_full_project_from_netlist(root, updated_nl, reflector=ref)
    if not build_res.get("ok"):
        rb = rollback_snapshot(root, snap_id)
        return {
            "ok": False,
            "rolled_back": True,
            "snapshot_id": snap_id,
            "rollback_result": rb,
            "eco_wish": eco_wish,
            "failed_stage": build_res.get("stage"),
            "diagnosis": build_res.get("error") or build_res.get("erc") or build_res.get("drc") or build_res,
        }

    new_bom_cny = updated_nl.estimate_bom_cost_cny()
    added_nets = sorted(set(updated_nl.nets) - set(old_nl.nets))
    removed_nets = sorted(set(old_nl.nets) - set(updated_nl.nets))

    eco_md = [
        f"# 工程变更通知单 (ECO Report) — `{updated_nl.project_name}`",
        "",
        f"- **变更需求 (ECO Wish)**：{eco_wish}",
        f"- **变更前安全快照 ID**：`{snap_id}`（支持随时一键无损回滚）",
        f"- **生成时间**：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 1. 位号锁定与器件变更统计",
        "",
        f"- **锁定保留器件 ({len(locked_designators)} 个，位号与局部布局不变)**：`{', '.join(sorted(locked_designators)) or '无'}`",
        f"- **增量新增器件 ({len(added_designators)} 个)**：`{', '.join(sorted(added_designators)) or '无'}`",
        f"- **替换修改器件 ({len(modified_designators)} 个)**：`{', '.join(sorted(modified_designators)) or '无'}`",
        f"- **移除器件 ({len(removed_designators)} 个)**：`{', '.join(removed_designators) or '无'}`",
        "",
        "## 2. 网络拓扑与 BOM 成本对比",
        "",
        f"- **新增网络**：`{', '.join(added_nets) or '无'}`",
        f"- **移除网络**：`{', '.join(removed_nets) or '无'}`",
        f"- **改版前 BOM 预估成本**：¥{old_bom_cny:.2f}",
        f"- **改版后 BOM 预估成本**：¥{new_bom_cny:.2f}（差额 `{new_bom_cny - old_bom_cny:+.2f}` 元）",
        "",
        "## 3. 闭环 ERC / DRC 复验结果",
        "",
        f"- **原理图 ERC 错误数**：`{build_res['erc']['error_count']}`",
        f"- **PCB 布通率**：`100%`（未布通飞线 `{len(build_res['autoroute']['unrouted_nets'])}` 条）",
        f"- **PCB DRC 违例数**：`{build_res['drc']['error_count']}`",
        "",
    ]
    eco_report_path = root / "ECO_Report.md"
    eco_report_path.write_text("\n".join(eco_md), encoding="utf-8")

    return {
        "ok": True,
        "rolled_back": False,
        "snapshot_id": snap_id,
        "eco_wish": eco_wish,
        "eco_report": str(eco_report_path).replace("\\", "/"),
        "diff": {
            "locked_designators": sorted(locked_designators),
            "added_designators": sorted(added_designators),
            "modified_designators": sorted(modified_designators),
            "removed_designators": removed_designators,
            "added_nets": added_nets,
            "removed_nets": removed_nets,
            "bom_before_cny": old_bom_cny,
            "bom_after_cny": new_bom_cny,
        },
        "build": build_res,
    }
