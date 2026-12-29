"""Topology-Gravity & Edge-Constrained Non-Overlapping PCB Component Placer."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from wishcraft.ir.schema import ComponentInstance, NetlistIR

MM_TO_MIL = 39.3700787


class BoardAreaInfeasibleError(ValueError):
    """Raised when requested board outline cannot physically accommodate components and routing channels."""

    def __init__(
        self,
        message: str,
        requested_mm: tuple[float, float],
        recommended_min_mm: tuple[float, float],
        component_area_mm2: float,
        available_area_mm2: float,
    ) -> None:
        super().__init__(message)
        self.requested_mm = requested_mm
        self.recommended_min_mm = recommended_min_mm
        self.component_area_mm2 = component_area_mm2
        self.available_area_mm2 = available_area_mm2

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_type": "BoardAreaInfeasibleError",
            "message": str(self),
            "requested_board_mm": {"width": self.requested_mm[0], "height": self.requested_mm[1]},
            "recommended_min_board_mm": {
                "width": self.recommended_min_mm[0],
                "height": self.recommended_min_mm[1],
            },
            "component_courtyard_area_mm2": round(self.component_area_mm2, 2),
            "available_interior_area_mm2": round(self.available_area_mm2, 2),
        }


@dataclass
class PlacedBox:
    designator: str
    x0: float
    y0: float
    x1: float
    y1: float

    def intersects(self, other: PlacedBox, gap_mil: float = 28.0) -> bool:
        return not (
            self.x1 + gap_mil <= other.x0
            or other.x1 + gap_mil <= self.x0
            or self.y1 + gap_mil <= other.y0
            or other.y1 + gap_mil <= self.y0
        )


def rotated_bbox(bbox: tuple[float, float, float, float], angle_deg: float) -> tuple[float, float, float, float]:
    bx0, by0, bx1, by1 = bbox
    a = int(round(angle_deg)) % 360
    if a == 90:
        return (-by1, bx0, -by0, bx1)
    if a == 180:
        return (-bx1, -by1, -bx0, -by0)
    if a == 270:
        return (by0, -bx1, by1, -bx0)
    return (bx0, by0, bx1, by1)


def get_mounting_holes_mil(netlist: NetlistIR) -> list[tuple[float, float, float]]:
    """Return `(x_mil, y_mil, hole_dia_mil)` for 4 corner mounting holes when enabled and board >= 24mm."""
    c = netlist.spec.constraints
    if not c.mounting_holes or c.width_mm < 24.0 or c.height_mm < 20.0:
        return []
    w_mil = c.width_mm * MM_TO_MIL
    h_mil = c.height_mm * MM_TO_MIL
    hd = c.mounting_hole_dia_mm * MM_TO_MIL
    inset = max(115.0, hd + 35.0)
    return [
        (round(inset, 1), round(inset, 1), round(hd, 1)),
        (round(w_mil - inset, 1), round(inset, 1), round(hd, 1)),
        (round(inset, 1), round(h_mil - inset, 1), round(hd, 1)),
        (round(w_mil - inset, 1), round(h_mil - inset, 1), round(hd, 1)),
    ]


def check_board_area_feasibility(netlist: NetlistIR) -> dict[str, Any]:
    """Verify every component fits inside board outline and total packing density <= 62%."""
    c = netlist.spec.constraints
    w_mil = c.width_mm * MM_TO_MIL
    h_mil = c.height_mm * MM_TO_MIL
    edge_margin_mil = 40.0

    usable_w = max(0.0, w_mil - 2 * edge_margin_mil)
    usable_h = max(0.0, h_mil - 2 * edge_margin_mil)
    usable_area_mil2 = usable_w * usable_h

    total_comp_area_mil2 = 0.0
    max_single_span_w = 0.0
    max_single_span_h = 0.0

    for comp in netlist.components.values():
        bx0, by0, bx1, by1 = comp.part.footprint_bbox_mil
        cw = bx1 - bx0
        ch = by1 - by0
        total_comp_area_mil2 += (cw + 28.0) * (ch + 28.0)
        long_side = max(cw, ch)
        short_side = min(cw, ch)
        max_single_span_w = max(max_single_span_w, long_side)
        max_single_span_h = max(max_single_span_h, short_side)

    holes = get_mounting_holes_mil(netlist)
    hole_area_mil2 = len(holes) * (135.0 * 135.0)
    effective_available_mil2 = max(0.0, usable_area_mil2 - hole_area_mil2)

    # Require routing channel overhead factor 1.65x
    required_area_mil2 = total_comp_area_mil2 * 1.65
    fits_dimensions = (
        max(usable_w, usable_h) >= max_single_span_w
        and min(usable_w, usable_h) >= max_single_span_h
    )

    if not fits_dimensions or effective_available_mil2 < required_area_mil2:
        needed_total_mil2 = required_area_mil2 + hole_area_mil2
        aspect = max(1.15, c.width_mm / max(1.0, c.height_mm))
        rec_h_mil = math.sqrt(needed_total_mil2 / aspect) + 2 * edge_margin_mil + 60.0
        rec_w_mil = rec_h_mil * aspect
        rec_w_mil = max(rec_w_mil, max_single_span_w + 140.0)
        rec_h_mil = max(rec_h_mil, max_single_span_h + 140.0)
        rec_w_mm = math.ceil(rec_w_mil / MM_TO_MIL)
        rec_h_mm = math.ceil(rec_h_mil / MM_TO_MIL)

        comp_mm2 = total_comp_area_mil2 / (MM_TO_MIL ** 2)
        avail_mm2 = effective_available_mil2 / (MM_TO_MIL ** 2)
        raise BoardAreaInfeasibleError(
            f"物理板框面积不足：当前请求尺寸 {c.width_mm:.1f}×{c.height_mm:.1f}mm "
            f"(可用净面积 {avail_mm2:.1f}mm²)，无法容纳 {len(netlist.components)} 个器件及双层布线通道 "
            f"(器件总占位 {comp_mm2:.1f}mm²)。建议最小可行板框尺寸为 {rec_w_mm}×{rec_h_mm}mm。",
            requested_mm=(c.width_mm, c.height_mm),
            recommended_min_mm=(float(rec_w_mm), float(rec_h_mm)),
            component_area_mm2=comp_mm2,
            available_area_mm2=avail_mm2,
        )

    return {
        "ok": True,
        "board_mil": (round(w_mil, 1), round(h_mil, 1)),
        "utilization_ratio": round(total_comp_area_mil2 / max(1.0, effective_available_mil2), 3),
    }


def _build_connectivity_weights(netlist: NetlistIR) -> dict[tuple[str, str], float]:
    weights: dict[tuple[str, str], float] = {}
    for net_name, refs in netlist.nets.items():
        if net_name.upper() == "GND" or len(refs) > 8:
            w = 0.15
        elif any(p in net_name.upper() for p in ("VCC", "3V3", "5V", "VBUS", "VBAT")):
            w = 0.45
        else:
            w = 2.0 / max(1, len(refs) - 1)
        for i in range(len(refs)):
            for j in range(i + 1, len(refs)):
                a, b = refs[i].designator, refs[j].designator
                if a != b:
                    pair = (a, b) if a < b else (b, a)
                    weights[pair] = weights.get(pair, 0.0) + w
    return weights


def place_pcb_components(netlist: NetlistIR) -> dict[str, Any]:
    """Place all components inside `[0, W_mil] x [0, H_mil]` with zero courtyard overlaps."""
    feasibility = check_board_area_feasibility(netlist)
    w_mil, h_mil = feasibility["board_mil"]
    margin = 45.0
    placed_boxes: list[PlacedBox] = []

    # Reserve corner mounting hole keepouts
    for idx, (hx, hy, hd) in enumerate(get_mounting_holes_mil(netlist)):
        r = hd * 0.5 + 32.0
        placed_boxes.append(PlacedBox(f"__HOLE_{idx}", hx - r, hy - r, hx + r, hy + r))

    placed_set: set[str] = set()

    def try_commit(comp: ComponentInstance, cx: float, cy: float, angle: float, gap: float = 32.0) -> bool:
        bx0, by0, bx1, by1 = rotated_bbox(comp.part.footprint_bbox_mil, angle)
        cand = PlacedBox(comp.designator, cx + bx0, cy + by0, cx + bx1, cy + by1)
        if cand.x0 < margin or cand.y0 < margin or cand.x1 > w_mil - margin or cand.y1 > h_mil - margin:
            return False
        for existing in placed_boxes:
            if cand.intersects(existing, gap_mil=gap):
                return False
        comp.pcb_x_mil = round(cx, 1)
        comp.pcb_y_mil = round(cy, 1)
        comp.pcb_angle = angle
        comp.pcb_layer = 1
        placed_boxes.append(cand)
        placed_set.add(comp.designator)
        return True

    # 1. Commit ECO-locked components first if valid
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        if comp.locked_in_eco and (comp.pcb_x_mil > 0.0 or comp.pcb_y_mil > 0.0):
            try_commit(comp, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, gap=24.0)

    conn_weights = _build_connectivity_weights(netlist)

    # Order remaining components: Edge connectors/modules -> Core ICs -> Discrete/Passives
    remaining = [
        netlist.components[d]
        for d in sorted(netlist.components)
        if d not in placed_set
    ]

    def placement_order_key(c: ComponentInstance) -> tuple[int, float, str]:
        bx0, by0, bx1, by1 = c.part.footprint_bbox_mil
        area = (bx1 - bx0) * (by1 - by0)
        if c.part.edge_affinity and "TYPE-C" in c.part.package.upper():
            tier = 0
        elif c.part.edge_affinity and c.part.category == "U":
            tier = 1
        elif c.part.edge_affinity:
            tier = 2
        elif c.part.category == "U":
            tier = 3
        elif c.part.category in ("Q", "D", "LED"):
            tier = 4
        else:
            tier = 5
        return (tier, -area, c.designator)

    remaining.sort(key=placement_order_key)

    # Prebuild candidate grid (40 mil step -> snapped to 10 mil router grid!)
    grid_points: list[tuple[float, float]] = []
    gx = 80.0
    while gx <= w_mil - 80.0:
        gy = 80.0
        while gy <= h_mil - 80.0:
            grid_points.append((round(gx, 1), round(gy, 1)))
            gy += 40.0
        gx += 40.0

    edge_slot_idx = 0
    ic_slot_idx = 0
    total_ics = max(1, sum(1 for c in netlist.components.values() if c.part.category == "U"))

    for comp in remaining:
        # Compute ideal target anchor (tx, ty, preferred_angle)
        pkg_u = comp.part.package.upper()
        if "TYPE-C" in pkg_u:
            tx, ty, pref_angles = 160.0, round(h_mil * 0.5, -1), [270.0, 90.0, 0.0]
        elif "ESP32-C3" in pkg_u:
            tx, ty, pref_angles = round(w_mil * 0.52, -1), round(h_mil - 270.0, -1), [0.0, 90.0]
        elif comp.part.edge_affinity:
            # Distribute headers/switches/battery connectors along right / top / bottom edges
            slots = [
                (w_mil - 140.0, h_mil * 0.5, 90.0),
                (w_mil - 140.0, h_mil * 0.26, 90.0),
                (w_mil - 140.0, h_mil * 0.74, 90.0),
                (w_mil * 0.5, 130.0, 0.0),
                (w_mil * 0.5, h_mil - 130.0, 0.0),
            ]
            sx, sy, sang = slots[edge_slot_idx % len(slots)]
            edge_slot_idx += 1
            tx, ty, pref_angles = sx, sy, [sang, 0.0, 90.0]
        elif comp.part.category == "U":
            # Spread ICs evenly across interior center band
            frac = (ic_slot_idx + 1) / (total_ics + 1)
            ic_slot_idx += 1
            tx = w_mil * (0.32 + 0.38 * frac)
            ty = h_mil * (0.45 if ic_slot_idx % 2 == 1 else 0.58)
            pref_angles = [0.0, 90.0]
        else:
            # Gravity centroid toward already-placed connected neighbors!
            num_x, num_y, total_w = 0.0, 0.0, 0.0
            for p_des in placed_set:
                pair = (comp.designator, p_des) if comp.designator < p_des else (p_des, comp.designator)
                w = conn_weights.get(pair, 0.0)
                # Strong extra pull for decoupling capacitor toward its named parent IC
                if p_des in comp.role.split("_"):
                    w += 5.0
                if w > 0:
                    p_comp = netlist.components[p_des]
                    num_x += w * p_comp.pcb_x_mil
                    num_y += w * p_comp.pcb_y_mil
                    total_w += w
            if total_w > 0:
                tx, ty = num_x / total_w, num_y / total_w
            else:
                tx, ty = w_mil * 0.5, h_mil * 0.5
            pref_angles = [0.0, 90.0, 180.0, 270.0]

        # Score candidate points by distance to target + wirelength to placed neighbors
        scored_candidates = sorted(
            grid_points,
            key=lambda pt: abs(pt[0] - tx) + abs(pt[1] - ty),
        )

        committed = False
        # Extra channel spacing around multi-pin ICs so escape wires always succeed
        req_gap = 75.0 if comp.part.category == "U" else 34.0
        for gap_try in (req_gap, 26.0):
            for cx, cy in scored_candidates:
                for ang in pref_angles:
                    if try_commit(comp, cx, cy, ang, gap=gap_try):
                        committed = True
                        break
                if committed:
                    break
            if committed:
                break

        if not committed:
            # Fine 20-mil fallback scan
            fx = 60.0
            while fx <= w_mil - 60.0 and not committed:
                fy = 60.0
                while fy <= h_mil - 60.0 and not committed:
                    for ang in (0.0, 90.0):
                        if try_commit(comp, fx, fy, ang, gap=20.0):
                            committed = True
                            break
                    fy += 20.0
                fx += 20.0

        if not committed:
            raise BoardAreaInfeasibleError(
                f"自动摆件在放置 {comp.designator} ({comp.part.mpn}) 时空间耗尽，请适当增大板框尺寸。",
                requested_mm=(netlist.spec.constraints.width_mm, netlist.spec.constraints.height_mm),
                recommended_min_mm=(
                    netlist.spec.constraints.width_mm + 8.0,
                    netlist.spec.constraints.height_mm + 6.0,
                ),
                component_area_mm2=0.0,
                available_area_mm2=0.0,
            )

    return {
        "ok": True,
        "placed_count": len(placed_set),
        "board_mil": (w_mil, h_mil),
        "utilization_ratio": feasibility["utilization_ratio"],
    }
