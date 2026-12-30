"""Skills 05 to 08: PCB Placement, Self-Developed 45-Deg Octilinear Autorouter, 8-Rule DRC + Mfg Export, and ECO."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from wishcraft.agent.orchestrator import WishOrchestrator
from wishcraft.eda.eprj3_codec import write_eprj3_skeleton
from wishcraft.ir.schema import NetlistIR
from wishcraft.skills_engine.base import SkillBase, SkillResult, pipeline_dir, read_json_file, write_json_atomic
from wishcraft.skills_engine.skills_01_to_04 import Skill04SchematicErc
from wishcraft.synthesis.drc_healer import compile_pcb_and_verify_drc, render_pcb_svg
from wishcraft.synthesis.erc_healer import run_erc_check_and_heal
from wishcraft.synthesis.mfg_exporter import export_all_manufacturing_deliverables
from wishcraft.synthesis.pcb_autorouter import AutorouteResult, RoutedSegment, RoutedVia, autoroute_pcb
from wishcraft.synthesis.pcb_placer import BoardAreaInfeasibleError, place_pcb_components


def _serialize_autoroute(res: AutorouteResult) -> dict[str, Any]:
    return {
        "summary": res.to_dict(),
        "routed_nets": res.routed_nets,
        "unrouted_nets": res.unrouted_nets,
        "gnd_pour_layers": res.gnd_pour_layers,
        "iterations_used": res.iterations_used,
        "total_length_mil": res.total_length_mil,
        "diagonal_segment_count": res.diagonal_segment_count,
        "segments": [asdict(s) for s in res.segments],
        "vias": [asdict(v) for v in res.vias],
    }


def _deserialize_autoroute(data: dict[str, Any]) -> AutorouteResult:
    segs = [RoutedSegment(**s) for s in data.get("segments", [])]
    vias = [RoutedVia(**v) for v in data.get("vias", [])]
    unrouted = list(data.get("unrouted_nets", []))
    return AutorouteResult(
        ok=len(unrouted) == 0,
        routed_nets=list(data.get("routed_nets", [])),
        unrouted_nets=unrouted,
        segments=segs,
        vias=vias,
        gnd_pour_layers=list(data.get("gnd_pour_layers", [1, 2])),
        iterations_used=int(data.get("iterations_used", 1)),
        total_length_mil=float(data.get("total_length_mil", sum(s.length_mil() for s in segs))),
        diagonal_segment_count=int(data.get("diagonal_segment_count", sum(1 for s in segs if s.is_diagonal_45()))),
    )


class Skill05PcbPlacement(SkillBase):
    skill_id = "05-pcb-placement"
    step = 5
    name = "PCB 物理面积预检与拓扑引力无重叠自动摆件"
    description = "核验板框物理面积可行性（超限抛结构化最小尺寸建议），执行板边连接器贴边、主芯片与去耦电容拓扑引力无重叠摆件，输出飞线预览图。"
    mcp_tool_name = "skill_05_place_pcb"
    default_params = {"width_mm": None, "height_mm": None}

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        nl_file = pipeline_dir(root) / "03_netlist_ir.json"
        if not nl_file.is_file():
            s04 = Skill04SchematicErc().run(root, p)
            if not s04.ok:
                return s04

        nl = NetlistIR.from_dict(read_json_file(nl_file))
        if p.get("width_mm") is not None:
            nl.spec.constraints.width_mm = float(p["width_mm"])
        if p.get("height_mm") is not None:
            nl.spec.constraints.height_mm = float(p["height_mm"])

        try:
            place_info = place_pcb_components(nl)
        except BoardAreaInfeasibleError as exc:
            return SkillResult(
                ok=False,
                skill_id=self.skill_id,
                step=self.step,
                name=self.name,
                summary=str(exc),
                project_dir=str(root).replace("\\", "/"),
                error=str(exc),
                diagnosis=exc.to_dict(),
            )

        placed_f = write_json_atomic(pipeline_dir(root) / "05_placed_netlist.json", nl.to_dict())
        rep_f = write_json_atomic(pipeline_dir(root) / "05_placement_report.json", place_info)
        prev_dir = root / "preview"
        prev_dir.mkdir(parents=True, exist_ok=True)
        rats_svg = prev_dir / "pcb_placement_ratsnest.svg"
        rats_svg.write_text(render_pcb_svg(nl, route_res=None, show_ratsnest=True), encoding="utf-8")

        return SkillResult(
            ok=True,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"已完成 {place_info['placed_count']} 个封装零重叠自动摆件 "
                f"(面积利用率 {place_info['utilization_ratio'] * 100:.1f}%)，并生成飞线预布局 SVG。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={
                "placed_netlist_json": placed_f,
                "placement_report_json": rep_f,
                "placement_ratsnest_svg": str(rats_svg).replace("\\", "/"),
            },
            metrics=place_info,
        )


class Skill06PcbAutoroute(SkillBase):
    skill_id = "06-pcb-autoroute"
    step = 6
    name = "自研双层 45° Octilinear 协商拥塞 A* 自动布线"
    description = "零官方布线器依赖：执行 8 方向 45° Octilinear A* + 拐弯惩罚 + 连续空间碰撞检测 + 视线拉直平滑 + PathFinder 拆线重布 + 双面 GND 铺铜缝合。"
    mcp_tool_name = "skill_06_autoroute_pcb"
    default_params = {"grid_step_mil": 10.0, "max_ripup_rounds": 10}

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        placed_file = pipeline_dir(root) / "05_placed_netlist.json"
        if not placed_file.is_file():
            s05 = Skill05PcbPlacement().run(root, p)
            if not s05.ok:
                return s05

        nl = NetlistIR.from_dict(read_json_file(placed_file))
        route_res = autoroute_pcb(
            nl,
            grid_step_mil=float(p.get("grid_step_mil", 10.0)),
            max_ripup_rounds=int(p.get("max_ripup_rounds", 10)),
        )

        ar_f = write_json_atomic(pipeline_dir(root) / "06_autoroute_result.json", _serialize_autoroute(route_res))
        prev_dir = root / "preview"
        prev_dir.mkdir(parents=True, exist_ok=True)
        pcb_svg = prev_dir / "pcb_layout.svg"
        pcb_svg.write_text(render_pcb_svg(nl, route_res), encoding="utf-8")
        metrics = route_res.to_dict()

        return SkillResult(
            ok=route_res.ok,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"自研 45° Octilinear 布线完成：布通 {len(route_res.routed_nets)} 条网络（未布通 {len(route_res.unrouted_nets)}），"
                f"共 {len(route_res.segments)} 段走线（含 {route_res.diagonal_segment_count} 段 45° 斜线）、{len(route_res.vias)} 个过孔。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={
                "autoroute_result_json": ar_f,
                "pcb_layout_svg": str(pcb_svg).replace("\\", "/"),
            },
            metrics=metrics,
            error=None if route_res.ok else f"Unrouted nets: {route_res.unrouted_nets}",
        )


class Skill07PcbDrcMfgExport(SkillBase):
    skill_id = "07-pcb-drc-mfg-export"
    step = 7
    name = "8 类全项几何 DRC 核验与全套制造文件导出"
    description = "执行独立连通图证明与 8 类连续几何间距 DRC 核验，封装完整 .eprj3 工程并导出 RS-274X Gerber、立创 BOM、贴片 CPL 与 board_pins.h。"
    mcp_tool_name = "skill_07_verify_drc_and_export"
    default_params = {"min_clearance_mil": 5.5, "min_track_width_mil": 6.0}

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        placed_file = pipeline_dir(root) / "05_placed_netlist.json"
        ar_file = pipeline_dir(root) / "06_autoroute_result.json"
        if not (placed_file.is_file() and ar_file.is_file()):
            s06 = Skill06PcbAutoroute().run(root, p)
            if not s06.ok:
                return s06

        nl = NetlistIR.from_dict(read_json_file(placed_file))
        route_res = _deserialize_autoroute(read_json_file(ar_file))
        erc = run_erc_check_and_heal(nl)
        drc = compile_pcb_and_verify_drc(
            nl,
            route_res,
            min_clearance_mil=float(p.get("min_clearance_mil", 5.5)),
            min_track_width_mil=float(p.get("min_track_width_mil", 6.0)),
        )
        drc_f = write_json_atomic(pipeline_dir(root) / "07_drc_report.json", drc.to_dict())
        if not drc.ok:
            return SkillResult(
                ok=False,
                skill_id=self.skill_id,
                step=self.step,
                name=self.name,
                summary=f"PCB 几何 DRC 检出 {drc.to_dict()['error_count']} 项违例，已阻止导出打样文件。",
                project_dir=str(root).replace("\\", "/"),
                output_files={"drc_report_json": drc_f},
                metrics=drc.to_dict(),
                error="PCB DRC failed",
                diagnosis=drc.to_dict(),
            )

        eprj3_files = write_eprj3_skeleton(root, nl.project_name, erc.compiled.esch_lines, drc.epcb_lines, board_title=nl.spec.title)
        mfg_files = export_all_manufacturing_deliverables(root, nl, erc, route_res, drc)

        return SkillResult(
            ok=True,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"8 类全项几何 DRC 核验 0 违例通过！已导出 .eprj3 工程、RS-274X Gerber 包、立创 BOM (¥{mfg_files['estimated_bom_cny']}) 与贴片 CPL。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={**eprj3_files, **{k: str(v) for k, v in mfg_files.items() if v}, "drc_report_json": drc_f},
            metrics={
                "drc_errors": 0,
                "checked_rules_count": len(drc.checked_rules),
                "estimated_bom_cny": mfg_files["estimated_bom_cny"],
            },
        )


class Skill08IncrementalEco(SkillBase):
    skill_id = "08-incremental-eco"
    step = 8
    name = "位号锁定真增量 ECO 改版与异常超界无损回滚"
    description = "在已有工程上创建安全快照、锁定未变更元件位号与 PCB 布局、执行增量重布并生成 ECO_Report.md；若遇不可行物理约束自动原子回滚。"
    mcp_tool_name = "skill_08_apply_incremental_eco"
    default_params = {
        "eco_wish": "保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁",
    }

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        eco_wish = str(p["eco_wish"]).strip()

        orch = WishOrchestrator(cache_dir=root / ".part_cache")
        res = orch.run_natural_language_eco(root, eco_wish)
        eco_json = write_json_atomic(pipeline_dir(root) / "08_eco_result.json", res)

        if not res.get("ok"):
            return SkillResult(
                ok=False,
                skill_id=self.skill_id,
                step=self.step,
                name=self.name,
                summary=f"增量变更在阶段 '{res.get('failed_stage')}' 被安全护栏拦截，已自动无损回滚至快照 {res.get('snapshot_id')}。",
                project_dir=str(root).replace("\\", "/"),
                output_files={"eco_result_json": eco_json},
                metrics={"rolled_back": bool(res.get("rolled_back")), "snapshot_id": res.get("snapshot_id")},
                error=f"Intercepted at {res.get('failed_stage')} and rolled back cleanly.",
                diagnosis=res.get("diagnosis"),
            )

        diff = res["diff"]
        return SkillResult(
            ok=True,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"真增量 ECO 完成：锁定保留 {len(diff['locked_designators'])} 个原位号，"
                f"新增 {diff['added_designators']}，ERC=0, DRC=0，BOM ¥{diff['bom_before_cny']} -> ¥{diff['bom_after_cny']}。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={
                "eco_report_md": res["eco_report"],
                "eco_result_json": eco_json,
                "pcb_layout_svg": res["build"]["deliverables"]["pcb_svg"],
            },
            metrics=diff,
        )
