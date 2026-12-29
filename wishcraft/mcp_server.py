"""Zero-Dependency JSON-RPC 2.0 stdio MCP Server for WishCraft-EDA.

Compatible out-of-the-box with:
- Google Antigravity
- Claude Code
- DeepSeek Harness (DSH)
- Cursor / Trae / Codex
- EasyEDA Dedicated Agent (嘉立创专用 Agent)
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

MCP_TOOLS: list[dict[str, Any]] = [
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
                "mpn": {"type": "string", "description": "芯片完整型号，如 MAX98357AETE 或 DRV8833"},
                "package": {"type": "string", "description": "封装名称，如 SOP-8、ESSOP-10、VSSOP-10、TSSOP-16、QFN-16、SOT-23-5"},
                "lcsc_code": {"type": "string", "description": "立创商城 C 编号（可选）"},
                "unit_price_cny": {"type": "number", "description": "参考单价（人民币元）"},
                "pins": {
                    "type": "array",
                    "description": "引脚定义数组 [{number, name, elec_type}]",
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
                "file_path": {"type": "string", "description": "本地手册文件绝对路径"},
                "mpn_override": {"type": "string", "description": "可选覆盖芯片型号"},
                "lcsc_code": {"type": "string", "description": "可选关联立创 C 编号"},
            },
            "required": ["file_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "synthesize_wish_board",
        "description": "从一句自然语言硬件愿望出发，端到端完成器件选型、电气防呆、正交原理图、ERC、双层 A* 自动布线、0 DRC 校验与 Gerber/BOM/CPL 导出。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "wish": {"type": "string", "description": "一句话硬件产品愿望"},
                "output_dir": {"type": "string", "description": "输出 .eprj3 工程目标目录路径"},
                "project_name": {"type": "string", "description": "可选英文工程名"},
                "model_spec": {"type": "string", "description": "可选模型标识，如 rule_planner、anthropic、openai、deepseek"},
            },
            "required": ["wish", "output_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "synthesize_from_netlist_json",
        "description": "供宿主大模型（DSH / Claude / GPT / Antigravity）直接提交任意开放式芯片的符号化 JSON 网表，一键编译出 0-ERC / 0-DRC 的 .eprj3 工程与 Gerber/BOM/CPL 生产包。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_dir": {"type": "string", "description": "输出 .eprj3 工程目录路径"},
                "raw_wish": {"type": "string", "description": "原始用户需求描述"},
                "netlist_plan": {"type": "object", "description": "结构化 JSON 网表计划（含 constraints, custom_chips, blocks, components, nets）"},
            },
            "required": ["output_dir", "netlist_plan"],
            "additionalProperties": False,
        },
    },
    {
        "name": "apply_wish_eco",
        "description": "对已生成的 .eprj3 工程执行追加/变更需求的真增量 ECO 改版（自动创建快照、锁定未改动位号与布局、局部重布、输出 ECO_Report.md；若超物理极限则自动回滚）。",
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
        "name": "inspect_eprj3_project",
        "description": "深度解析任意嘉立创EDA专业版 .eprj3 工程目录，返回器件、符号、封装、双层走线、过孔、铺铜与网络摘要。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_path": {"type": "string", "description": ".eprj3 目录或索引文件路径"}},
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_project_snapshots",
        "description": "列出指定 .eprj3 工程下的所有安全快照记录。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_dir": {"type": "string", "description": ".eprj3 工程目录"}},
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
                "project_dir": {"type": "string", "description": ".eprj3 工程目录"},
                "snapshot_id": {"type": "string", "description": "要恢复的快照 ID"},
            },
            "required": ["project_dir", "snapshot_id"],
            "additionalProperties": False,
        },
    },
]


class WishCraftMcpDispatcher:
    """Stateful MCP request dispatcher holding an orchestrator & part reflection cache."""

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.orchestrator = WishOrchestrator(cache_dir=cache_dir)
        self.cli_driver = EasyEdaCliDriver()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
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
