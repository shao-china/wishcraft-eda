"""Geometric PCB DRC Verifier, `.epcb2` V3 Compiler, Live EDA DRC Bridge, and PCB Vector SVG Renderer."""

from __future__ import annotations

import html
import json
import math
from dataclasses import dataclass, field
from typing import Any

from wishcraft.eda.cli_driver import EasyEdaCliDriver
from wishcraft.eda.eprj3_codec import format_v3_record, transform_pcb_point
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.pcb_autorouter import AutorouteResult
from wishcraft.synthesis.pcb_placer import MM_TO_MIL, PlacedBox, get_mounting_holes_mil, rotated_bbox
from wishcraft.synthesis.schematic_builder import emit_embedded_library_blocks, part_uuids


@dataclass
class DrcViolation:
    code: str
    severity: str  # ERROR | WARNING
    message: str
    net_a: str = ""
    net_b: str = ""
    x_mil: float = 0.0
    y_mil: float = 0.0


@dataclass
class PcbDrcReport:
    ok: bool
    epcb_lines: list[str]
    violations: list[DrcViolation] = field(default_factory=list)
    live_eda_drc: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": sum(1 for v in self.violations if v.severity == "ERROR"),
            "warning_count": sum(1 for v in self.violations if v.severity == "WARNING"),
            "violations": [
                {
                    "code": v.code,
                    "severity": v.severity,
                    "message": v.message,
                    "net_a": v.net_a,
                    "net_b": v.net_b,
                    "x_mil": v.x_mil,
                    "y_mil": v.y_mil,
                }
                for v in self.violations
            ],
            "live_eda_drc": self.live_eda_drc,
        }


