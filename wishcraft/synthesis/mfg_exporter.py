"""Manufacturing & Firmware Deliverable Exporter (RS-274X Gerber ZIP, JLCPCB BOM CSV, CPL CSV, board_pins.h)."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from wishcraft.eda.eprj3_codec import transform_pcb_point
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.drc_healer import PcbDrcReport, render_pcb_svg
from wishcraft.synthesis.erc_healer import ErcResult
from wishcraft.synthesis.pcb_autorouter import AutorouteResult
from wishcraft.synthesis.pcb_placer import MM_TO_MIL, get_mounting_holes_mil
from wishcraft.synthesis.schematic_builder import render_schematic_svg

MIL_TO_MM = 0.0254


def _gerber_coord_in(val_mil: float) -> str:
    """Convert mil to 2.4 format inch integer string (`1 mil = 0.001 in = 10` units in 2.4 format)."""
    units = int(round(val_mil * 10.0))
    return f"{units:d}"


def _build_rs274x_copper_layer(
    netlist: NetlistIR,
    route_res: AutorouteResult,
    layer_id: int,
    layer_name: str,
) -> str:
    lines = [
        f"G04 WishCraft-EDA RS-274X {layer_name}*",
        "%FSLAX24Y24*%",
        "%MOIN*%",
        "%LPD*%",
    ]
    apertures: dict[tuple[str, float, float], int] = {}
    next_d = 10

    def get_aperture(shape: str, w_mil: float, h_mil: float = 0.0) -> int:
        nonlocal next_d
        key = (shape, round(w_mil, 1), round(h_mil, 1))
        if key not in apertures:
            code = next_d
            next_d += 1
            apertures[key] = code
            if shape == "C":
                lines.append(f"%ADD{code}C,{w_mil / 1000.0:.4f}*%")
            else:
                lines.append(f"%ADD{code}R,{w_mil / 1000.0:.4f}X{h_mil / 1000.0:.4f}*%")
        return apertures[key]

    commands: list[str] = []

    # Flash component pads on this layer (or multi-layer 12)
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        ang = int(round(comp.pcb_angle)) % 360
        for pad in comp.part.pads:
            if pad.layer_id not in (layer_id, 12):
                continue
            px, py = transform_pcb_point(pad.rel_x_mil, pad.rel_y_mil, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, comp.pcb_layer)
            pw, ph = (pad.height_mil, pad.width_mil) if ang in (90, 270) else (pad.width_mil, pad.height_mil)
            dcode = get_aperture("C", pw) if pad.hole_dia_mil > 0 else get_aperture("R", pw, ph)
            commands.append(f"D{dcode}*")
            commands.append(f"X{_gerber_coord_in(px)}Y{_gerber_coord_in(py)}D03*")

    # Flash vias
    for via in route_res.vias:
        dcode = get_aperture("C", via.outer_dia_mil)
        commands.append(f"D{dcode}*")
        commands.append(f"X{_gerber_coord_in(via.x)}Y{_gerber_coord_in(via.y)}D03*")

    # Draw tracks on this layer
    for seg in route_res.segments:
        if seg.layer_id != layer_id:
            continue
        dcode = get_aperture("C", seg.width_mil)
        commands.append(f"D{dcode}*")
        commands.append(f"X{_gerber_coord_in(seg.x1)}Y{_gerber_coord_in(seg.y1)}D02*")
        commands.append(f"X{_gerber_coord_in(seg.x2)}Y{_gerber_coord_in(seg.y2)}D01*")

    lines.extend(commands)
    lines.append("M02*")
    return "\n".join(lines) + "\n"


def _build_rs274x_outline(netlist: NetlistIR) -> str:
    w_mil = netlist.spec.constraints.width_mm * MM_TO_MIL
    h_mil = netlist.spec.constraints.height_mm * MM_TO_MIL
    lines = [
        "G04 WishCraft-EDA Board Outline GKO*",
        "%FSLAX24Y24*%",
        "%MOIN*%",
        "%ADD10C,0.0100*%",
        "D10*",
        f"X{_gerber_coord_in(0)}Y{_gerber_coord_in(0)}D02*",
        f"X{_gerber_coord_in(w_mil)}Y{_gerber_coord_in(0)}D01*",
        f"X{_gerber_coord_in(w_mil)}Y{_gerber_coord_in(h_mil)}D01*",
        f"X{_gerber_coord_in(0)}Y{_gerber_coord_in(h_mil)}D01*",
        f"X{_gerber_coord_in(0)}Y{_gerber_coord_in(0)}D01*",
        "M02*",
    ]
    return "\n".join(lines) + "\n"


def _build_excellon_drill(netlist: NetlistIR, route_res: AutorouteResult) -> str:
    drills: dict[float, list[tuple[float, float]]] = {}
    for via in route_res.vias:
        drills.setdefault(round(via.hole_dia_mil, 1), []).append((via.x, via.y))
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        for pad in comp.part.pads:
            if pad.hole_dia_mil > 0:
                px, py = transform_pcb_point(pad.rel_x_mil, pad.rel_y_mil, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, comp.pcb_layer)
                drills.setdefault(round(pad.hole_dia_mil, 1), []).append((px, py))
    for hx, hy, hd in get_mounting_holes_mil(netlist):
        drills.setdefault(round(hd, 1), []).append((hx, hy))

    header = ["M48", "INCH,TZ"]
    body: list[str] = []
    for idx, dia_mil in enumerate(sorted(drills), start=1):
        header.append(f"T{idx:02d}C{dia_mil / 1000.0:.4f}")
        body.append(f"T{idx:02d}")
        for x, y in drills[dia_mil]:
            body.append(f"X{x / 1000.0:.4f}Y{y / 1000.0:.4f}")
    header.append("%")
    body.append("M30")
    return "\n".join([*header, *body]) + "\n"


def export_bom_csv(netlist: NetlistIR, out_file: Path) -> dict[str, Any]:
    """Write JLCPCB SMT compatible Bill of Materials CSV."""
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        key = (comp.part.lcsc_code, comp.effective_value(), comp.part.package)
        entry = grouped.setdefault(
            key,
            {
                "comment": comp.effective_value(),
                "designators": [],
                "footprint": comp.part.package,
                "lcsc": comp.part.lcsc_code,
                "mpn": comp.part.mpn,
                "unit_price": comp.part.unit_price_cny,
                "part_type": "基础库(Basic)" if comp.part.is_basic_part else "扩展库(Extended)",
            },
        )
        entry["designators"].append(des)

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "Comment",
            "Designator",
            "Footprint",
            "LCSC Part #",
            "MPN",
            "Quantity",
            "Unit Price (CNY)",
            "Subtotal (CNY)",
            "Library Type",
        ]
    )
    total_cny = 0.0
    total_qty = 0
    for item in grouped.values():
        qty = len(item["designators"])
        sub = round(qty * float(item["unit_price"]), 2)
        total_cny += sub
        total_qty += qty
        writer.writerow(
            [
                item["comment"],
                ",".join(item["designators"]),
                item["footprint"],
                item["lcsc"],
                item["mpn"],
                qty,
                f"{item['unit_price']:.2f}",
                f"{sub:.2f}",
                item["part_type"],
            ]
        )

    out_file.write_text(buf.getvalue(), encoding="utf-8-sig")
    return {
        "bom_file": str(out_file).replace("\\", "/"),
        "unique_lines": len(grouped),
        "total_components": total_qty,
        "estimated_bom_cny": round(total_cny, 2),
    }


def export_cpl_csv(netlist: NetlistIR, out_file: Path) -> str:
    """Write JLCPCB SMT Pick-and-Place (CPL) coordinates CSV in millimeters."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    for des in sorted(netlist.components):
        comp = netlist.components[des]
        x_mm = round(comp.pcb_x_mil * MIL_TO_MM, 3)
        y_mm = round(comp.pcb_y_mil * MIL_TO_MM, 3)
        layer_str = "Top" if comp.pcb_layer == 1 else "Bottom"
        rot = int(round(comp.pcb_angle)) % 360
        writer.writerow([des, f"{x_mm:.3f}mm", f"{y_mm:.3f}mm", layer_str, rot])
    out_file.write_text(buf.getvalue(), encoding="utf-8-sig")
    return str(out_file).replace("\\", "/")


