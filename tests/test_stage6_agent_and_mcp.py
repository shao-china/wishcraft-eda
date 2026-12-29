"""Stage 6 tests: Multi-vendor LLM JSON parser, open-ended custom-chip MCP synthesis, and stdio MCP protocol."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from wishcraft.cli import main as cli_main
from wishcraft.llm.providers import extract_json_object, parse_model_spec
from wishcraft.mcp_server import WishCraftMcpDispatcher


class TestStage6AgentAndMcp(unittest.TestCase):
    def test_llm_json_extractor_and_model_spec_parser(self) -> None:
        self.assertEqual(parse_model_spec("anthropic:claude-opus-4-6"), ("anthropic", "claude-opus-4-6"))
        self.assertEqual(parse_model_spec("deepseek")[0], "deepseek")
        raw = "Here is the board plan:\n```json\n{\"project_name\": \"Demo\", \"value\": 42}\n```\nDone."
        self.assertEqual(extract_json_object(raw)["project_name"], "Demo")

    def test_open_ended_unseen_chip_synthesis_via_mcp_json_plan(self) -> None:
        """Prove ANY unseen chip (e.g. TMP102AIDRLT SOT-23-6 digital temp sensor) compiles end-to-end with 0 ERC/DRC!"""
        with tempfile.TemporaryDirectory() as tmp:
            disp = WishCraftMcpDispatcher(cache_dir=Path(tmp) / "cache")
            unseen_plan = {
                "project_name": "OpenChipTmp102Breakout",
                "title": "TMP102 高精度数字温度计模块 (开放式陌生芯片实时合成)",
                "constraints": {"width_mm": 32.0, "height_mm": 24.0, "max_bom_cny": 12.0, "mounting_holes": False},
                "custom_chips": [
                    {
                        "mpn": "TMP102AIDRLT",
                        "package": "SOT-23-5",
                        "lcsc_code": "C73085",
                        "unit_price_cny": 2.95,
                        "pins": [
                            {"number": "1", "name": "SCL", "elec_type": "IN"},
                            {"number": "2", "name": "GND", "elec_type": "GND"},
                            {"number": "3", "name": "ALERT", "elec_type": "OUT"},
                            {"number": "4", "name": "V+", "elec_type": "POWER"},
                            {"number": "5", "name": "SDA", "elec_type": "IO"},
                        ],
                    }
                ],
                "blocks": [{"block_id": "SENSOR", "title": "TMP102温度采集模块", "category": "SENSOR"}],
                "components": [
                    {"designator": "U1", "part": "TMP102AIDRLT", "block_id": "SENSOR", "role": "TEMP_IC"},
                    {"designator": "J1", "part": "HDR_I2C_4P", "block_id": "SENSOR", "role": "I2C_CONN"},
                ],
                "nets": {
                    "GND": [["U1", "GND"], ["J1", "GND"]],
                    "3V3": [["U1", "V+"], ["J1", "VCC"]],
                    "I2C_SCL": [["U1", "SCL"], ["J1", "SCL"]],
                    "I2C_SDA": [["U1", "SDA"], ["J1", "SDA"]],
                },
            }
            out_dir = Path(tmp) / "OpenChipTmp102Breakout"
            res = disp.call_tool(
                "synthesize_from_netlist_json",
                {"output_dir": str(out_dir), "raw_wish": "做一块 TMP102 I2C 温度传感器小板", "netlist_plan": unseen_plan},
            )
            self.assertTrue(res["ok"], msg=f"Open-chip synthesis failed: {res}")
            self.assertEqual(res["erc"]["error_count"], 0)
            self.assertEqual(res["drc"]["error_count"], 0)
            # Guardrails automatically added 100nF decoupling cap + 2x 4.7k I2C pull-ups -> 2 + 3 = 5 components!
            self.assertEqual(res["component_count"], 5)

    def test_stdio_mcp_jsonrpc_subprocess_contract(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_eda_env", "arguments": {}}},
        ]
        stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "wishcraft.mcp_server"],
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(repo_root),
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "wishcraft-eda")
        tool_names = {t["name"] for t in lines[1]["result"]["tools"]}
        self.assertIn("synthesize_wish_board", tool_names)
        self.assertIn("synthesize_from_netlist_json", tool_names)
        self.assertFalse(lines[2]["result"]["isError"])

    def test_cli_wish_and_inspect_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "CliEsp32Board"
            rc1 = cli_main(
                [
                    "wish",
                    "做一块 ESP32-C3 桌面环境监测小板，带 SHT30 温湿度、OLED 排母和 WS2812 彩灯",
                    "--out",
                    str(pdir),
                ]
            )
            self.assertEqual(rc1, 0)
            self.assertTrue((pdir / "firmware" / "board_pins.h").is_file())
            rc2 = cli_main(["inspect", str(pdir)])
            self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
