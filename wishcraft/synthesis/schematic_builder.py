"""Orthogonal Partitioned Schematic Synthesis Engine (`.esch2` V3 emitter + SVG preview)."""

from __future__ import annotations

import hashlib
import html
import time
from dataclasses import dataclass, field
from typing import Any

from wishcraft.eda.eprj3_codec import format_v3_record, transform_sch_point
from wishcraft.ir.schema import ComponentInstance, NetlistIR, VerifiedPart


def _stable_uuid(seed: str) -> str:
    return hashlib.md5(seed.encode("utf-8")).hexdigest()


@dataclass
class CompiledSchematic:
    esch_lines: list[str]
    pin_endpoints: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    wire_segments: list[tuple[float, float, float, float, str]] = field(default_factory=list)
    net_labels: list[dict[str, Any]] = field(default_factory=list)
    block_frames: list[dict[str, Any]] = field(default_factory=list)


def emit_embedded_library_blocks(parts: list[VerifiedPart], for_pcb: bool = False) -> list[str]:
    """Emit V3 `SYMBOL`, `FOOTPRINT`, and `DEVICE` DOCHEAD blocks for all referenced parts."""
    lines: list[str] = []
    now_ms = int(time.time() * 1000)
    client_id = "wishcraft0000001"
    user_obj = {"uuid": _stable_uuid("wishcraft_user"), "nickname": "wishcraft", "username": "wishcraft", "avatar": ""}
    seen_codes: set[str] = set()

    for part in parts:
        if part.lcsc_code in seen_codes:
            continue
        seen_codes.add(part.lcsc_code)

        sym_uuid = _stable_uuid(f"SYM:{part.lcsc_code}")
        fp_uuid = _stable_uuid(f"FP:{part.lcsc_code}")
        dev_uuid = _stable_uuid(f"DEV:{part.lcsc_code}")
        part_id = f"{part.mpn}.1"

        # 1. SYMBOL block
        t = 1
        lines.append(
            format_v3_record(
                {"type": "DOCHEAD", "ticket": t},
                {
                    "docType": "SYMBOL",
                    "client": client_id,
                    "uuid": sym_uuid,
                    "updateTime": now_ms,
                    "version": str(now_ms),
                    "editVersion": "4.1.128",
                    "user": user_obj,
                },
            )
        )
        t += 1
        lines.append(
            format_v3_record(
                {"type": "CANVAS", "ticket": t, "id": "CANVAS"},
                {"originX": 0, "originY": 0, "yAxisDirection": "up"},
            )
        )
        t += 1
        bx1, by1, bx2, by2 = part.symbol_bbox
        lines.append(
            format_v3_record(
                {"type": "PART", "ticket": t, "id": part_id},
                {"BBOX": [bx1, by1, bx2, by2], "title": part_id},
            )
        )
        t += 1
        lines.append(
            format_v3_record(
                {"type": "META", "ticket": t, "id": "META"},
                {"title": part.mpn, "description": part.description, "tags": [part.category], "docType": 2},
            )
        )
        t += 1
        # Symbol body rectangle
        lines.append(
            format_v3_record(
                {"type": "POLY", "ticket": t, "id": "body_rect"},
                {
                    "partId": part_id,
                    "groupId": "",
                    "locked": False,
                    "zIndex": 1,
                    "points": [
                        {"x": bx1, "y": by1},
                        {"x": bx2, "y": by1},
                        {"x": bx2, "y": by2},
                        {"x": bx1, "y": by2},
                        {"x": bx1, "y": by1},
                    ],
                    "closed": True,
                    "strokeColor": "#880000",
                    "fillColor": "#FFF8DC",
                    "strokeWidth": 1,
                    "yAxisDirection": "up",
                },
            )
        )
        t += 1
        for idx, pin in enumerate(part.pins, start=1):
            pid = f"pin_{idx}"
            lines.append(
                format_v3_record(
                    {"type": "PIN", "ticket": t, "id": pid},
                    {
                        "partId": part_id,
                        "groupId": "",
                        "locked": False,
                        "zIndex": idx + 2,
                        "display": True,
                        "x": pin.rel_x,
                        "y": pin.rel_y,
                        "length": pin.length,
                        "rotation": pin.rotation,
                        "color": None,
                        "pinShape": "NONE",
                        "yAxisDirection": "up",
                    },
                )
            )
            t += 1
            for ak, av in (("Pin Name", pin.name), ("Pin Number", pin.number), ("Pin Type", pin.elec_type)):
                lines.append(
                    format_v3_record(
                        {"type": "ATTR", "ticket": t, "id": f"{pid}_{ak.replace(' ', '_')}"},
                        {
                            "partId": part_id,
                            "parentId": pid,
                            "key": ak,
                            "value": av,
                            "keyVisible": False,
                            "valueVisible": True,
                            "version": "2.0",
                            "yAxisDirection": "up",
                        },
                    )
                )
                t += 1

        # 2. FOOTPRINT block
        ft = 1
        lines.append(
            format_v3_record(
                {"type": "DOCHEAD", "ticket": ft},
                {
                    "docType": "FOOTPRINT",
                    "client": client_id,
                    "uuid": fp_uuid,
                    "updateTime": now_ms,
                    "version": str(now_ms),
                    "editVersion": "4.1.128",
                    "user": user_obj,
                },
            )
        )
        ft += 1
        lines.append(
            format_v3_record(
                {"type": "META", "ticket": ft, "id": "META"},
                {"title": f"{part.package}_{part.mpn}", "description": part.package, "docType": 4},
            )
        )
        ft += 1
        for pidx, pad in enumerate(part.pads, start=1):
            hole_obj = (
                {"holeType": "ROUND", "width": pad.hole_dia_mil, "height": pad.hole_dia_mil}
                if pad.hole_dia_mil > 0
                else None
            )
            lines.append(
                format_v3_record(
                    {"type": "PAD", "ticket": ft, "id": f"e{pidx}"},
                    {
                        "groupId": 0,
                        "netName": "",
                        "layerId": pad.layer_id,
                        "num": pad.num,
                        "centerX": pad.rel_x_mil,
                        "centerY": pad.rel_y_mil,
                        "padAngle": 0,
                        "hole": hole_obj,
                        "defaultPad": {
                            "padType": "RECT" if pad.hole_dia_mil == 0 else "ELLIPSE",
                            "width": pad.width_mil,
                            "height": pad.height_mil,
                        },
                    },
                )
            )
            ft += 1

        # 3. DEVICE block
        lines.append(
            format_v3_record(
                {"type": "DOCHEAD", "ticket": 1},
                {
                    "docType": "DEVICE",
                    "client": client_id,
                    "uuid": dev_uuid,
                    "updateTime": now_ms,
                    "version": str(now_ms),
                    "editVersion": "4.1.128",
                    "user": user_obj,
                },
            )
        )
        lines.append(
            format_v3_record(
                {"type": "META", "ticket": 2, "id": "META"},
                {
                    "title": part.mpn,
                    "symbol": sym_uuid,
                    "footprint": fp_uuid,
                    "supplierPart": part.lcsc_code,
                    "manufacturerPart": part.mpn,
                },
            )
        )

    return lines