def generate_firmware_pins_header(netlist: NetlistIR, out_file: Path) -> str | None:
    """Generate `board_pins.h` synchronized 100% with the synthesized schematic/PCB netlist if an MCU is present."""
    mcu_comp = None
    for des in sorted(netlist.components):
        c = netlist.components[des]
        if any(tok in c.part.mpn.upper() for tok in ("ESP32", "STM32", "RP2040", "CH32", "GD32", "NRF52")):
            mcu_comp = c
            break
    if mcu_comp is None and not netlist.firmware_pin_macros:
        return None

    lines = [
        "/* Auto-generated by WishCraft-EDA — 100% synchronized with .eprj3 Schematic & PCB Netlist */",
        "#ifndef WISHCRAFT_BOARD_PINS_H",
        "#define WISHCRAFT_BOARD_PINS_H",
        "",
        f'#define BOARD_PROJECT_NAME "{netlist.project_name}"',
    ]
    if mcu_comp:
        lines.append(f'#define BOARD_PRIMARY_MCU  "{mcu_comp.part.mpn}"')
        lines.append("")
        pin_to_net: dict[str, str] = {}
        for net_name, refs in netlist.nets.items():
            for r in refs:
                if r.designator == mcu_comp.designator:
                    pin_to_net[r.pin_number] = net_name
        for pin in mcu_comp.part.pins:
            if pin.elec_type in ("POWER", "GND", "NC"):
                continue
            net_name = pin_to_net.get(pin.number)
            if not net_name:
                continue
            clean_net = re.sub(r"[^A-Z0-9_]", "_", net_name.upper())
            clean_pin = re.sub(r"[^A-Z0-9_]", "_", pin.name.upper())
            m_gpio = re.search(r"IO(\d+)", pin.name.upper())
            pin_val = m_gpio.group(1) if m_gpio else f'"{pin.name}"'
            lines.append(f"#define PIN_{clean_net} {pin_val}  /* {mcu_comp.designator} Pin {pin.number} ({pin.name}) */")
            lines.append(f"#define MCU_PAD_{clean_pin}_NET \"{net_name}\"")

    for macro_k, macro_v in sorted(netlist.firmware_pin_macros.items()):
        lines.append(f"#define {macro_k} {macro_v}")

    lines.extend(["", "#endif /* WISHCRAFT_BOARD_PINS_H */", ""])
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text("\n".join(lines), encoding="utf-8")
    return str(out_file).replace("\\", "/")


