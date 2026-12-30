"""Stage 7 tests: Individual step-by-step verification of all 8 Modular Skills & 45-deg Octilinear Autorouter quality."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wishcraft.mcp_server import WishCraftMcpDispatcher
from wishcraft.skills_engine.registry import ALL_SKILLS, list_all_skills, run_workflow_file


class TestStage7Modular8Skills(unittest.TestCase):
    def test_all_8_skill_markdown_files_exist_with_frontmatter(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        descriptors = list_all_skills()
        self.assertEqual(len(descriptors), 8)
        for desc in descriptors:
            md_path = repo_root / desc["skill_md_path"]
            self.assertTrue(md_path.is_file(), msg=f"Missing SKILL.md: {md_path}")
            txt = md_path.read_text(encoding="utf-8")
            self.assertTrue(txt.startswith("---\nname: " + desc["skill_id"]), msg=f"Bad frontmatter in {md_path}")

    def test_step_by_step_individual_execution_of_all_8_skills_via_mcp(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        ds_file = repo_root / "examples" / "datasheets" / "DRV8833_motor_driver.txt"

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "StepByStepPdBoard"
            disp = WishCraftMcpDispatcher(cache_dir=Path(tmp) / "cache")

            # Skill 01: Wish Spec Planner
            r01 = disp.call_tool(
                "skill_01_plan_wish_spec",
                {
                    "project_dir": str(pdir),
                    "wish": "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm",
                    "project_name": "Step555Board",
                },
            )
            self.assertTrue(r01["ok"], msg=str(r01))
            self.assertTrue(Path(r01["output_files"]["wish_spec_json"]).is_file())

            # Skill 02: Chip Grounding & Datasheet Reflection
            r02 = disp.call_tool(
                "skill_02_ground_chips",
                {"project_dir": str(pdir), "datasheet_paths": [str(ds_file)]},
            )
            self.assertTrue(r02["ok"], msg=str(r02))
            self.assertGreaterEqual(r02["metrics"]["grounded_part_count"], 10)

            # Skill 03: Netlist Synthesis & Electrical Guardrails
            r03 = disp.call_tool("skill_03_build_guarded_netlist", {"project_dir": str(pdir)})
            self.assertTrue(r03["ok"], msg=str(r03))
            self.assertGreaterEqual(r03["metrics"]["auto_fixes_count"], 3)

            # Skill 04: Modular Schematic & ERC Loop
            r04 = disp.call_tool("skill_04_build_schematic_erc", {"project_dir": str(pdir)})
            self.assertTrue(r04["ok"], msg=str(r04))
            self.assertEqual(r04["metrics"]["erc_errors"], 0)
            self.assertTrue(Path(r04["output_files"]["schematic_svg"]).is_file())

            # Skill 05: PCB Feasibility & Topology-Gravity Placement (+ test 10x10mm rejection first)
            r05_bad = disp.call_tool("skill_05_place_pcb", {"project_dir": str(pdir), "width_mm": 10.0, "height_mm": 10.0})
            self.assertFalse(r05_bad["ok"])
            self.assertIn("recommended_min_board_mm", r05_bad["diagnosis"])

            r05 = disp.call_tool("skill_05_place_pcb", {"project_dir": str(pdir)})
            self.assertTrue(r05["ok"], msg=str(r05))
            self.assertTrue(Path(r05["output_files"]["placement_ratsnest_svg"]).is_file())

            # Skill 06: Self-Developed 45-Deg Octilinear Autorouter
            r06 = disp.call_tool("skill_06_autoroute_pcb", {"project_dir": str(pdir)})
            self.assertTrue(r06["ok"], msg=str(r06))
            self.assertEqual(r06["metrics"]["unrouted_nets"], [])
            self.assertGreater(r06["metrics"]["diagonal_45deg_segments"], 5)
            self.assertTrue(Path(r06["output_files"]["pcb_layout_svg"]).is_file())

            # Skill 07: 8-Category Geometric DRC & Manufacturing Export
            r07 = disp.call_tool("skill_07_verify_drc_and_export", {"project_dir": str(pdir)})
            self.assertTrue(r07["ok"], msg=str(r07))
            self.assertEqual(r07["metrics"]["drc_errors"], 0)
            self.assertEqual(r07["metrics"]["checked_rules_count"], 8)
            self.assertGreater(Path(r07["output_files"]["state_file"]).stat().st_size, 1000)

            # Skill 08: True Incremental ECO (+ 10x10mm anomaly rollback)
            r08_ok = disp.call_tool(
                "skill_08_apply_incremental_eco",
                {
                    "project_dir": str(pdir),
                    "eco_wish": "保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁",
                },
            )
            self.assertTrue(r08_ok["ok"], msg=str(r08_ok))
            self.assertIn("U1", r08_ok["metrics"]["locked_designators"])
            self.assertTrue(Path(r08_ok["output_files"]["eco_report_md"]).is_file())

            r08_rb = disp.call_tool(
                "skill_08_apply_incremental_eco",
                {"project_dir": str(pdir), "eco_wish": "将整板尺寸强行缩小到 10x10mm"},
            )
            self.assertFalse(r08_rb["ok"])
            self.assertTrue(r08_rb["metrics"]["rolled_back"])

    def test_declarative_workflow_runner(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        wf_path = repo_root / "workflows" / "01_full_wish_to_gerber.json"
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "WfPdBoard"
            res = run_workflow_file(
                wf_path,
                pdir,
                overrides={
                    "wish": "做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗并留 I2C 接口读取 INA226 功率，成本 15 元内，尺寸 46x34mm",
                    "project_name": "WfPdBoard",
                },
            )
            self.assertTrue(res["ok"], msg=str(res))
            self.assertEqual(len(res["steps"]), 7)
            self.assertEqual(len(ALL_SKILLS), 8)


if __name__ == "__main__":
    unittest.main()