def _pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_intersect(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> bool:
    o1 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    o2 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    o3 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    o4 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    if (o1 * o2 < 0) and (o3 * o4 < 0):
        return True
    return False


def _seg_seg_dist(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> float:
    if _segments_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        _pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        _pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        _pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        _pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def compile_pcb_and_verify_drc(
    netlist: NetlistIR,
    route_res: AutorouteResult,
    min_clearance_mil: float = 5.5,
    cli_driver: EasyEdaCliDriver | None = None,
    live_session_id: str = "",
) -> PcbDrcReport:
    """Emit authentic EasyEDA Pro V3 `.epcb2` records and run strict geometric DRC verification."""
    w_mil = round(netlist.spec.constraints.width_mm * MM_TO_MIL, 2)
    h_mil = round(netlist.spec.constraints.height_mm * MM_TO_MIL, 2)
    violations: list[DrcViolation] = []

    # 1. Check unrouted nets
    for unet in route_res.unrouted_nets:
        violations.append(
            DrcViolation(
                code="UNROUTED_NET",
                severity="ERROR",
                message=f"网络 '{unet}' 未完成全连通布线（存在残余飞线）",
                net_a=unet,
            )
        )

    # 2. Check component courtyard overlaps & board boundary
    boxes: list[PlacedBox] = []
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        bx0, by0, bx1, by1 = rotated_bbox(comp.part.footprint_bbox_mil, comp.pcb_angle)
        pbox = PlacedBox(des, comp.pcb_x_mil + bx0, comp.pcb_y_mil + by0, comp.pcb_x_mil + bx1, comp.pcb_y_mil + by1)
        if pbox.x0 < 0 or pbox.y0 < 0 or pbox.x1 > w_mil or pbox.y1 > h_mil:
            violations.append(
                DrcViolation(
                    code="COMPONENT_OUTSIDE_BOARD",
                    severity="ERROR",
                    message=f"器件 {des} 外框超出板框边界 ({w_mil}x{h_mil} mil)",
                    x_mil=comp.pcb_x_mil,
                    y_mil=comp.pcb_y_mil,
                )
            )
        for prev in boxes:
            if pbox.intersects(prev, gap_mil=0.0):
                violations.append(
                    DrcViolation(
                        code="COURTYARD_OVERLAP",
                        severity="ERROR",
                        message=f"器件 {des} 与 {prev.designator} 物理封装重叠！",
                        x_mil=comp.pcb_x_mil,
                        y_mil=comp.pcb_y_mil,
                    )
                )
        boxes.append(pbox)

    # 3. Check track-to-track & via-to-track clearance across distinct nets on same layer
    segs = route_res.segments
    for i in range(len(segs)):
        sa = segs[i]
        if min(sa.x1, sa.x2) < 0 or max(sa.x1, sa.x2) > w_mil or min(sa.y1, sa.y2) < 0 or max(sa.y1, sa.y2) > h_mil:
            violations.append(
                DrcViolation(
                    code="TRACK_OUTSIDE_BOARD",
                    severity="ERROR",
                    message=f"走线 {sa.net_name} 超出板框边界",
                    net_a=sa.net_name,
                    x_mil=sa.x1,
                    y_mil=sa.y1,
                )
            )
        for j in range(i + 1, len(segs)):
            sb = segs[j]
            if sa.layer_id != sb.layer_id or sa.net_name == sb.net_name:
                continue
            d = _seg_seg_dist(sa.x1, sa.y1, sa.x2, sa.y2, sb.x1, sb.y1, sb.x2, sb.y2)
            req = 0.5 * (sa.width_mil + sb.width_mil) + min_clearance_mil
            if d < req - 0.25:
                violations.append(
                    DrcViolation(
                        code="TRACK_CLEARANCE_VIOLATION",
                        severity="ERROR",
                        message=f"Layer {sa.layer_id} 异网走线间距不足: {sa.net_name} vs {sb.net_name} (实测 {d:.1f} mil < 要求 {req:.1f} mil)",
                        net_a=sa.net_name,
                        net_b=sb.net_name,
                        x_mil=sa.x1,
                        y_mil=sa.y1,
                    )
                )

    for via in route_res.vias:
        vr = via.outer_dia_mil * 0.5
        for sa in segs:
            if sa.net_name == via.net_name:
                continue
            d = _pt_seg_dist(via.x, via.y, sa.x1, sa.y1, sa.x2, sa.y2)
            req = vr + sa.width_mil * 0.5 + min_clearance_mil
            if d < req - 0.25:
                violations.append(
                    DrcViolation(
                        code="VIA_TRACK_CLEARANCE_VIOLATION",
                        severity="ERROR",
                        message=f"过孔 {via.net_name} 与走线 {sa.net_name} 间距不足 ({d:.1f} mil < {req:.1f} mil)",
                        net_a=via.net_name,
                        net_b=sa.net_name,
                        x_mil=via.x,
                        y_mil=via.y,
                    )
                )

    # 4. Build V3 `.epcb2` file lines
    parts_used = [c.part for c in netlist.components.values()]
    epcb_lines = emit_embedded_library_blocks(parts_used, for_pcb=True)

    body: list[str] = []
    ticket = 10
    layer_defs = [
        (1, "TOP", "Top Layer", "#ff0000"),
        (2, "BOTTOM", "Bottom Layer", "#0000ff"),
        (3, "TOP_SILK", "Top Silkscreen Layer", "#ffcc00"),
        (4, "BOTTOM_SILK", "Bottom Silkscreen Layer", "#66cc33"),
        (11, "OUTLINE", "Board Outline Layer", "#ff00ff"),
        (12, "MULTI", "Multi-Layer", "#c0c0c0"),
    ]
    for lid, ltype, lname, col in layer_defs:
        body.append(
            format_v3_record(
                {"type": "LAYER", "ticket": ticket, "id": json.dumps(["LAYER", lid])},
                {"layerType": ltype, "layerName": lname, "use": True, "show": True, "locked": False, "activeColor": col},
            )
        )
        ticket += 1

    # Declare nets
    for net_name in sorted(netlist.nets):
        body.append(
            format_v3_record(
                {"type": "NET", "ticket": ticket, "id": json.dumps(["NET", net_name])},
                {"netType": None, "specialColor": None, "retLine": True, "differentialName": None, "isPositiveNet": False},
            )
        )
        ticket += 1

    # Board outline rectangle on Layer 11
    outline_pts = [(0.0, 0.0, w_mil, 0.0), (w_mil, 0.0, w_mil, h_mil), (w_mil, h_mil, 0.0, h_mil), (0.0, h_mil, 0.0, 0.0)]
    for o_idx, (ox1, oy1, ox2, oy2) in enumerate(outline_pts, start=1):
        body.append(
            format_v3_record(
                {"type": "LINE", "ticket": ticket, "id": f"outline_{o_idx}"},
                {
                    "partitionId": "",
                    "groupId": 0,
                    "netName": "",
                    "layerId": 11,
                    "startX": ox1,
                    "startY": oy1,
                    "endX": ox2,
                    "endY": oy2,
                    "width": 10.0,
                    "locked": False,
                    "zIndex": o_idx,
                },
            )
        )
        ticket += 1

    # Corner mounting holes as non-plated / GND multi-layer pads
    for h_idx, (hx, hy, hd) in enumerate(get_mounting_holes_mil(netlist), start=1):
        body.append(
            format_v3_record(
                {"type": "PAD", "ticket": ticket, "id": f"mhole_{h_idx}"},
                {
                    "groupId": 0,
                    "netName": "GND",
                    "layerId": 12,
                    "num": f"MH{h_idx}",
                    "centerX": hx,
                    "centerY": hy,
                    "padAngle": 0,
                    "hole": {"holeType": "ROUND", "width": hd, "height": hd},
                    "defaultPad": {"padType": "ELLIPSE", "width": round(hd + 36.0, 1), "height": round(hd + 36.0, 1)},
                },
            )
        )
        ticket += 1

    # Map (designator, pin_num) -> net_name
    pad_net_lookup: dict[tuple[str, str], str] = {}
    for net_name, refs in netlist.nets.items():
        for ref in refs:
            pad_net_lookup[(ref.designator, ref.pin_number)] = net_name

    # Placed PCB components & PAD_NET bindings
    for c_idx, des in enumerate(sorted(netlist.components), start=1):
        comp = netlist.components[des]
        _, fp_uuid, dev_uuid = part_uuids(comp.part)
        cid = f"pcb_c{c_idx}"
        body.append(
            format_v3_record(
                {"type": "COMPONENT", "ticket": ticket, "id": cid},
                {
                    "partitionId": "",
                    "groupId": 0,
                    "layerId": comp.pcb_layer,
                    "x": comp.pcb_x_mil,
                    "y": comp.pcb_y_mil,
                    "angle": comp.pcb_angle,
                    "attrs": {
                        "Name": "",
                        "Value": comp.effective_value(),
                        "Supplier Part": comp.part.lcsc_code,
                        "Unique ID": comp.unique_id,
                    },
                    "locked": False,
                    "zIndex": 20 + c_idx,
                },
            )
        )
        ticket += 1
        for ak, av, vis in (("Designator", comp.designator, True), ("Footprint", fp_uuid, False), ("Device", dev_uuid, False)):
            body.append(
                format_v3_record(
                    {"type": "ATTR", "ticket": ticket, "id": f"{cid}_{ak}"},
                    {
                        "partitionId": "",
                        "groupId": 0,
                        "parentId": cid,
                        "layerId": 3,
                        "x": round(comp.pcb_x_mil - 25.0, 2),
                        "y": round(comp.pcb_y_mil + 30.0, 2),
                        "key": ak,
                        "value": av,
                        "keyVisible": False,
                        "valueVisible": vis,
                        "fontFamily": "Arial",
                        "fontSize": 45,
                        "strokeWidth": 6,
                        "angle": 0,
                    },
                )
            )
            ticket += 1

        for p_idx, pad in enumerate(comp.part.pads, start=1):
            pnet = pad_net_lookup.get((des, pad.num), "")
            body.append(
                format_v3_record(
                    {"type": "PAD_NET", "ticket": ticket, "id": json.dumps(["PAD_NET", cid, pad.num, f"e{p_idx}"])},
                    {"partitionId": "", "padNet": pnet, "padLen": 0},
                )
            )
            ticket += 1

    # Copper tracks (LINE on layer 1 or 2)
    for t_idx, seg in enumerate(route_res.segments, start=1):
        body.append(
            format_v3_record(
                {"type": "LINE", "ticket": ticket, "id": f"trk_{t_idx}"},
                {
                    "partitionId": "",
                    "groupId": 0,
                    "netName": seg.net_name,
                    "layerId": seg.layer_id,
                    "startX": round(seg.x1, 2),
                    "startY": round(seg.y1, 2),
                    "endX": round(seg.x2, 2),
                    "endY": round(seg.y2, 2),
                    "width": seg.width_mil,
                    "locked": False,
                    "zIndex": 100 + t_idx,
                },
            )
        )
        ticket += 1

    # Vias
    for v_idx, via in enumerate(route_res.vias, start=1):
        body.append(
            format_v3_record(
                {"type": "VIA", "ticket": ticket, "id": f"via_{v_idx}"},
                {
                    "partitionId": "",
                    "groupId": 0,
                    "netName": via.net_name,
                    "layerId": 12,
                    "x": round(via.x, 2),
                    "y": round(via.y, 2),
                    "diameter": via.outer_dia_mil,
                    "holeDiameter": via.hole_dia_mil,
                    "locked": False,
                },
            )
        )
        ticket += 1

    # Dual-layer GND solid copper pour
    if "GND" in netlist.nets:
        for p_layer in route_res.gnd_pour_layers:
            body.append(
                format_v3_record(
                    {"type": "POUR", "ticket": ticket, "id": f"pour_gnd_L{p_layer}"},
                    {
                        "partitionId": "",
                        "groupId": 0,
                        "netName": "GND",
                        "layerId": p_layer,
                        "width": 8.0,
                        "name": f"GND_POUR_L{p_layer}",
                        "order": p_layer,
                        "path": [["R", 15.0, 15.0, round(w_mil - 30.0, 2), round(h_mil - 30.0, 2), 0, 0]],
                        "pourType": {"pourType": "SOLID", "fineness": 8},
                        "keepIsland": False,
                    },
                )
            )
            ticket += 1

    epcb_lines.extend(f"@@PCB_BODY@@{ln}" for ln in body)

    live_drc: dict[str, Any] | None = None
    if cli_driver and live_session_id:
        live_drc = cli_driver.invoke_js(
            live_session_id,
            "const res = await eda.pcb_Drc.checkDetailed({ includeGroups: true }); return res;",
            timeout_sec=25,
        )

    errors = [v for v in violations if v.severity == "ERROR"]
    return PcbDrcReport(
        ok=len(errors) == 0,
        epcb_lines=epcb_lines,
        violations=violations,
        live_eda_drc=live_drc,
    )


def render_pcb_svg(netlist: NetlistIR, route_res: AutorouteResult) -> str:
    """Render high-contrast vector SVG preview of the routed 2-layer PCB."""
    w_mil = round(netlist.spec.constraints.width_mm * MM_TO_MIL, 1)
    h_mil = round(netlist.spec.constraints.height_mm * MM_TO_MIL, 1)
    pad = 80.0
    vw, vh = w_mil + 2 * pad, h_mil + 2 * pad

    def sx(x: float) -> float:
        return round(pad + x, 2)

    def sy(y: float) -> float:
        return round(pad + (h_mil - y), 2)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw:.0f} {vh:.0f}" style="background:#0c1612;font-family:Consolas,Segoe UI,sans-serif">',
        # FR4 Green solder mask substrate & magenta board outline
        f'<rect x="{sx(0)}" y="{sy(h_mil)}" width="{w_mil}" height="{h_mil}" fill="#123d28" stroke="#ff33cc" stroke-width="4" rx="18"/>',
        # Subtle GND copper pour tint
        f'<rect x="{sx(18)}" y="{sy(h_mil - 18)}" width="{w_mil - 36}" height="{h_mil - 36}" fill="#195237" fill-opacity="0.45"/>',
    ]

    # Bottom layer tracks first (blue)
    for seg in route_res.segments:
        if seg.layer_id == 2:
            out.append(
                f'<line x1="{sx(seg.x1)}" y1="{sy(seg.y1)}" x2="{sx(seg.x2)}" y2="{sy(seg.y2)}" stroke="#3b82f6" stroke-width="{seg.width_mil}" stroke-linecap="round" opacity="0.88"/>'
            )

    # Top layer tracks (red)
    for seg in route_res.segments:
        if seg.layer_id == 1:
            out.append(
                f'<line x1="{sx(seg.x1)}" y1="{sy(seg.y1)}" x2="{sx(seg.x2)}" y2="{sy(seg.y2)}" stroke="#ef4444" stroke-width="{seg.width_mil}" stroke-linecap="round" opacity="0.95"/>'
            )

    # Component courtyards, gold ENIG pads & silkscreen designators
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        bx0, by0, bx1, by1 = rotated_bbox(comp.part.footprint_bbox_mil, comp.pcb_angle)
        cx0, cy1 = sx(comp.pcb_x_mil + bx0), sy(comp.pcb_y_mil + by1)
        cw, ch = bx1 - bx0, by1 - by0
        out.append(
            f'<rect x="{cx0}" y="{cy1}" width="{cw}" height="{ch}" fill="none" stroke="#eab308" stroke-width="2" stroke-opacity="0.65"/>'
        )
        ang = int(round(comp.pcb_angle)) % 360
        for p in comp.part.pads:
            px, py = transform_pcb_point(p.rel_x_mil, p.rel_y_mil, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, comp.pcb_layer)
            pw, ph = (p.height_mil, p.width_mil) if ang in (90, 270) else (p.width_mil, p.height_mil)
            out.append(
                f'<rect x="{sx(px - pw * 0.5)}" y="{sy(py + ph * 0.5)}" width="{pw}" height="{ph}" fill="#d4af37" stroke="#fef08a" stroke-width="1" rx="3"/>'
            )
        out.append(
            f'<text x="{sx(comp.pcb_x_mil)}" y="{sy(comp.pcb_y_mil)}" text-anchor="middle" dominant-baseline="middle" fill="#ffffff" font-size="28" font-weight="bold">{html.escape(des)}</text>'
        )

    # Vias
    for v in route_res.vias:
        out.append(f'<circle cx="{sx(v.x)}" cy="{sy(v.y)}" r="{v.outer_dia_mil * 0.5}" fill="#cbd5e1" stroke="#475569" stroke-width="1.5"/>')
        out.append(f'<circle cx="{sx(v.x)}" cy="{sy(v.y)}" r="{v.hole_dia_mil * 0.5}" fill="#0c1612"/>')

    # Mounting holes
    for hx, hy, hd in get_mounting_holes_mil(netlist):
        out.append(f'<circle cx="{sx(hx)}" cy="{sy(hy)}" r="{hd * 0.5 + 16}" fill="#d4af37"/>')
        out.append(f'<circle cx="{sx(hx)}" cy="{sy(hy)}" r="{hd * 0.5}" fill="#0c1612"/>')

    out.append("</svg>")
    return "\n".join(out)
