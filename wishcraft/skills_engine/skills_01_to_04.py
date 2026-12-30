"""Skills 01 to 04: Wish Spec Planner, 3-Tier Chip Grounding, Guardrailed Netlist IR, and Schematic + ERC."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from wishcraft.agent.orchestrator import (
    LLM_SYSTEM_PROMPT,
    build_netlist_from_json_plan,
    compile_wish_deterministically,
)
from wishcraft.eda.eprj3_codec import write_eprj3_skeleton
from wishcraft.grounding.datasheet_retriever import load_and_reflect_datasheet_file
from wishcraft.grounding.design_guardrails import apply_electrical_guardrails
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import NetlistIR, WishSpec
from wishcraft.llm.providers import MultiVendorLlmClient, extract_json_object, parse_model_spec
from wishcraft.skills_engine.base import SkillBase, SkillResult, pipeline_dir, read_json_file, write_json_atomic
from wishcraft.synthesis.erc_healer import run_erc_check_and_heal
from wishcraft.synthesis.schematic_builder import render_schematic_svg


class Skill01WishSpecPlanner(SkillBase):
    skill_id = "01-wish-spec-planner"
    step = 1
    name = "一句话硬件需求拆解与约束规划"
    description = "将一句自然语言硬件构想拆解为供电树、功能模块列表、候选主芯片角色、板框尺寸与 BOM 成本约束 (01_wish_spec.json)。"
    mcp_tool_name = "skill_01_plan_wish_spec"
    default_params = {
        "wish": "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm",
        "project_name": "WishBoard",
        "model_spec": "rule_planner",
    }

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        wish_text = str(p["wish"]).strip()
        pname = str(p.get("project_name") or root.name or "WishBoard").strip()
        model_spec = str(p.get("model_spec") or "rule_planner")

        ref = PartReflector(cache_dir=root / ".part_cache")
        provider, model_name = parse_model_spec(model_spec)
        llm_plan: dict[str, Any] | None = None

        if provider != "rule_planner":
            client = MultiVendorLlmClient(provider=provider, model=model_name)
            resp = client.complete_json(
                LLM_SYSTEM_PROMPT,
                f"用户硬件许愿：{wish_text}\n工程名：{pname}\n请输出 JSON 网表与架构约束对象。",
            )
            if not resp.ok:
                return SkillResult(False, self.skill_id, self.step, self.name, "大模型调用失败", str(root).replace("\\", "/"), error=resp.error)
            llm_plan = extract_json_object(resp.content)
            llm_plan["project_name"] = pname
            nl = build_netlist_from_json_plan(llm_plan, wish_text, ref)
        else:
            nl = compile_wish_deterministically(wish_text, ref, project_name_override=pname)

        candidate_parts = sorted({c.part.mpn for c in nl.components.values()})
        payload = {
            "project_name": nl.project_name,
            "wish_spec": nl.spec.to_dict(),
            "candidate_parts": candidate_parts,
            "model_spec": model_spec,
            "llm_plan": llm_plan,
        }
        out_f = write_json_atomic(pipeline_dir(root) / "01_wish_spec.json", payload)
        return SkillResult(
            ok=True,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"已将需求拆解为 {len(nl.spec.power_rails)} 条供电轨、{len(nl.spec.blocks)} 个功能模块，"
                f"板框 {nl.spec.constraints.width_mm}x{nl.spec.constraints.height_mm}mm，预算上限 ¥{nl.spec.constraints.max_bom_cny}。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={"wish_spec_json": out_f},
            metrics={
                "power_rail_count": len(nl.spec.power_rails),
                "block_count": len(nl.spec.blocks),
                "candidate_part_count": len(candidate_parts),
                "board_mm": [nl.spec.constraints.width_mm, nl.spec.constraints.height_mm],
            },
        )


class Skill02ChipGroundingDatasheet(SkillBase):
    skill_id = "02-chip-grounding-datasheet"
    step = 2
    name = "开放式任意芯片三级真值反射与手册解析"
    description = "从立创真值库、本地 PDF/TXT Datasheet 或自定义引脚定义中提取精确 Symbol 引脚坐标与 IPC-7351 封装焊盘几何真值。"
    mcp_tool_name = "skill_02_ground_chips"
    default_params = {
        "part_queries": [],
        "datasheet_paths": [],
        "custom_chips": [],
    }

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        ref = PartReflector(cache_dir=root / ".part_cache")

        grounded: dict[str, dict[str, Any]] = {}
        sources_summary: list[str] = []

        # 1. Local datasheet files (.pdf / .txt / .md)
        for dsp in p.get("datasheet_paths") or []:
            vp = load_and_reflect_datasheet_file(dsp, ref)
            grounded[vp.mpn] = vp.to_dict()
            sources_summary.append(f"datasheet:{vp.mpn}({vp.package},{len(vp.pins)}p)")

        # 2. Custom unseen chips defined inline
        for chip in p.get("custom_chips") or []:
            vp = ref.reflect_arbitrary_chip(
                mpn=str(chip["mpn"]),
                package=str(chip.get("package") or "SOP-8"),
                pin_definitions=list(chip["pins"]),
                lcsc_code=str(chip.get("lcsc_code") or ""),
                unit_price_cny=float(chip.get("unit_price_cny") or 1.8),
            )
            grounded[vp.mpn] = vp.to_dict()
            sources_summary.append(f"custom:{vp.mpn}({vp.package},{len(vp.pins)}p)")

        # 3. Candidate parts from Step 01 or explicit `part_queries`
        queries = list(p.get("part_queries") or [])
        s01_file = pipeline_dir(root) / "01_wish_spec.json"
        if s01_file.is_file():
            s01 = read_json_file(s01_file)
            for q in s01.get("candidate_parts") or []:
                if q not in queries:
                    queries.append(q)

        missing: list[str] = []
        for q in queries:
            vp = ref.lookup(str(q))
            if vp is None:
                missing.append(str(q))
            else:
                grounded[vp.mpn] = vp.to_dict()

        if missing:
            return SkillResult(
                ok=False,
                skill_id=self.skill_id,
                step=self.step,
                name=self.name,
                summary=f"存在未找到真值定义的陌生器件: {missing}",
                project_dir=str(root).replace("\\", "/"),
                error=f"Unresolved parts: {missing}. Pass `datasheet_paths` or `custom_chips` to ground them.",
            )

        out_f = write_json_atomic(
            pipeline_dir(root) / "02_grounded_parts.json",
            {"grounded_count": len(grounded), "parts": grounded, "dynamic_sources": sources_summary},
        )
        return SkillResult(
            ok=True,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=f"已完成 {len(grounded)} 款器件的精确引脚与 IPC 封装焊盘几何真值反射。",
            project_dir=str(root).replace("\\", "/"),
            output_files={"grounded_parts_json": out_f},
            metrics={"grounded_part_count": len(grounded), "dynamic_reflections": sources_summary},
        )


class Skill03NetlistGuardrail(SkillBase):
    skill_id = "03-netlist-guardrail"
    step = 3
    name = "符号化网表合成与通用电气防呆自愈"
    description = "生成严格绑定真实引脚号的符号化网表 NetlistIR，自动执行 Type-C 5.1k 下拉、芯片 100nF 去耦、I2C 上拉补齐与短路/预算核查。"
    mcp_tool_name = "skill_03_build_guarded_netlist"
    default_params = {
        "auto_fix_guardrails": True,
        "netlist_plan": None,
    }

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        ref = PartReflector(cache_dir=root / ".part_cache")

        if p.get("netlist_plan"):
            plan = dict(p["netlist_plan"])
            nl = build_netlist_from_json_plan(plan, str(plan.get("title") or "CustomPlan"), ref)
        else:
            s01_file = pipeline_dir(root) / "01_wish_spec.json"
            if not s01_file.is_file():
                Skill01WishSpecPlanner().run(root, p)
            s01 = read_json_file(s01_file)
            if s01.get("llm_plan"):
                nl = build_netlist_from_json_plan(s01["llm_plan"], s01["wish_spec"]["raw_wish"], ref)
            else:
                spec = WishSpec.from_dict(s01["wish_spec"])
                nl = compile_wish_deterministically(spec.raw_wish, ref, project_name_override=s01["project_name"])
                nl.spec.constraints = spec.constraints

        guard = apply_electrical_guardrails(nl, ref, auto_fix=bool(p.get("auto_fix_guardrails", True)))
        nl_f = write_json_atomic(pipeline_dir(root) / "03_netlist_ir.json", nl.to_dict())
        gr_f = write_json_atomic(pipeline_dir(root) / "03_guardrail_report.json", guard.to_dict())

        return SkillResult(
            ok=guard.ok,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"已构建 {len(nl.components)} 器件 / {len(nl.nets)} 网络的符号化网表，"
                f"自动应用 {len(guard.auto_fixes_applied)} 项硬件防呆补齐，预估 BOM ¥{guard.estimated_bom_cny:.2f}。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={"netlist_ir_json": nl_f, "guardrail_report_json": gr_f},
            metrics={
                "component_count": len(nl.components),
                "net_count": len(nl.nets),
                "auto_fixes_count": len(guard.auto_fixes_applied),
                "estimated_bom_cny": guard.estimated_bom_cny,
            },
            error=None if guard.ok else "Electrical guardrail check detected hard errors.",
            diagnosis=None if guard.ok else guard.to_dict(),
        )


class Skill04SchematicErc(SkillBase):
    skill_id = "04-schematic-erc"
    step = 4
    name = "模块化正交原理图布图与 ERC 自愈闭环"
    description = "按功能模块分区自动排布原理图、绘制精确端点 Manhattan 正交连线与网络标签，运行 ERC 自愈循环并导出 .esch2 与 schematic.svg。"
    mcp_tool_name = "skill_04_build_schematic_erc"
    default_params = {"max_erc_rounds": 3}

    def run(self, project_dir: str | Path, params: dict[str, Any] | None = None) -> SkillResult:
        p = {**self.default_params, **(params or {})}
        root = Path(project_dir).resolve()
        nl_file = pipeline_dir(root) / "03_netlist_ir.json"
        if not nl_file.is_file():
            s03 = Skill03NetlistGuardrail().run(root, p)
            if not s03.ok:
                return s03

        nl = NetlistIR.from_dict(read_json_file(nl_file))
        erc = run_erc_check_and_heal(nl, max_rounds=int(p.get("max_erc_rounds", 3)))

        # Persist updated NetlistIR (Unique IDs gge1..N, schematic coordinates, NC pins)
        write_json_atomic(nl_file, nl.to_dict())
        eprj_info = write_eprj3_skeleton(root, nl.project_name, erc.compiled.esch_lines, [], board_title=nl.spec.title)

        prev_dir = root / "preview"
        prev_dir.mkdir(parents=True, exist_ok=True)
        svg_path = prev_dir / "schematic.svg"
        svg_path.write_text(render_schematic_svg(nl, erc.compiled), encoding="utf-8")
        erc_f = write_json_atomic(pipeline_dir(root) / "04_erc_report.json", erc.to_dict())

        return SkillResult(
            ok=erc.ok,
            skill_id=self.skill_id,
            step=self.step,
            name=self.name,
            summary=(
                f"已完成 {len(erc.compiled.block_frames)} 个功能分区正交原理图布图（{len(erc.compiled.wire_segments)} 段导线），"
                f"ERC 错误数={erc.to_dict()['error_count']}（自动自愈 {len(erc.healed_actions)} 项）。"
            ),
            project_dir=str(root).replace("\\", "/"),
            output_files={
                "schematic_esch2": eprj_info["schematic_file"],
                "schematic_svg": str(svg_path).replace("\\", "/"),
                "erc_report_json": erc_f,
            },
            metrics={
                "erc_errors": erc.to_dict()["error_count"],
                "erc_rounds": erc.rounds,
                "healed_count": len(erc.healed_actions),
                "wire_segments": len(erc.compiled.wire_segments),
            },
            error=None if erc.ok else "Schematic ERC failed with remaining errors.",
            diagnosis=None if erc.ok else erc.to_dict(),
        )
