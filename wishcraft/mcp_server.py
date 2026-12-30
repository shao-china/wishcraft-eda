"""Zero-Dependency JSON-RPC 2.0 stdio MCP Server for WishCraft-EDA.

Exposes:
- All 8 modular step-by-step hardware Skills (`skill_01_*` .. `skill_08_*`) for individual verification & AI orchestration;
- `list_modular_skills` and `run_skill_workflow`;
- Convenience high-level & utility tools (`check_eda_env`, `list_verified_parts`, `reflect_custom_chip`,
  `parse_local_datasheet`, `synthesize_wish_board`, `synthesize_from_netlist_json`, `apply_wish_eco`,
  `inspect_eprj3_project`, `list_project_snapshots`, `rollback_project_snapshot`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from wishcraft import __version__
from wishcraft.agent.orchestrator import WishOrchestrator, build_netlist_from_json_plan
from wishcraft.eco.eco_engine import build_full_project_from_netlist
from wishcraft.eda.cli_driver import EasyEdaCliDriver
from wishcraft.eda.eprj3_codec import load_eprj3_project
from wishcraft.eda.snapshot import list_snapshots, rollback_snapshot
from wishcraft.grounding.datasheet_retriever import load_and_reflect_datasheet_file
from wishcraft.skills_engine.registry import ALL_SKILLS, get_skill, list_all_skills, run_workflow_file

MODULAR_SKILL_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_modular_skills",
        "description": "列出全部 8 个独立可验证的硬件开发模块化 Skill (01-wish-spec-planner ～ 08-incremental-eco) 及其默认参数与对应 SKILL.md 路径。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "skill_01_plan_wish_spec",
        "description": "[Skill 01: 01-wish-spec-planner] 将一句自然语言硬件构想拆解为供电树、功能模块、候选芯片、板框尺寸与 BOM 预算约束，输出 pipeline/01_wish_spec.json。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "wish": {"type": "string", "description": "一句话硬件需求描述"},
                "project_name": {"type": "string", "description": "英文工程名（可选）"},
                "model_spec": {"type": "string", "description": "可选模型标识，如 rule_planner / anthropic / openai / deepseek"},
            },
            "required": ["project_dir", "wish"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_02_ground_chips",
        "description": "[Skill 02: 02-chip-grounding-datasheet] 开放式任意芯片三级真值反射：从立创真值库、本地 PDF/TXT 手册或自定义引脚表提取精确引脚与 IPC 封装焊盘真值，输出 pipeline/02_grounded_parts.json。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "part_queries": {"type": "array", "items": {"type": "string"}, "description": "待查询器件型号或 C 编号列表"},
                "datasheet_paths": {"type": "array", "items": {"type": "string"}, "description": "本地芯片手册文件 (.pdf/.txt/.md) 路径列表"},
                "custom_chips": {"type": "array", "items": {"type": "object"}, "description": "自定义陌生芯片定义数组"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_03_build_guarded_netlist",
        "description": "[Skill 03: 03-netlist-guardrail] 构建符号化网表 NetlistIR 并执行通用电气防呆自愈（Type-C 5.1k 下拉、100nF 去耦、I2C 4.7k 上拉、短路与预算审计），输出 pipeline/03_netlist_ir.json。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "auto_fix_guardrails": {"type": "boolean", "description": "是否自动补齐缺失阻容（默认 true）"},
                "netlist_plan": {"type": "object", "description": "可选：外部大模型直接提交的 JSON 网表计划"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_04_build_schematic_erc",
        "description": "[Skill 04: 04-schematic-erc] 按功能分区排布正交原理图、生成精确引脚端点连线与网络标签，执行 ERC 自愈闭环并输出 .esch2 与 preview/schematic.svg。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "max_erc_rounds": {"type": "integer", "description": "最大 ERC 自愈迭代轮次（默认 3）"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_05_place_pcb",
        "description": "[Skill 05: 05-pcb-placement] 执行板框物理面积可行性预检（超限返回最小可行尺寸建议）与板边约束+拓扑引力零重叠自动摆件，输出飞线预布局 preview/pcb_placement_ratsnest.svg。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "width_mm": {"type": "number", "description": "可选覆盖板宽 (mm)"},
                "height_mm": {"type": "number", "description": "可选覆盖板高 (mm)"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_06_autoroute_pcb",
        "description": "[Skill 06: 06-pcb-autoroute] 自研双层 45° Octilinear 协商拥塞 A* 自动布线引擎（零官方布线依赖，含拐弯惩罚、连续碰撞检测、视线拉直倒角平滑、PathFinder 拆线重布与双面 GND 铺铜缝合），输出 preview/pcb_layout.svg。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "grid_step_mil": {"type": "number", "description": "布线网格步长 mil（默认 10.0）"},
                "max_ripup_rounds": {"type": "integer", "description": "最大拆线重布轮次（默认 10）"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_07_verify_drc_and_export",
        "description": "[Skill 07: 07-pcb-drc-mfg-export] 运行独立连通图证明与 8 类全项连续几何 DRC 核验，零违例后生成完整 .eprj3 工程及 RS-274X Gerber、立创 BOM、贴片 CPL、board_pins.h。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "工程工作目录路径"},
                "min_clearance_mil": {"type": "number", "description": "最小安全间距 mil（默认 5.5）"},
                "min_track_width_mil": {"type": "number", "description": "最小线宽 mil（默认 6.0）"},
            },
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skill_08_apply_incremental_eco",
        "description": "[Skill 08: 08-incremental-eco] 对已有工程执行位号与局部布局锁定的真增量 ECO 改版，生成 ECO_Report.md；若遇不可行物理极限则自动原子回滚至安全快照。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "目标 .eprj3 工程目录路径"},
                "eco_wish": {"type": "string", "description": "追加或修改需求描述"},
            },
            "required": ["project_dir", "eco_wish"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_skill_workflow",
        "description": "按预设或自定义 Workflow JSON 顺序编排运行多个模块化 Skill。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow_path": {"type": "string", "description": "Workflow JSON 配置文件路径"},
                "project_dir": {"type": "string", "description": "目标工程目录"},
                "params": {"type": "object", "description": "全局覆盖参数（可选）"},
            },
            "required": ["workflow_path", "project_dir"],
            "additionalProperties": False,
        },
    },
]

UTILITY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_eda_env",
        "description": "检测 Python 运行时、本机嘉立创EDA专业版 (lceda-pro / easyeda-pro) 安装路径、版本号及桥接连通状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "probe_bridge": {"type": "boolean", "description": "是否联机探测活跃会话列表（默认 false）"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_verified_parts",
        "description": "列出当前已反射缓存的真实立创商城器件清单（含 LCSC C编号、型号、封装、引脚数与参考单价）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "reflect_custom_chip",
        "description": "为任意陌生芯片动态注册引脚表与 IPC 标准封装焊盘几何真值，消除连线与布板幻觉。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mpn": {"type": "string"},
                "package": {"type": "string"},
                "lcsc_code": {"type": "string"},
                "unit_price_cny": {"type": "number"},
                "pins": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "number": {"type": "string"},
                            "name": {"type": "string"},
                            "elec_type": {"type": "string"},
                        },
                        "required": ["number", "name"],
                    },
                },
            },
            "required": ["mpn", "package", "pins"],
            "additionalProperties": False,
        },
    },
    {
        "name": "parse_local_datasheet",
        "description": "解析本地芯片手册（.pdf / .md / .txt），自动抽取引脚功能表与封装并注册为已验证真值器件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "mpn_override": {"type": "string"},
                "lcsc_code": {"type": "string"},
            },
            "required": ["file_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "synthesize_wish_board",
        "description": "一键端到端许愿建板快捷入口（串联 Skill 01～07 全流程）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "wish": {"type": "string"},
                "output_dir": {"type": "string"},
                "project_name": {"type": "string"},
                "model_spec": {"type": "string"},
            },
            "required": ["wish", "output_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "synthesize_from_netlist_json",
        "description": "供宿主大模型提交任意开放式芯片的符号化 JSON 网表，一键编译出 0-ERC / 0-DRC 的 .eprj3 与 Gerber/BOM/CPL。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_dir": {"type": "string"},
                "raw_wish": {"type": "string"},
                "netlist_plan": {"type": "object"},
            },
            "required": ["output_dir", "netlist_plan"],
            "additionalProperties": False,
        },
    },
    {
        "name": "apply_wish_eco",
        "description": "对已生成的 .eprj3 工程执行真增量 ECO 改版（同 skill_08_apply_incremental_eco）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "eco_wish": {"type": "string"},
            },
            "required": ["project_dir", "eco_wish"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_eprj3_project",
        "description": "深度解析任意嘉立创EDA专业版 .eprj3 工程目录，返回器件、符号、封装、双层走线、过孔、铺铜与网络摘要。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_path": {"type": "string"}},
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_project_snapshots",
        "description": "列出指定 .eprj3 工程下的所有安全快照记录。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_dir": {"type": "string"}},
            "required": ["project_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "rollback_project_snapshot",
        "description": "将 .eprj3 工程原子回滚到指定的历史 snapshot_id。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "snapshot_id": {"type": "string"},
            },
            "required": ["project_dir", "snapshot_id"],
            "additionalProperties": False,
        },
    },
]

MCP_TOOLS: list[dict[str, Any]] = [*MODULAR_SKILL_TOOLS, *UTILITY_TOOLS]
_SKILL_TOOL_NAMES = {sk.mcp_tool_name for sk in ALL_SKILLS}


class WishCraftMcpDispatcher:
    """Stateful MCP request dispatcher supporting all 8 modular Skills & high-level utilities."""

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.orchestrator = WishOrchestrator(cache_dir=cache_dir)
        self.cli_driver = EasyEdaCliDriver()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "list_modular_skills":
            return {"ok": True, "count": len(ALL_SKILLS), "skills": list_all_skills()}

        if name in _SKILL_TOOL_NAMES:
            sk = get_skill(name)
            assert sk is not None
            pdir = str(arguments["project_dir"])
            params = {k: v for k, v in arguments.items() if k != "project_dir"}
            return sk.run(pdir, params).to_dict()

        if name == "run_skill_workflow":
            return run_workflow_file(
                workflow_path=str(arguments["workflow_path"]),
                project_dir=str(arguments["project_dir"]),
                overrides=dict(arguments.get("params") or {}),
            )

        if name == "check_eda_env":
            caps = self.cli_driver.discover_capabilities(probe_bridge=bool(arguments.get("probe_bridge", False)))
            return {"ok": True, **caps.to_dict()}

        if name == "list_verified_parts":
            parts = self.orchestrator.reflector.list_available_parts()
            return {"ok": True, "count": len(parts), "parts": parts}

        if name == "reflect_custom_chip":
            vp = self.orchestrator.reflector.reflect_arbitrary_chip(
                mpn=str(arguments["mpn"]),
                package=str(arguments["package"]),
                pin_definitions=list(arguments["pins"]),
                lcsc_code=str(arguments.get("lcsc_code") or ""),
                unit_price_cny=float(arguments.get("unit_price_cny") or 1.8),
            )
            return {"ok": True, "part": vp.to_dict()}

        if name == "parse_local_datasheet":
            vp = load_and_reflect_datasheet_file(
                file_path=str(arguments["file_path"]),
                reflector=self.orchestrator.reflector,
                mpn_override=str(arguments.get("mpn_override") or ""),
                lcsc_code=str(arguments.get("lcsc_code") or ""),
            )
            return {"ok": True, "part": vp.to_dict()}

        if name == "synthesize_wish_board":
            return self.orchestrator.synthesize_wish(
                wish_text=str(arguments["wish"]),
                output_dir=str(arguments["output_dir"]),
                model_spec=str(arguments.get("model_spec") or "rule_planner"),
                project_name=str(arguments.get("project_name") or ""),
            )

        if name == "synthesize_from_netlist_json":
            plan = dict(arguments["netlist_plan"])
            raw_wish = str(arguments.get("raw_wish") or plan.get("title") or "Custom Open-Chip Wish")
            nl = build_netlist_from_json_plan(plan, raw_wish, self.orchestrator.reflector)
            return build_full_project_from_netlist(
                project_dir=str(arguments["output_dir"]),
                netlist=nl,
                reflector=self.orchestrator.reflector,
            )

        if name == "apply_wish_eco":
            return self.orchestrator.run_natural_language_eco(
                project_dir=str(arguments["project_dir"]),
                eco_wish=str(arguments["eco_wish"]),
            )

        if name == "inspect_eprj3_project":
            model = load_eprj3_project(str(arguments["project_path"]))
            return {"ok": len(model.errors) == 0, **model.to_summary_dict()}

        if name == "list_project_snapshots":
            return list_snapshots(str(arguments["project_dir"]))

        if name == "rollback_project_snapshot":
            return rollback_snapshot(str(arguments["project_dir"]), str(arguments["snapshot_id"]))

        raise ValueError(f"Unknown MCP tool: {name}")

    def handle_rpc(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method", "")
        req_id = msg.get("id")

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "wishcraft-eda", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

        if method == "tools/call":
            params = msg.get("params") or {}
            tname = str(params.get("name") or "")
            targs = dict(params.get("arguments") or {})
            try:
                res = self.call_tool(tname, targs)
                is_err = not bool(res.get("ok", True))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": is_err,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }

        if req_id is not None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return None


def main() -> int:
    dispatcher = WishCraftMcpDispatcher()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = dispatcher.handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