def part_uuids(part: VerifiedPart) -> tuple[str, str, str]:
    return (
        _stable_uuid(f"SYM:{part.lcsc_code}"),
        _stable_uuid(f"FP:{part.lcsc_code}"),
        _stable_uuid(f"DEV:{part.lcsc_code}"),
    )


def layout_and_compile_schematic(
    netlist: NetlistIR,
    spacing_x: float = 240.0,
    spacing_y: float = 170.0,
) -> CompiledSchematic:
    """Partition components by functional block, assign non-overlapping grid coordinates, and emit `.esch2`."""
    # Ensure deterministic Unique IDs (preserving ECO-locked IDs)
    used_uids = {c.unique_id for c in netlist.components.values() if c.unique_id}
    uid_counter = 1
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        if not comp.unique_id:
            while f"gge{uid_counter}" in used_uids:
                uid_counter += 1
            comp.unique_id = f"gge{uid_counter}"
            used_uids.add(comp.unique_id)

    # Group components into functional blocks
    block_titles: dict[str, str] = {b.block_id: b.title for b in netlist.spec.blocks}
    groups: dict[str, list[ComponentInstance]] = {}
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        groups.setdefault(comp.block_id or "CORE", []).append(comp)

    block_order = sorted(
        groups.keys(),
        key=lambda bid: (
            0 if "POWER" in bid.upper() else (1 if "CORE" in bid.upper() or "MCU" in bid.upper() else 2),
            bid,
        ),
    )

    block_frames: list[dict[str, Any]] = []
    block_cols = 2
    block_origin_x = 180.0
    block_origin_y = 950.0

    for b_idx, bid in enumerate(block_order):
        comps = sorted(
            groups[bid],
            key=lambda c: (0 if c.part.category == "U" else (1 if c.part.category in ("J", "SW") else 2), c.designator),
        )
        b_col = b_idx % block_cols
        b_row = b_idx // block_cols

        cols_in_block = 2 if len(comps) <= 6 else 3
        rows_in_block = max(1, (len(comps) + cols_in_block - 1) // cols_in_block)
        box_w = cols_in_block * spacing_x + 120.0
        box_h = rows_in_block * spacing_y + 120.0

        bx0 = block_origin_x + b_col * (3 * spacing_x + 180.0)
        by_top = block_origin_y - b_row * (box_h + 110.0)
        by0 = by_top - box_h

        for c_idx, comp in enumerate(comps):
            if comp.locked_in_eco and (comp.sch_x != 0.0 or comp.sch_y != 0.0):
                continue
            cc = c_idx % cols_in_block
            cr = c_idx // cols_in_block
            comp.sch_x = round(bx0 + 110.0 + cc * spacing_x, 1)
            comp.sch_y = round(by_top - 100.0 - cr * spacing_y, 1)
            comp.sch_rotation = 0.0

        block_frames.append(
            {
                "block_id": bid,
                "title": block_titles.get(bid, f"功能模块: {bid}"),
                "x0": bx0,
                "y0": by0,
                "x1": bx0 + box_w,
                "y1": by_top,
            }
        )

    # Map (designator, pin_number) -> net_name
    pin_to_net: dict[tuple[str, str], str] = {}
    for net_name, refs in netlist.nets.items():
        for ref in refs:
            pin_to_net[(ref.designator, ref.pin_number)] = net_name

    # Build V3 records
    parts_used = [c.part for c in netlist.components.values()]
    esch_lines = emit_embedded_library_blocks(parts_used, for_pcb=False)

    ticket = 10
    body: list[str] = []
    body.append(
        format_v3_record(
            {"type": "CANVAS", "ticket": ticket, "id": "CANVAS"},
            {"originX": 0, "originY": 0, "yAxisDirection": "up"},
        )
    )
    ticket += 1

    # Emit partition frame rectangles & block titles
    for f_idx, frame in enumerate(block_frames, start=1):
        body.append(
            format_v3_record(
                {"type": "POLY", "ticket": ticket, "id": f"frame_{f_idx}"},
                {
                    "groupId": "",
                    "locked": False,
                    "zIndex": 2,
                    "points": [
                        {"x": frame["x0"], "y": frame["y0"]},
                        {"x": frame["x1"], "y": frame["y0"]},
                        {"x": frame["x1"], "y": frame["y1"]},
                        {"x": frame["x0"], "y": frame["y1"]},
                        {"x": frame["x0"], "y": frame["y0"]},
                    ],
                    "closed": True,
                    "strokeColor": "#4A90E2",
                    "strokeWidth": 1,
                    "yAxisDirection": "up",
                },
            )
        )
        ticket += 1
        body.append(
            format_v3_record(
                {"type": "TEXT", "ticket": ticket, "id": f"frame_title_{f_idx}"},
                {
                    "groupId": "",
                    "locked": False,
                    "zIndex": 3,
                    "x": frame["x0"] + 15.0,
                    "y": frame["y1"] - 22.0,
                    "rotation": 0,
                    "value": frame["title"],
                    "fontSize": 18,
                    "fontWeight": True,
                    "align": "LEFT_BOTTOM",
                    "version": "2.0",
                    "yAxisDirection": "up",
                },
            )
        )
        ticket += 1

    pin_endpoints: dict[tuple[str, str], tuple[float, float]] = {}
    stub_endpoints: dict[tuple[str, str], tuple[float, float]] = {}
    wire_segments: list[tuple[float, float, float, float, str]] = []
    net_labels: list[dict[str, Any]] = []

    # Emit placed components + orthogonal outward stubs + netlabels
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        sym_uuid, fp_uuid, dev_uuid = part_uuids(comp.part)
        cid = f"comp_{des}"
        part_id = f"{comp.part.mpn}.1"
        body.append(
            format_v3_record(
                {"type": "COMPONENT", "ticket": ticket, "id": cid},
                {
                    "locked": False,
                    "zIndex": 20,
                    "partId": part_id,
                    "groupId": "",
                    "x": comp.sch_x,
                    "y": comp.sch_y,
                    "rotation": comp.sch_rotation,
                    "isMirror": False,
                    "attrs": {},
                    "yAxisDirection": "up",
                },
            )
        )
        ticket += 1

        attrs = [
            ("Symbol", sym_uuid, False),
            ("Footprint", fp_uuid, False),
            ("Device", dev_uuid, False),
            ("Designator", comp.designator, True),
            ("Value", comp.effective_value(), True),
            ("Supplier Part", comp.part.lcsc_code, False),
            ("Manufacturer Part", comp.part.mpn, False),
            ("Unique ID", comp.unique_id, False),
            ("Convert to PCB", "yes", False),
            ("Add into BOM", "yes", False),
        ]
        for ak, av, vis in attrs:
            body.append(
                format_v3_record(
                    {"type": "ATTR", "ticket": ticket, "id": f"{cid}_{ak.replace(' ', '_')}"},
                    {
                        "parentId": cid,
                        "key": ak,
                        "value": av,
                        "keyVisible": False,
                        "valueVisible": vis,
                        "x": comp.sch_x - 20.0,
                        "y": comp.sch_y + (28.0 if ak == "Designator" else -32.0),
                        "rotation": 0,
                        "align": "LEFT_BOTTOM",
                        "version": "2.0",
                        "yAxisDirection": "up",
                    },
                )
            )
            ticket += 1

        for pin in comp.part.pins:
            px, py = transform_sch_point(pin.rel_x, pin.rel_y, comp.sch_x, comp.sch_y, comp.sch_rotation, False)
            pin_endpoints[(des, pin.number)] = (px, py)
            net_name = pin_to_net.get((des, pin.number))
            if not net_name:
                continue

            dx = -30.0 if pin.side == "LEFT" else 30.0
            sx, sy = round(px + dx, 3), py
            stub_endpoints[(des, pin.number)] = (sx, sy)

            wid = f"w_{des}_{pin.number}"
            body.append(
                format_v3_record(
                    {"type": "WIRE", "ticket": ticket, "id": wid},
                    {"groupId": "", "locked": False, "zIndex": 30},
                )
            )
            ticket += 1
            body.append(
                format_v3_record(
                    {"type": "LINE", "ticket": ticket, "id": f"l_{des}_{pin.number}"},
                    {
                        "lineGroup": wid,
                        "startX": px,
                        "startY": py,
                        "endX": sx,
                        "endY": sy,
                        "strokeColor": "#008800",
                        "strokeWidth": 1,
                        "yAxisDirection": "up",
                    },
                )
            )
            ticket += 1
            wire_segments.append((px, py, sx, sy, net_name))

            lbl_id = f"nl_{des}_{pin.number}"
            body.append(
                format_v3_record(
                    {"type": "NETLABEL", "ticket": ticket, "id": lbl_id},
                    {"net": net_name, "x": sx, "y": sy, "rotation": 0},
                )
            )
            ticket += 1
            net_labels.append({"id": lbl_id, "net": net_name, "x": sx, "y": sy, "pin": f"{des}.{pin.number}"})

    # Connect nearby 2-pin intra-block signal nets with orthogonal Manhattan L-wires for visual clarity
    for net_name, refs in netlist.nets.items():
        if len(refs) == 2 and net_name.upper() not in ("GND", "VCC", "3V3", "5V", "VBUS", "VBAT"):
            r1, r2 = refs[0], refs[1]
            c1, c2 = netlist.components[r1.designator], netlist.components[r2.designator]
            if c1.block_id == c2.block_id and abs(c1.sch_y - c2.sch_y) <= spacing_y + 10:
                p1 = stub_endpoints.get((r1.designator, r1.pin_number))
                p2 = stub_endpoints.get((r2.designator, r2.pin_number))
                if p1 and p2 and abs(p1[0] - p2[0]) <= spacing_x * 1.3:
                    mid_x = round((p1[0] + p2[0]) * 0.5, 1)
                    segs = [(p1[0], p1[1], mid_x, p1[1]), (mid_x, p1[1], mid_x, p2[1]), (mid_x, p2[1], p2[0], p2[1])]
                    wid = f"w_bus_{net_name}"
                    body.append(
                        format_v3_record(
                            {"type": "WIRE", "ticket": ticket, "id": wid},
                            {"groupId": "", "locked": False, "zIndex": 28},
                        )
                    )
                    ticket += 1
                    for s_idx, (x1, y1, x2, y2) in enumerate(segs):
                        if x1 == x2 and y1 == y2:
                            continue
                        body.append(
                            format_v3_record(
                                {"type": "LINE", "ticket": ticket, "id": f"lb_{net_name}_{s_idx}"},
                                {
                                    "lineGroup": wid,
                                    "startX": x1,
                                    "startY": y1,
                                    "endX": x2,
                                    "endY": y2,
                                    "strokeColor": "#008800",
                                    "strokeWidth": 1,
                                    "yAxisDirection": "up",
                                },
                            )
                        )
                        ticket += 1
                        wire_segments.append((x1, y1, x2, y2, net_name))

    esch_lines.extend(f"@@SCH_BODY@@{ln}" for ln in body)
    return CompiledSchematic(
        esch_lines=esch_lines,
        pin_endpoints=pin_endpoints,
        wire_segments=wire_segments,
        net_labels=net_labels,
        block_frames=block_frames,
    )


def render_schematic_svg(netlist: NetlistIR, compiled: CompiledSchematic) -> str:
    """Render an interactive vector SVG preview of the partitioned schematic for Web Studio & reports."""
    all_x = [f["x0"] for f in compiled.block_frames] + [f["x1"] for f in compiled.block_frames] + [100.0, 900.0]
    all_y = [f["y0"] for f in compiled.block_frames] + [f["y1"] for f in compiled.block_frames] + [100.0, 700.0]
    min_x, max_x = min(all_x) - 60.0, max(all_x) + 60.0
    min_y, max_y = min(all_y) - 60.0, max(all_y) + 60.0
    width = max(400.0, max_x - min_x)
    height = max(300.0, max_y - min_y)

    def sy(y: float) -> float:
        return round(max_y - y, 2)

    def sx(x: float) -> float:
        return round(x - min_x, 2)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height:.0f}" style="background:#fffdf7;font-family:Segoe UI,Microsoft YaHei,sans-serif">',
    ]
    for f in compiled.block_frames:
        fx, fy = sx(f["x0"]), sy(f["y1"])
        fw, fh = f["x1"] - f["x0"], f["y1"] - f["y0"]
        out.append(
            f'<rect x="{fx}" y="{fy}" width="{fw}" height="{fh}" fill="none" stroke="#4a90e2" stroke-dasharray="6,4" rx="6"/>'
        )
        out.append(
            f'<text x="{fx + 10}" y="{fy + 20}" fill="#1f4e78" font-size="14" font-weight="bold">{html.escape(str(f["title"]))}</text>'
        )

    for x1, y1, x2, y2, _ in compiled.wire_segments:
        out.append(
            f'<line x1="{sx(x1)}" y1="{sy(y1)}" x2="{sx(x2)}" y2="{sy(y2)}" stroke="#008800" stroke-width="1.8"/>'
        )

    for des in sorted(netlist.components):
        c = netlist.components[des]
        bx1, by1, bx2, by2 = c.part.symbol_bbox
        rx = sx(c.sch_x + bx1)
        ry = sy(c.sch_y + by2)
        rw, rh = bx2 - bx1, by2 - by1
        out.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" fill="#fff8dc" stroke="#880000" stroke-width="1.5" rx="3"/>')
        out.append(
            f'<text x="{sx(c.sch_x)}" y="{ry - 5}" text-anchor="middle" fill="#880000" font-size="11" font-weight="bold">{html.escape(c.designator)} ({html.escape(c.effective_value())})</text>'
        )

    for nl in compiled.net_labels:
        out.append(
            f'<text x="{sx(nl["x"])}" y="{sy(nl["y"]) - 3}" text-anchor="middle" fill="#0044aa" font-size="9">{html.escape(str(nl["net"]))}</text>'
        )

    out.append("</svg>")
    return "\n".join(out)
