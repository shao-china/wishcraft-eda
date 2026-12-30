"""Unified Command-Line Interface for WishCraft-EDA (`wishcraft` / `python -m wishcraft.cli`).

Supports both:
- Step-by-step individual Skill execution (`list-skills`, `run-skill`, `run-workflow`);
- High-level commands (`check-env`, `wish`, `eco`, `inspect`, `studio`, `benchmark`, `mcp`).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from wishcraft.agent.orchestrator import WishOrchestrator
from wishcraft.eda.cli_driver import EasyEdaCliDriver
from wishcraft.eda.eprj3_codec import load_eprj3_project
from wishcraft.mcp_server import main as mcp_main
from wishcraft.skills_engine.registry import get_skill, list_all_skills, run_workflow_file
from wishcraft.studio_web import start_studio_server

STANDARD_BENCHMARK_WISHES: list[dict[str, str]] = [
    {
        "case_id": "case01_555_breathing_charger",
        "project_name": "Case01_555BreathingCharger",
        "wish": "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm",
    },
    {
        "case_id": "case02_pd_decoy_power_meter",
        "project_name": "Case02_PdDecoyPowerMeter",
        "wish": "做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，总 BOM 成本控制在 15 元内，尺寸 46x34mm",
    },
    {
        "case_id": "case03_esp32c3_env_node",
        "project_name": "Case03_Esp32c3EnvNode",
        "wish": "做一块 ESP32-C3 桌面环境监测小板，Type-C 供电与原生 USB 烧录，集成 SHT30 温湿度传感器、0.96寸 OLED 排母和一颗 WS2812 彩灯，尺寸 52x38mm",
    },
]


def run_multi_vendor_benchmark(vendors: list[str], out_root: Path) -> dict[str, Any]:
    """Run identical benchmark wishes across one or more model providers and write competition audit logs."""
    out_root.mkdir(parents=True, exist_ok=True)
    orch = WishOrchestrator(cache_dir=out_root / ".part_cache")
    vendor_reports: list[dict[str, Any]] = []

    for v_spec in vendors:
        v_clean = v_spec.strip()
        if not v_clean:
            continue
        case_results: list[dict[str, Any]] = []
        all_passed = True
        for item in STANDARD_BENCHMARK_WISHES:
            cdir = out_root / v_clean.replace(":", "_") / item["case_id"]
            res = orch.synthesize_wish(
                wish_text=item["wish"],
                output_dir=cdir,
                model_spec=v_clean,
                project_name=item["project_name"],
            )
            passed = bool(
                res.get("ok")
                and res.get("erc", {}).get("error_count") == 0
                and res.get("drc", {}).get("error_count") == 0
            )
            if not passed:
                all_passed = False
            case_results.append(
                {
                    "case_id": item["case_id"],
                    "passed": passed,
                    "component_count": res.get("component_count", 0),
                    "erc_errors": res.get("erc", {}).get("error_count"),
                    "drc_errors": res.get("drc", {}).get("error_count"),
                    "estimated_bom_cny": res.get("deliverables", {}).get("estimated_bom_cny"),
                    "llm": res.get("llm"),
                    "error": res.get("error"),
                }
            )
        vendor_reports.append(
            {
                "model_spec": v_clean,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "all_cases_passed": all_passed,
                "cases": case_results,
            }
        )

    summary = {"ok": True, "evaluated_models": len(vendor_reports), "results": vendor_reports}
    log_file = out_root / "benchmark_evidence.json"
    log_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    summary["evidence_file"] = str(log_file).replace("\\", "/")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wishcraft",
        description="WishCraft-EDA：面向嘉立创EDA专业版 (.eprj3 & lceda-pro CLI) 的 8-Skill 模块化许愿硬件开发 AI Agent",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-skills", help="列出全部 8 个独立可验证的模块化硬件开发 Skill")

    p_rsk = sub.add_parser("run-skill", help="单独执行某一个模块化 Skill (如 01-wish-spec-planner 或 06-pcb-autoroute)")
    p_rsk.add_argument("skill_id", help="Skill ID 或序号 (01～08)")
    p_rsk.add_argument("--project", required=True, help="目标工程工作目录路径")
    p_rsk.add_argument("--params", default="{}", help="JSON 格式的参数对象覆盖")

    p_rwf = sub.add_parser("run-workflow", help="按 JSON 工作流配置顺序编排运行多个 Skill")
    p_rwf.add_argument("workflow_path", help="Workflow JSON 文件路径")
    p_rwf.add_argument("--project", required=True, help="目标工程工作目录路径")
    p_rwf.add_argument("--params", default="{}", help="全局 JSON 参数覆盖")

    p_env = sub.add_parser("check-env", help="检测 Python 与本机 lceda-pro CLI 环境及桥接状态")
    p_env.add_argument("--live", action="store_true", help="探测正在运行的嘉立创EDA客户端桥接会话")

    p_wish = sub.add_parser("wish", help="从一句硬件愿望端到端生成 .eprj3 原理图 + 双层 45° PCB + Gerber/BOM/CPL")
    p_wish.add_argument("wish_text", help="自然语言硬件产品需求")
    p_wish.add_argument("--out", required=True, help="输出工程目录路径")
    p_wish.add_argument("--name", default="", help="工程名称（可选）")
    p_wish.add_argument("--model", default="rule_planner", help="模型渠道，如 rule_planner / anthropic / openai / deepseek / gemini")
    p_wish.add_argument("--datasheet", action="append", default=[], help="可选投喂本地芯片手册 PDF/TXT/MD 路径")

    p_eco = sub.add_parser("eco", help="对已有工程执行真增量 ECO 改版与闭环复验（异常超界自动回滚）")
    p_eco.add_argument("eco_wish", help="追加或变更的硬件需求")
    p_eco.add_argument("--project", required=True, help="目标 .eprj3 工程目录路径")

    p_insp = sub.add_parser("inspect", help="解析并校验任意 .eprj3 工程目录结构")
    p_insp.add_argument("project_path", help=".eprj3 工程目录或文件路径")

    p_studio = sub.add_parser("studio", help="启动本地可视化 Web 许愿工作台")
    p_studio.add_argument("--port", type=int, default=8765, help="监听端口 (默认 8765)")
    p_studio.add_argument("--out", default="examples/build_artifacts/studio", help="工作台生成工程存放目录")
    p_studio.add_argument("--open", action="store_true", help="自动打开浏览器")

    p_bench = sub.add_parser("benchmark", help="使用统一标杆测试集评测一家或多厂商大模型并输出实测运行证据")
    p_bench.add_argument("--vendors", default="rule_planner", help="逗号分隔的模型列表，如 anthropic,openai,deepseek")
    p_bench.add_argument("--out", default="benchmarks/output_projects", help="评测工程与日志输出目录")

    sub.add_parser("mcp", help="以标准 stdio JSON-RPC 2.0 MCP Server 模式运行")

    args = parser.parse_args(argv)

    if args.cmd == "mcp":
        return mcp_main()

    if args.cmd == "list-skills":
        print(json.dumps(list_all_skills(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "run-skill":
        sk = get_skill(args.skill_id)
        if sk is None:
            print(json.dumps({"ok": False, "error": f"Unknown skill_id: {args.skill_id}"}, ensure_ascii=False))
            return 1
        params_obj = json.loads(args.params)
        res = sk.run(args.project, params_obj).to_dict()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "run-workflow":
        params_obj = json.loads(args.params)
        res = run_workflow_file(args.workflow_path, args.project, overrides=params_obj)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "check-env":
        drv = EasyEdaCliDriver()
        caps = drv.discover_capabilities(probe_bridge=bool(args.live))
        print(json.dumps({"ok": True, **caps.to_dict()}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "wish":
        orch = WishOrchestrator()
        res = orch.synthesize_wish(
            wish_text=args.wish_text,
            output_dir=args.out,
            model_spec=args.model,
            datasheet_paths=args.datasheet,
            project_name=args.name,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "eco":
        orch = WishOrchestrator()
        res = orch.run_natural_language_eco(project_dir=args.project, eco_wish=args.eco_wish)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "inspect":
        model = load_eprj3_project(args.project_path)
        print(json.dumps({"ok": len(model.errors) == 0, **model.to_summary_dict()}, ensure_ascii=False, indent=2))
        return 0 if not model.errors else 1

    if args.cmd == "studio":
        start_studio_server(args.out, port=args.port, open_browser=bool(args.open))
        return 0

    if args.cmd == "benchmark":
        vendors = [v.strip() for v in str(args.vendors).split(",") if v.strip()]
        res = run_multi_vendor_benchmark(vendors, Path(args.out))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
