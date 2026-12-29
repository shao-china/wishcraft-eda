"""ERC (Electrical Rule Check) Audit & Closed-Loop Self-Healing Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from wishcraft.eda.cli_driver import EasyEdaCliDriver
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.schematic_builder import CompiledSchematic, layout_and_compile_schematic

OPTIONAL_UNCONNECTED_PIN_NAMES = {
    "NC",
    "DNC",
    "NC_TERM",
    "NC1",
    "NC2",
    "NC3",
    "NC4",
    "DOUT",
    "ALERT",
    "PG",
    "STDBY",
    "TXD0",
    "RXD0",
    "SHIELD",
    "CFG2",
    "CFG3",
}


@dataclass
class ErcViolation:
    code: str
    severity: str  # ERROR | WARNING | HEALED
    message: str
    location: str = ""


@dataclass
class ErcResult:
    ok: bool
    rounds: int
    compiled: CompiledSchematic
    violations: list[ErcViolation] = field(default_factory=list)
    healed_actions: list[str] = field(default_factory=list)
    live_eda_erc: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rounds": self.rounds,
            "error_count": sum(1 for v in self.violations if v.severity == "ERROR"),
            "warning_count": sum(1 for v in self.violations if v.severity == "WARNING"),
            "healed_actions": self.healed_actions,
            "violations": [
                {"code": v.code, "severity": v.severity, "message": v.message, "location": v.location}
                for v in self.violations
            ],
            "live_eda_erc": self.live_eda_erc,
        }


def run_erc_check_and_heal(
    netlist: NetlistIR,
    max_rounds: int = 3,
    cli_driver: EasyEdaCliDriver | None = None,
    live_session_id: str = "",
) -> ErcResult:
    """Compile schematic, run comprehensive ERC checks, and auto-heal collisions/optional NC pins."""
    spacing_x = 240.0
    spacing_y = 170.0
    healed_actions: list[str] = []
    violations: list[ErcViolation] = []
    compiled = layout_and_compile_schematic(netlist, spacing_x=spacing_x, spacing_y=spacing_y)

    for round_idx in range(1, max_rounds + 1):
        violations = []
        pin_to_net: dict[tuple[str, str], str] = {}
        for net_name, refs in netlist.nets.items():
            if len(refs) == 1 and net_name.upper() not in ("GND", "VCC", "3V3", "5V", "VBUS", "VBAT"):
                violations.append(
                    ErcViolation(
                        code="SINGLE_PIN_NET",
                        severity="ERROR",
                        message=f"单端悬空网络 '{net_name}' 仅连接了一个引脚 {refs[0].designator}.{refs[0].pin_number}",
                        location=f"{refs[0].designator}.{refs[0].pin_number}",
                    )
                )
            for ref in refs:
                pin_to_net[(ref.designator, ref.pin_number)] = net_name

        if "GND" not in netlist.nets:
            violations.append(
                ErcViolation(code="MISSING_GND_NET", severity="ERROR", message="原理图缺少公共参考地网络 GND")
            )

        nc_set = {(pr.designator, pr.pin_number) for pr in netlist.no_connect_pins}
        healed_in_round = False

        # Check every pin on every component
        for des, comp in netlist.components.items():
            for pin in comp.part.pins:
                key = (des, pin.number)
                if key in pin_to_net or key in nc_set:
                    continue
                is_optional_usb_data = comp.part.category == "J" and pin.name.upper() in {"DP", "DM"}
                if pin.elec_type == "NC" or pin.name.upper() in OPTIONAL_UNCONNECTED_PIN_NAMES or is_optional_usb_data:
                    netlist.mark_nc(des, pin.number)
                    nc_set.add(key)
                    msg = f"自动为可选悬空引脚 {des}.{pin.number}({pin.name}) 添加 NC 非连接标记"
                    healed_actions.append(msg)
                    healed_in_round = True
                else:
                    violations.append(
                        ErcViolation(
                            code="UNCONNECTED_PIN",
                            severity="ERROR",
                            message=f"必连引脚未连接: {des} ({comp.part.mpn}) 引脚 {pin.number}({pin.name})",
                            location=f"{des}.{pin.number}",
                        )
                    )

        # Check netlabel coordinate collision across distinct nets
        coord_to_net: dict[tuple[float, float], str] = {}
        collision_found = False
        for nl in compiled.net_labels:
            pt = (round(float(nl["x"]), 1), round(float(nl["y"]), 1))
            nname = str(nl["net"])
            if pt in coord_to_net and coord_to_net[pt] != nname:
                collision_found = True
                violations.append(
                    ErcViolation(
                        code="PIN_STUB_SHORT_COLLISION",
                        severity="ERROR",
                        message=f"原理图端点坐标重叠导致意外短接: {coord_to_net[pt]} vs {nname} @ {pt}",
                        location=str(pt),
                    )
                )
            else:
                coord_to_net[pt] = nname

        if collision_found and round_idx < max_rounds:
            spacing_x += 60.0
            spacing_y += 40.0
            healed_actions.append(f"检测到导线端点拥挤，自动扩大分区间距至 ({spacing_x}, {spacing_y}) 重排")
            compiled = layout_and_compile_schematic(netlist, spacing_x=spacing_x, spacing_y=spacing_y)
            continue

        if healed_in_round and round_idx < max_rounds:
            compiled = layout_and_compile_schematic(netlist, spacing_x=spacing_x, spacing_y=spacing_y)
            continue

        break

    live_res: dict[str, Any] | None = None
    if cli_driver and live_session_id:
        live_res = cli_driver.invoke_js(
            live_session_id,
            "const res = await eda.sch_Drc.check(); return res;",
            timeout_sec=20,
        )

    errors = [v for v in violations if v.severity == "ERROR"]
    return ErcResult(
        ok=len(errors) == 0,
        rounds=round_idx,
        compiled=compiled,
        violations=violations,
        healed_actions=healed_actions,
        live_eda_erc=live_res,
    )