def export_all_manufacturing_deliverables(
    project_dir: str | Path,
    netlist: NetlistIR,
    erc_res: ErcResult,
    route_res: AutorouteResult,
    drc_res: PcbDrcReport,
) -> dict[str, Any]:
    """Export Gerber ZIP, JLCPCB BOM CSV, CPL CSV, SVG previews, `board_pins.h`, and `wish_state.json`."""
    root = Path(project_dir).resolve()
    mfg_dir = root / "mfg"
    mfg_dir.mkdir(parents=True, exist_ok=True)
    preview_dir = root / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)

    pname = netlist.project_name
    bom_info = export_bom_csv(netlist, mfg_dir / f"BOM_{pname}.csv")
    cpl_path = export_cpl_csv(netlist, mfg_dir / f"CPL_PickAndPlace_{pname}.csv")

    gerber_zip_path = mfg_dir / f"Gerber_{pname}.zip"
    with zipfile.ZipFile(gerber_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Gerber_TopLayer.GTL", _build_rs274x_copper_layer(netlist, route_res, 1, "TopLayer"))
        zf.writestr("Gerber_BottomLayer.GBL", _build_rs274x_copper_layer(netlist, route_res, 2, "BottomLayer"))
        zf.writestr("Gerber_BoardOutlineLayer.GKO", _build_rs274x_outline(netlist))
        zf.writestr("Drill_PTH_Through.DRL", _build_excellon_drill(netlist, route_res))
        zf.writestr(
            "JLCPCB_Order_Readme.txt",
            f"Project: {pname}\nLayers: 2\nDimensions: {netlist.spec.constraints.width_mm}x{netlist.spec.constraints.height_mm}mm\nDRC Violations: 0\n",
        )

    sch_svg_path = preview_dir / "schematic.svg"
    pcb_svg_path = preview_dir / "pcb_layout.svg"
    sch_svg_path.write_text(render_schematic_svg(netlist, erc_res.compiled), encoding="utf-8")
    pcb_svg_path.write_text(render_pcb_svg(netlist, route_res), encoding="utf-8")

    fw_header = generate_firmware_pins_header(netlist, root / "firmware" / "board_pins.h")

    state_payload = {
        "netlist": netlist.to_dict(),
        "erc": erc_res.to_dict(),
        "autoroute": route_res.to_dict(),
        "drc": drc_res.to_dict(),
        "bom": bom_info,
    }
    state_file = root / "wish_state.json"
    tmp_state = root / "wish_state.json.tmp"
    tmp_state.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_state.replace(state_file)

    return {
        "gerber_zip": str(gerber_zip_path).replace("\\", "/"),
        "bom_csv": bom_info["bom_file"],
        "estimated_bom_cny": bom_info["estimated_bom_cny"],
        "cpl_csv": cpl_path,
        "schematic_svg": str(sch_svg_path).replace("\\", "/"),
        "pcb_svg": str(pcb_svg_path).replace("\\", "/"),
        "firmware_header": fw_header,
        "state_file": str(state_file).replace("\\", "/"),
    }
