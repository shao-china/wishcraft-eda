"""Core data structures for WishSpec, VerifiedPart truth reflection, and symbolic NetlistIR."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class PowerRailSpec:
    name: str
    voltage_v: float
    max_current_ma: float = 500.0
    source: str = "USB_5V"


@dataclass
class FunctionalBlockSpec:
    block_id: str
    title: str
    category: str  # POWER | CORE | SENSOR | ACTUATOR | INTERFACE | PASSIVE
    primary_chip: str = ""
    requirements: list[str] = field(default_factory=list)


@dataclass
class BoardConstraintSpec:
    width_mm: float = 40.0
    height_mm: float = 30.0
    layers: int = 2
    max_bom_cny: float = 50.0
    mounting_holes: bool = True
    mounting_hole_dia_mm: float = 2.2


@dataclass
class WishSpec:
    title: str
    raw_wish: str
    power_rails: list[PowerRailSpec] = field(default_factory=list)
    blocks: list[FunctionalBlockSpec] = field(default_factory=list)
    constraints: BoardConstraintSpec = field(default_factory=BoardConstraintSpec)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WishSpec:
        return cls(
            title=str(data.get("title", "WishBoard")),
            raw_wish=str(data.get("raw_wish", "")),
            power_rails=[PowerRailSpec(**r) for r in data.get("power_rails", [])],
            blocks=[FunctionalBlockSpec(**b) for b in data.get("blocks", [])],
            constraints=BoardConstraintSpec(**(data.get("constraints") or {})),
        )


@dataclass
class PinTruth:
    """Ground-truth schematic pin geometry (10 mil schematic grid units)."""

    number: str
    name: str
    elec_type: str = "IO"  # POWER | GND | IN | OUT | IO | PASSIVE | NC
    side: str = "LEFT"     # LEFT | RIGHT | TOP | BOTTOM
    rel_x: float = -30.0   # Pin connection tip relative to symbol origin (10 mil)
    rel_y: float = 0.0
    length: float = 15.0
    rotation: float = 0.0


@dataclass
class PadTruth:
    """Ground-truth PCB footprint pad geometry (mil units)."""

    num: str
    rel_x_mil: float
    rel_y_mil: float
    width_mil: float
    height_mil: float
    layer_id: int = 1      # 1=Top SMD, 2=Bottom SMD, 12=Multi-layer Through-Hole
    hole_dia_mil: float = 0.0


@dataclass
class VerifiedPart:
    """Verified component definition backed by EasyEDA library reflection or datasheet truth."""

    lcsc_code: str
    mpn: str
    category: str          # U | R | C | D | LED | Q | J | SW | L
    package: str
    value: str
    unit_price_cny: float
    is_basic_part: bool
    description: str
    pins: list[PinTruth] = field(default_factory=list)
    pads: list[PadTruth] = field(default_factory=list)
    symbol_bbox: tuple[float, float, float, float] = (-20.0, -20.0, 20.0, 20.0)
    footprint_bbox_mil: tuple[float, float, float, float] = (-50.0, -35.0, 50.0, 35.0)
    edge_affinity: bool = False  # True for USB-C, connectors, switches, antennas
    grounding_source: str = "lcsc_verified_catalog"
    typical_application_notes: list[str] = field(default_factory=list)

    def get_pin(self, pin_id_or_name: str) -> PinTruth | None:
        token = pin_id_or_name.strip().upper()
        for p in self.pins:
            if p.number.upper() == token or p.name.upper() == token:
                return p
        return None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["symbol_bbox"] = list(self.symbol_bbox)
        d["footprint_bbox_mil"] = list(self.footprint_bbox_mil)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifiedPart:
        sb = data.get("symbol_bbox") or [-20.0, -20.0, 20.0, 20.0]
        fb = data.get("footprint_bbox_mil") or [-50.0, -35.0, 50.0, 35.0]
        return cls(
            lcsc_code=str(data["lcsc_code"]),
            mpn=str(data["mpn"]),
            category=str(data.get("category", "U")),
            package=str(data.get("package", "SMD")),
            value=str(data.get("value", data["mpn"])),
            unit_price_cny=float(data.get("unit_price_cny", 0.1)),
            is_basic_part=bool(data.get("is_basic_part", False)),
            description=str(data.get("description", "")),
            pins=[PinTruth(**p) for p in data.get("pins", [])],
            pads=[PadTruth(**p) for p in data.get("pads", [])],
            symbol_bbox=(float(sb[0]), float(sb[1]), float(sb[2]), float(sb[3])),
            footprint_bbox_mil=(float(fb[0]), float(fb[1]), float(fb[2]), float(fb[3])),
            edge_affinity=bool(data.get("edge_affinity", False)),
            grounding_source=str(data.get("grounding_source", "lcsc_verified_catalog")),
            typical_application_notes=list(data.get("typical_application_notes", [])),
        )


@dataclass
class ComponentInstance:
    designator: str
    role: str
    block_id: str
    part: VerifiedPart
    value: str = ""
    unique_id: str = ""
    locked_in_eco: bool = False
    sch_x: float = 0.0
    sch_y: float = 0.0
    sch_rotation: float = 0.0
    pcb_x_mil: float = 0.0
    pcb_y_mil: float = 0.0
    pcb_angle: float = 0.0
    pcb_layer: int = 1

    def effective_value(self) -> str:
        return self.value or self.part.value or self.part.mpn

    def to_dict(self) -> dict[str, Any]:
        return {
            "designator": self.designator,
            "role": self.role,
            "block_id": self.block_id,
            "part": self.part.to_dict(),
            "value": self.value,
            "unique_id": self.unique_id,
            "locked_in_eco": self.locked_in_eco,
            "sch_x": self.sch_x,
            "sch_y": self.sch_y,
            "sch_rotation": self.sch_rotation,
            "pcb_x_mil": self.pcb_x_mil,
            "pcb_y_mil": self.pcb_y_mil,
            "pcb_angle": self.pcb_angle,
            "pcb_layer": self.pcb_layer,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ComponentInstance:
        return cls(
            designator=str(data["designator"]),
            role=str(data.get("role", "")),
            block_id=str(data.get("block_id", "CORE")),
            part=VerifiedPart.from_dict(data["part"]),
            value=str(data.get("value", "")),
            unique_id=str(data.get("unique_id", "")),
            locked_in_eco=bool(data.get("locked_in_eco", False)),
            sch_x=float(data.get("sch_x", 0.0)),
            sch_y=float(data.get("sch_y", 0.0)),
            sch_rotation=float(data.get("sch_rotation", 0.0)),
            pcb_x_mil=float(data.get("pcb_x_mil", 0.0)),
            pcb_y_mil=float(data.get("pcb_y_mil", 0.0)),
            pcb_angle=float(data.get("pcb_angle", 0.0)),
            pcb_layer=int(data.get("pcb_layer", 1)),
        )


@dataclass
class PinRef:
    designator: str
    pin_number: str

    def to_tuple(self) -> tuple[str, str]:
        return (self.designator, self.pin_number)


@dataclass
class NetClassRule:
    name: str
    track_width_mil: float = 10.0
    clearance_mil: float = 6.0
    via_outer_mil: float = 24.0
    via_hole_mil: float = 12.0
    priority: int = 50


@dataclass
class NetlistIR:
    project_name: str
    spec: WishSpec
    components: dict[str, ComponentInstance] = field(default_factory=dict)
    nets: dict[str, list[PinRef]] = field(default_factory=dict)
    net_classes: dict[str, NetClassRule] = field(default_factory=dict)
    no_connect_pins: list[PinRef] = field(default_factory=list)
    firmware_pin_macros: dict[str, str] = field(default_factory=dict)

    def connect(self, net_name: str, designator: str, pin_id_or_name: str) -> None:
        """Connect a component pin (resolved by exact pin number or pin name) to `net_name`."""
        comp = self.components.get(designator)
        if comp is None:
            raise KeyError(f"Unknown component designator: {designator}")
        pin = comp.part.get_pin(pin_id_or_name)
        if pin is None:
            valid = [f"{p.number}({p.name})" for p in comp.part.pins]
            raise ValueError(
                f"Pin '{pin_id_or_name}' does not exist on {designator} ({comp.part.mpn}). Valid pins: {valid}"
            )
        pin_list = self.nets.setdefault(net_name, [])
        if not any(pr.designator == designator and pr.pin_number == pin.number for pr in pin_list):
            pin_list.append(PinRef(designator=designator, pin_number=pin.number))

    def mark_nc(self, designator: str, pin_id_or_name: str) -> None:
        comp = self.components[designator]
        pin = comp.part.get_pin(pin_id_or_name)
        if pin is None:
            raise ValueError(f"Pin '{pin_id_or_name}' not found on {designator}")
        if not any(pr.designator == designator and pr.pin_number == pin.number for pr in self.no_connect_pins):
            self.no_connect_pins.append(PinRef(designator=designator, pin_number=pin.number))

    def estimate_bom_cost_cny(self) -> float:
        return round(sum(c.part.unit_price_cny for c in self.components.values()), 2)

    def classify_net(self, net_name: str) -> NetClassRule:
        u = net_name.upper()
        if u == "GND":
            return self.net_classes.get("GND", NetClassRule("GND", 18.0, 6.0, 24.0, 12.0, priority=10))
        if any(tok in u for tok in ("VCC", "VDD", "VBUS", "VBAT", "3V3", "5V", "12V", "20V", "VIN", "VOUT")):
            return self.net_classes.get("POWER", NetClassRule("POWER", 16.0, 7.0, 24.0, 12.0, priority=90))
        if any(tok in u for tok in ("USB_DP", "USB_DM", "D+", "D-", "SCL", "SDA", "SWD", "CLK")):
            return self.net_classes.get("HIGH_SPEED", NetClassRule("HIGH_SPEED", 8.0, 6.0, 22.0, 12.0, priority=95))
        return self.net_classes.get("SIGNAL", NetClassRule("SIGNAL", 8.0, 6.0, 22.0, 12.0, priority=50))

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "spec": self.spec.to_dict(),
            "components": {k: v.to_dict() for k, v in self.components.items()},
            "nets": {k: [asdict(pr) for pr in v] for k, v in self.nets.items()},
            "net_classes": {k: asdict(v) for k, v in self.net_classes.items()},
            "no_connect_pins": [asdict(pr) for pr in self.no_connect_pins],
            "firmware_pin_macros": dict(self.firmware_pin_macros),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NetlistIR:
        return cls(
            project_name=str(data["project_name"]),
            spec=WishSpec.from_dict(data["spec"]),
            components={k: ComponentInstance.from_dict(v) for k, v in data.get("components", {}).items()},
            nets={
                k: [PinRef(**pr) for pr in v]
                for k, v in data.get("nets", {}).items()
            },
            net_classes={k: NetClassRule(**v) for k, v in data.get("net_classes", {}).items()},
            no_connect_pins=[PinRef(**pr) for pr in data.get("no_connect_pins", [])],
            firmware_pin_macros=dict(data.get("firmware_pin_macros", {})),
        )
