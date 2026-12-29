"""Universal Hardware Electrical Guardrails & Auto-Augmentation Engine for Arbitrary Chips."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import ComponentInstance, NetlistIR


@dataclass
class GuardrailIssue:
    code: str
    severity: str  # ERROR | WARNING | AUTO_FIXED
    message: str
    component: str = ""
    net: str = ""


@dataclass
class GuardrailReport:
    ok: bool
    issues: list[GuardrailIssue] = field(default_factory=list)
    auto_fixes_applied: list[str] = field(default_factory=list)
    estimated_bom_cny: float = 0.0
    within_budget: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": sum(1 for i in self.issues if i.severity == "ERROR"),
            "warning_count": sum(1 for i in self.issues if i.severity == "WARNING"),
            "auto_fixes_applied": self.auto_fixes_applied,
            "estimated_bom_cny": self.estimated_bom_cny,
            "within_budget": self.within_budget,
            "issues": [
                {
                    "code": i.code,
                    "severity": i.severity,
                    "message": i.message,
                    "component": i.component,
                    "net": i.net,
                }
                for i in self.issues
            ],
        }


def _next_designator(netlist: NetlistIR, prefix: str) -> str:
    idx = 1
    while f"{prefix}{idx}" in netlist.components:
        idx += 1
    return f"{prefix}{idx}"


def _pin_to_nets_map(netlist: NetlistIR) -> dict[tuple[str, str], list[str]]:
    mapping: dict[tuple[str, str], list[str]] = {}
    for net_name, refs in netlist.nets.items():
        for ref in refs:
            mapping.setdefault((ref.designator, ref.pin_number), []).append(net_name)
    return mapping


def apply_electrical_guardrails(
    netlist: NetlistIR,
    reflector: PartReflector,
    auto_fix: bool = True,
) -> GuardrailReport:
    """Audit and optionally auto-heal universal electrical design pitfalls on ANY arbitrary-chip NetlistIR."""
    issues: list[GuardrailIssue] = []
    fixes: list[str] = []

    # 1. Power-to-GND direct short check
    power_tokens = {"VCC", "VDD", "VBUS", "VBAT", "3V3", "5V", "12V", "20V", "VIN"}
    pin_map = _pin_to_nets_map(netlist)
    for (des, pnum), nets in pin_map.items():
        upper_nets = {n.upper() for n in nets}
        if "GND" in upper_nets and (upper_nets & power_tokens):
            issues.append(
                GuardrailIssue(
                    code="POWER_GND_SHORT",
                    severity="ERROR",
                    message=f"{des}.{pnum} 同时连接了电源轨与 GND: {nets}",
                    component=des,
                )
            )

    # 2. USB Type-C CC1/CC2 5.1k pulldown check (skip only if a dedicated USB-PD controller drives CC1/CC2)
    pd_controllers_on_cc = any(
        "CH224" in c.part.mpn.upper() or "FUSB302" in c.part.mpn.upper() or "HUSB238" in c.part.mpn.upper()
        for c in netlist.components.values()
    )
    for des, comp in list(netlist.components.items()):
        if "TYPE-C" in comp.part.package.upper() and not pd_controllers_on_cc:
            for cc_name in ("CC1", "CC2"):
                cc_pin = comp.part.get_pin(cc_name)
                if not cc_pin:
                    continue
                connected = pin_map.get((des, cc_pin.number), [])
                if not connected:
                    if auto_fix:
                        r_des = _next_designator(netlist, "R")
                        r_part = reflector.lookup("5.1k")
                        assert r_part is not None
                        netlist.components[r_des] = ComponentInstance(
                            designator=r_des,
                            role=f"{des}_{cc_name}_5K1_PULLDOWN",
                            block_id=comp.block_id,
                            part=r_part,
                            value="5.1k",
                        )
                        cc_net = f"{des}_{cc_name}"
                        netlist.connect(cc_net, des, cc_pin.number)
                        netlist.connect(cc_net, r_des, "1")
                        netlist.connect("GND", r_des, "2")
                        fixes.append(f"为 Type-C {des}.{cc_name} 自动补齐独立 5.1kΩ 下拉电阻 {r_des}")
                        issues.append(
                            GuardrailIssue(
                                code="TYPEC_CC_PULLDOWN_ADDED",
                                severity="AUTO_FIXED",
                                message=f"已自动为 {des}.{cc_name} 添加 5.1kΩ 下拉电阻 {r_des}",
                                component=des,
                                net=cc_net,
                            )
                        )
                    else:
                        issues.append(
                            GuardrailIssue(
                                code="TYPEC_CC_FLOATING",
                                severity="ERROR",
                                message=f"Type-C 接口 {des}.{cc_name} 悬空，C-to-C 线缆将无法受电！须各接独立 5.1kΩ 下拉电阻。",
                                component=des,
                            )
                        )

    # Refresh pin map
    pin_map = _pin_to_nets_map(netlist)

    # 3. IC local 100nF decoupling capacitor check on every U* supply rail
    decoupled_rails: set[str] = set()
    for des, comp in netlist.components.items():
        if comp.part.category == "C" and comp.effective_value().upper() in ("100NF", "0.1UF", "1UF"):
            p1_nets = set(pin_map.get((des, "1"), []))
            p2_nets = set(pin_map.get((des, "2"), []))
            if "GND" in p1_nets:
                decoupled_rails |= p2_nets
            elif "GND" in p2_nets:
                decoupled_rails |= p1_nets

    for des, comp in list(netlist.components.items()):
        if comp.part.category != "U":
            continue
        for pin in comp.part.pins:
            if pin.elec_type == "POWER":
                nets = pin_map.get((des, pin.number), [])
                if not nets:
                    issues.append(
                        GuardrailIssue(
                            code="IC_POWER_PIN_UNCONNECTED",
                            severity="ERROR",
                            message=f"芯片 {des} ({comp.part.mpn}) 电源引脚 {pin.number}({pin.name}) 未连接供电网络！",
                            component=des,
                        )
                    )
                    continue
                rail = nets[0]
                if rail not in decoupled_rails:
                    if auto_fix:
                        c_des = _next_designator(netlist, "C")
                        c_part = reflector.lookup("100nF")
                        assert c_part is not None
                        netlist.components[c_des] = ComponentInstance(
                            designator=c_des,
                            role=f"{des}_{pin.name}_DECOUPLING",
                            block_id=comp.block_id,
                            part=c_part,
                            value="100nF",
                        )
                        netlist.connect(rail, c_des, "1")
                        netlist.connect("GND", c_des, "2")
                        decoupled_rails.add(rail)
                        fixes.append(f"为芯片 {des} 供电轨 {rail} 自动补齐就近 100nF 去耦电容 {c_des}")
                        issues.append(
                            GuardrailIssue(
                                code="IC_DECOUPLING_ADDED",
                                severity="AUTO_FIXED",
                                message=f"已为 {des} 电源轨 {rail} 自动添加 100nF 去耦电容 {c_des}",
                                component=des,
                                net=rail,
                            )
                        )
                    else:
                        issues.append(
                            GuardrailIssue(
                                code="IC_MISSING_DECOUPLING",
                                severity="WARNING",
                                message=f"芯片 {des} 供电轨 {rail} 缺少 100nF 高频去耦电容",
                                component=des,
                                net=rail,
                            )
                        )

    # Refresh pin map
    pin_map = _pin_to_nets_map(netlist)

    # 4. I2C SDA/SCL pull-up resistor check
    logic_rail = "3V3" if "3V3" in netlist.nets else ("VCC" if "VCC" in netlist.nets else "5V")
    for net_name, refs in list(netlist.nets.items()):
        u = net_name.upper()
        if any(tok in u for tok in ("I2C_SDA", "I2C_SCL")) or u in ("SDA", "SCL"):
            has_pullup = False
            for r in refs:
                c = netlist.components[r.designator]
                if c.part.category == "R":
                    other_pin = "2" if r.pin_number == "1" else "1"
                    other_nets = pin_map.get((c.designator, other_pin), [])
                    if any(on != "GND" for on in other_nets):
                        has_pullup = True
                        break
            if not has_pullup:
                if auto_fix and logic_rail in netlist.nets:
                    r_des = _next_designator(netlist, "R")
                    r_part = reflector.lookup("4.7k")
                    assert r_part is not None
                    netlist.components[r_des] = ComponentInstance(
                        designator=r_des,
                        role=f"{net_name}_I2C_PULLUP",
                        block_id="INTERFACE",
                        part=r_part,
                        value="4.7k",
                    )
                    netlist.connect(net_name, r_des, "1")
                    netlist.connect(logic_rail, r_des, "2")
                    fixes.append(f"为开漏 I2C 总线 {net_name} 自动补齐 4.7kΩ 上拉电阻 {r_des} -> {logic_rail}")
                    issues.append(
                        GuardrailIssue(
                            code="I2C_PULLUP_ADDED",
                            severity="AUTO_FIXED",
                            message=f"已为 {net_name} 自动补齐 4.7kΩ 上拉电阻 {r_des}",
                            net=net_name,
                        )
                    )
                else:
                    issues.append(
                        GuardrailIssue(
                            code="I2C_MISSING_PULLUP",
                            severity="WARNING",
                            message=f"I2C 信号线 {net_name} 缺少上拉电阻",
                            net=net_name,
                        )
                    )

    # 5. Critical Reset / Enable pin floating check on arbitrary ICs
    pin_map = _pin_to_nets_map(netlist)
    nc_set = {(pr.designator, pr.pin_number) for pr in netlist.no_connect_pins}
    critical_names = {"RESET", "NRESET", "NRST", "RST", "EN", "CE", "CHIP_PU"}
    for des, comp in netlist.components.items():
        if comp.part.category != "U":
            continue
        for pin in comp.part.pins:
            if pin.name.upper() in critical_names:
                if not pin_map.get((des, pin.number)) and (des, pin.number) not in nc_set:
                    issues.append(
                        GuardrailIssue(
                            code="CRITICAL_ENABLE_RESET_FLOATING",
                            severity="ERROR",
                            message=f"芯片 {des} ({comp.part.mpn}) 关键使能/复位引脚 {pin.number}({pin.name}) 悬空！",
                            component=des,
                        )
                    )

    # 6. BOM Budget audit
    bom_cost = netlist.estimate_bom_cost_cny()
    max_budget = netlist.spec.constraints.max_bom_cny
    within_budget = bom_cost <= max_budget
    if not within_budget:
        issues.append(
            GuardrailIssue(
                code="BOM_BUDGET_EXCEEDED",
                severity="WARNING",
                message=f"当前 BOM 预估物料成本 ¥{bom_cost:.2f} 超出预算上限 ¥{max_budget:.2f}",
            )
        )

    has_errors = any(i.severity == "ERROR" for i in issues)
    return GuardrailReport(
        ok=not has_errors,
        issues=issues,
        auto_fixes_applied=fixes,
        estimated_bom_cny=bom_cost,
        within_budget=within_budget,
    )
