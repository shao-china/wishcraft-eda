"""Reproducible 4-Case Competition Benchmark Suite via real JSON-RPC 2.0 stdio MCP protocol.

Usage:
    python examples/run_benchmark_suite.py --all
    python examples/run_benchmark_suite.py --case case01
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class StdioMcpTestClient:
    """Real subprocess JSON-RPC 2.0 stdio MCP client verifying authentic cross-process protocol."""

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "wishcraft.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(REPO_ROOT),
        )
        self._id = 0
        init_res = self.request("initialize", {})
        assert init_res["serverInfo"]["name"] == "wishcraft-eda"
        self.notify("notifications/initialized")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self._id += 1
        req = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        raw_line = self.proc.stdout.readline()
        if not raw_line:
            stderr_out = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP Server closed unexpectedly. stderr: {stderr_out}")
        resp = json.loads(raw_line)
        if "error" in resp:
            raise RuntimeError(f"RPC error: {resp['error']}")
        return resp["result"]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self.request("tools/call", {"name": name, "arguments": arguments})
        text = res["content"][0]["text"]
        return json.loads(text)

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)


def _assert_clean_build(res: dict[str, Any], label: str) -> None:
    if not res.get("ok"):
        raise AssertionError(f"[{label}] Build failed: {json.dumps(res, ensure_ascii=False, indent=2)}")
    assert res["erc"]["error_count"] == 0, f"[{label}] ERC errors != 0: {res['erc']}"
    assert res["autoroute"]["unrouted_nets"] == [], f"[{label}] Unrouted nets remain: {res['autoroute']}"
    assert res["drc"]["error_count"] == 0, f"[{label}] PCB DRC errors != 0: {res['drc']}"
    for key in ("gerber_zip", "bom_csv", "cpl_csv", "schematic_svg", "pcb_svg"):
        fpath = Path(res["deliverables"][key])
        assert fpath.is_file(), f"[{label}] Missing deliverable {key}: {fpath}"


def run_case01(mcp: StdioMcpTestClient, out_root: Path) -> dict[str, Any]:
    out_dir = out_root / "case01_555_breathing_charger"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    res = mcp.call_tool(
        "synthesize_wish_board",
        {
            "wish": "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm",
            "output_dir": str(out_dir),
            "project_name": "Case01_555BreathingCharger",
        },
    )
    _assert_clean_build(res, "Case 1")
    insp = mcp.call_tool("inspect_eprj3_project", {"project_path": str(out_dir)})
    assert insp["ok"] and insp["pcb_track_count"] > 20
    print(
        f"[Case 1 PASS] Type-C 锂电充电 555 呼吸灯板 | 器件: {res['component_count']} | "
        f"双层走线: {res['autoroute']['track_segment_count']} 段 / {res['autoroute']['via_count']} 过孔 | "
        f"ERC=0, DRC=0 | 预估 BOM: ¥{res['deliverables']['estimated_bom_cny']}"
    )
    return res


def run_case02(mcp: StdioMcpTestClient, out_root: Path) -> dict[str, Any]:
    out_dir = out_root / "case02_pd_decoy_power_meter"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    res = mcp.call_tool(
        "synthesize_wish_board",
        {
            "wish": "做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，总 BOM 成本控制在 15 元内，尺寸 46x34mm",
            "output_dir": str(out_dir),
            "project_name": "Case02_PdDecoyPowerMeter",
        },
    )
    _assert_clean_build(res, "Case 2A")
    assert res["deliverables"]["estimated_bom_cny"] <= 15.0, "BOM exceeded 15 CNY budget!"

    # Also verify Tier-3 Open Datasheet Reflection + JSON Netlist compilation on DRV8833 motor driver!
    ds_path = REPO_ROOT / "examples" / "datasheets" / "DRV8833_motor_driver.txt"
    ds_res = mcp.call_tool("parse_local_datasheet", {"file_path": str(ds_path), "lcsc_code": "C50506"})
    assert ds_res["ok"] and len(ds_res["part"]["pins"]) == 16

    drv_dir = out_root / "case02b_open_datasheet_drv8833"
    if drv_dir.exists():
        shutil.rmtree(drv_dir)
    drv_plan = {
        "project_name": "Case02B_Drv8833MotorDriver",
        "title": "DRV8833 双路直流电机驱动模块 (本地 Datasheet 实时解析合成)",
        "constraints": {"width_mm": 42.0, "height_mm": 32.0, "max_bom_cny": 15.0, "mounting_holes": False},
        "blocks": [{"block_id": "MOTOR_DRV", "title": "DRV8833双H桥电机驱动", "category": "ACTUATOR"}],
        "components": [
            {"designator": "U1", "part": "DRV8833", "block_id": "MOTOR_DRV", "role": "HBRIDGE_IC"},
            {"designator": "J1", "part": "HDR_I2C_4P", "block_id": "MOTOR_DRV", "role": "CTRL_IN_4P"},
            {"designator": "J2", "part": "HDR_I2C_4P", "block_id": "MOTOR_DRV", "role": "MOTOR_AB_OUT"},
            {"designator": "J3", "part": "HDR_OUT_2P", "block_id": "MOTOR_DRV", "role": "VM_PWR_IN"},
            {"designator": "R1", "part": "10k", "block_id": "MOTOR_DRV", "role": "NSLEEP_PU"},
            {"designator": "C1", "part": "100nF", "block_id": "MOTOR_DRV", "role": "VCP_CAP"},
            {"designator": "C2", "part": "1uF", "block_id": "MOTOR_DRV", "role": "VINT_BYP"},
        ],
        "nets": {
            "GND": [["U1", "GND"], ["U1", "AISEN"], ["U1", "BISEN"], ["J3", "GND"], ["C2", "2"]],
            "VM_PWR": [["J3", "VOUT"], ["U1", "VM"], ["R1", "1"], ["C1", "1"]],
            "NSLEEP_NET": [["R1", "2"], ["U1", "nSLEEP"]],
            "VCP_NET": [["C1", "2"], ["U1", "VCP"]],
            "VINT_NET": [["C2", "1"], ["U1", "VINT"]],
            "AIN1": [["J1", "1"], ["U1", "AIN1"]],
            "AIN2": [["J1", "2"], ["U1", "AIN2"]],
            "BIN1": [["J1", "3"], ["U1", "BIN1"]],
            "BIN2": [["J1", "4"], ["U1", "BIN2"]],
            "MOT_A1": [["U1", "AOUT1"], ["J2", "1"]],
            "MOT_A2": [["U1", "AOUT2"], ["J2", "2"]],
            "MOT_B1": [["U1", "BOUT1"], ["J2", "3"]],
            "MOT_B2": [["U1", "BOUT2"], ["J2", "4"]],
        },
        "no_connect_pins": [["U1", "nFAULT"]],
    }
    drv_res = mcp.call_tool(
        "synthesize_from_netlist_json",
        {"output_dir": str(drv_dir), "raw_wish": "从本地 DRV8833 手册合成双路电机驱动模块", "netlist_plan": drv_plan},
    )
    _assert_clean_build(drv_res, "Case 2B (Datasheet DRV8833)")
    print(
        f"[Case 2 PASS] 开放式芯片 PD快充诱骗+INA226功率计 (BOM ¥{res['deliverables']['estimated_bom_cny']} ≤ ¥15) "
        f"& 本地手册反射 DRV8833 双电机驱动板 | ERC=0, DRC=0"
    )
    return {"pd_power_meter": res, "datasheet_drv8833": drv_res}


def run_case03(mcp: StdioMcpTestClient, out_root: Path) -> dict[str, Any]:
    out_dir = out_root / "case03_esp32c3_env_node"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    res = mcp.call_tool(
        "synthesize_wish_board",
        {
            "wish": "做一块 ESP32-C3 桌面环境监测小板，Type-C 供电与原生 USB 烧录，集成 SHT30 温湿度传感器、0.96寸 OLED 排母和一颗 WS2812 彩灯，尺寸 52x38mm",
            "output_dir": str(out_dir),
            "project_name": "Case03_Esp32c3EnvNode",
        },
    )
    _assert_clean_build(res, "Case 3")
    fw_hdr = Path(res["deliverables"]["firmware_header"])
    assert fw_hdr.is_file(), "Missing firmware/board_pins.h!"
    hdr_txt = fw_hdr.read_text(encoding="utf-8")
    assert "ESP32-C3-MINI-1-N4" in hdr_txt and "PIN_I2C_SDA" in hdr_txt
    print(
        f"[Case 3 PASS] ESP32-C3 环境监测物联网板 | 器件: {res['component_count']} | "
        f"双层走线: {res['autoroute']['track_segment_count']} 段 | ERC=0, DRC=0 | 已同步生成 firmware/board_pins.h"
    )
    return res


def run_case04(mcp: StdioMcpTestClient, out_root: Path) -> dict[str, Any]:
    # Ensure Case 01 exists first, then copy to Case 04 workspace for incremental ECO & anomaly rollback testing
    src_dir = out_root / "case01_555_breathing_charger"
    if not src_dir.exists():
        run_case01(mcp, out_root)

    eco_dir = out_root / "case04_eco_and_anomaly_guard"
    if eco_dir.exists():
        shutil.rmtree(eco_dir)
    shutil.copytree(src_dir, eco_dir)

    # 4A: Valid True Incremental ECO
    eco_ok = mcp.call_tool(
        "apply_wish_eco",
        {
            "project_dir": str(eco_dir),
            "eco_wish": "保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁",
        },
    )
    assert eco_ok["ok"] and not eco_ok["rolled_back"], f"ECO 4A failed: {eco_ok}"
    _assert_clean_build(eco_ok["build"], "Case 4A ECO")
    assert "U1" in eco_ok["diff"]["locked_designators"] and "U2" in eco_ok["diff"]["locked_designators"]
    assert len(eco_ok["diff"]["added_designators"]) >= 5
    assert Path(eco_ok["eco_report"]).is_file()

    # 4B: Extreme Physical Anomaly -> Must intercept & auto-rollback cleanly!
    eco_anomaly = mcp.call_tool(
        "apply_wish_eco",
        {
            "project_dir": str(eco_dir),
            "eco_wish": "将整板尺寸强行缩小到 10x10mm",
        },
    )
    assert not eco_anomaly["ok"] and eco_anomaly["rolled_back"] is True, f"Expected rollback on 10x10mm: {eco_anomaly}"
    rec_mm = eco_anomaly["diagnosis"]["recommended_min_board_mm"]

    # Verify project on disk rolled back intact and still passes inspection with 0 errors
    insp = mcp.call_tool("inspect_eprj3_project", {"project_path": str(eco_dir)})
    assert insp["ok"] and insp["sch_component_count"] == eco_ok["build"]["component_count"]
    print(
        f"[Case 4 PASS] 真增量 ECO 改版 (锁定 {len(eco_ok['diff']['locked_designators'])} 个原位号, "
        f"新增 {eco_ok['diff']['added_designators']}, ERC=0, DRC=0) & "
        f"10x10mm 极端异常自动拦截无损回滚 (推荐最小尺寸 {rec_mm['width']:.0f}x{rec_mm['height']:.0f}mm)"
    )
    return {"eco_normal": eco_ok, "eco_anomaly_rollback": eco_anomaly}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run WishCraft-EDA 4 Standard Competition Benchmark Cases.")
    parser.add_argument("--case", choices=["case01", "case02", "case03", "case04"], default="")
    parser.add_argument("--all", action="store_true", help="Run all 4 benchmark cases end-to-end")
    parser.add_argument("--out", default=str(REPO_ROOT / "examples" / "build_artifacts"), help="Output directory")
    args = parser.parse_args(argv)

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    mcp = StdioMcpTestClient()
    try:
        run_all = args.all or not args.case
        if run_all or args.case == "case01":
            run_case01(mcp, out_root)
        if run_all or args.case == "case02":
            run_case02(mcp, out_root)
        if run_all or args.case == "case03":
            run_case03(mcp, out_root)
        if run_all or args.case == "case04":
            run_case04(mcp, out_root)
    finally:
        mcp.close()

    print(f"\nAll requested benchmark cases PASSED! Artifacts written to: {str(out_root).replace(chr(92), '/')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
