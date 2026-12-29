"""Full V3 log-document codec for EasyEDA Pro `.eprj3` folder-based projects.

Supports:
1. Reading and parsing authentic `.eprj3` projects (V4.1.x+):
   - Multi-block `DOCHEAD` streams (`SYMBOL`, `FOOTPRINT`, `DEVICE`, `SCH_PAGE`, `PCB`);
   - Eventual consistency resolution (`(type, id)` keeps max `ticket`, `""` payload = deleted);
   - Exact schematic pin endpoint coordinate calculation (10 mil units, rotation + mirror);
   - Exact PCB footprint courtyard & pad center coordinate calculation (mil units, rotation + layer).
2. Writing complete, self-contained `.eprj3` projects (`*.eprj3`, `sch/**/*.esch2`, `pcb/*.epcb2`)
   with embedded `SYMBOL`, `FOOTPRINT`, `DEVICE`, `SCH_PAGE`, and `PCB` blocks.
"""

from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def new_uuid32() -> str:
    return uuid.uuid4().hex


def format_v3_record(meta: dict[str, Any], payload: Any) -> str:
    """Format a single EasyEDA Pro V3 log record line: `{meta}||{payload}|`."""
    meta_json = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"{meta_json}||{payload_json}|"


def parse_v3_stream(text: str, source_name: str = "<stream>") -> tuple[list[dict[str, Any]], list[str]]:
    """Parse raw `.esch2` or `.epcb2` text into `DOCHEAD`-delimited document blocks.

    Applies V3 eventual consistency within each document block:
    - Records with identical `(type, id)` keep the one with the larger `ticket`.
    - Records whose payload is `""` (empty string) represent deleted records.
    """
    blocks: list[dict[str, Any]] = []
    errors: list[str] = []
    current_block: dict[str, Any] | None = None

    for line_no, raw in enumerate(text.splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        if s.endswith("|"):
            s = s[:-1]
        if "||" not in s:
            errors.append(f"{source_name}:{line_no}: missing '||' delimiter")
            continue
        meta_s, payload_s = s.split("||", 1)
        try:
            meta = json.loads(meta_s)
            payload = json.loads(payload_s)
        except json.JSONDecodeError as exc:
            errors.append(f"{source_name}:{line_no}: JSON decode error: {exc}")
            continue

        rec_type = str(meta.get("type", ""))
        if rec_type == "DOCHEAD":
            current_block = {
                "dochead_meta": meta,
                "dochead": payload if isinstance(payload, dict) else {},
                "raw_records": [],
            }
            blocks.append(current_block)
        else:
            if current_block is None:
                current_block = {
                    "dochead_meta": {"type": "DOCHEAD", "ticket": 1},
                    "dochead": {"docType": "UNKNOWN"},
                    "raw_records": [],
                }
                blocks.append(current_block)
            current_block["raw_records"].append({"meta": meta, "payload": payload})

    # Resolve eventual consistency per block
    for blk in blocks:
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        ordered_keys: list[tuple[str, str]] = []
        anon_records: list[dict[str, Any]] = []
        for idx, rec in enumerate(blk["raw_records"]):
            m = rec["meta"]
            rtype = str(m.get("type", ""))
            rid = m.get("id")
            if rid is None:
                anon_records.append(rec)
                continue
            key = (rtype, str(rid))
            ticket = int(m.get("ticket", idx))
            existing = by_key.get(key)
            if existing is None:
                ordered_keys.append(key)
                by_key[key] = {"ticket": ticket, "rec": rec}
            elif ticket >= existing["ticket"]:
                by_key[key] = {"ticket": ticket, "rec": rec}

        active: list[dict[str, Any]] = []
        for key in ordered_keys:
            winner = by_key[key]["rec"]
            if winner["payload"] == "":
                continue
            active.append(winner)
        active.extend(r for r in anon_records if r["payload"] != "")
        blk["records"] = active

    return blocks, errors


@dataclass
class SymbolPinDef:
    pin_id: str
    pin_number: str
    pin_name: str
    pin_type: str
    x: float
    y: float
    length: float
    rotation: float


@dataclass
class SymbolDef:
    uuid: str
    part_id: str
    title: str
    bbox: tuple[float, float, float, float]
    pins: list[SymbolPinDef] = field(default_factory=list)


@dataclass
class FootprintPadDef:
    pad_id: str
    num: str
    center_x: float
    center_y: float
    width: float
    height: float
    layer_id: int
    hole_dia: float = 0.0


@dataclass
class FootprintDef:
    uuid: str
    title: str
    bbox: tuple[float, float, float, float]
    pads: list[FootprintPadDef] = field(default_factory=list)


@dataclass
class PlacedSchComponent:
    comp_id: str
    unique_id: str
    designator: str
    value: str
    part_id: str
    symbol_uuid: str
    footprint_uuid: str
    device_uuid: str
    lcsc_code: str
    x: float
    y: float
    rotation: float = 0.0
    is_mirror: bool = False


@dataclass
class PlacedPcbComponent:
    comp_id: str
    unique_id: str
    designator: str
    footprint_uuid: str
    device_uuid: str
    layer_id: int
    x: float
    y: float
    angle: float = 0.0
    pad_nets: dict[str, str] = field(default_factory=dict)


@dataclass
class PcbTrackRecord:
    track_id: str
    net_name: str
    layer_id: int
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    width: float


@dataclass
class PcbViaRecord:
    via_id: str
    net_name: str
    x: float
    y: float
    outer_dia: float = 24.0
    hole_dia: float = 12.0


@dataclass
class Eprj3ProjectModel:
    """Parsed representation of an entire `.eprj3` project folder."""

    project_dir: str
    project_name: str
    project_file: str | None
    schematic_files: list[str] = field(default_factory=list)
    pcb_files: list[str] = field(default_factory=list)
    symbols: dict[str, SymbolDef] = field(default_factory=dict)
    symbols_by_part_id: dict[str, SymbolDef] = field(default_factory=dict)
    footprints: dict[str, FootprintDef] = field(default_factory=dict)
    sch_components: list[PlacedSchComponent] = field(default_factory=list)
    sch_wires: list[tuple[float, float, float, float]] = field(default_factory=list)
    sch_netlabels: list[dict[str, Any]] = field(default_factory=list)
    pcb_components: list[PlacedPcbComponent] = field(default_factory=list)
    pcb_tracks: list[PcbTrackRecord] = field(default_factory=list)
    pcb_vias: list[PcbViaRecord] = field(default_factory=list)
    pcb_outline_lines: list[tuple[float, float, float, float]] = field(default_factory=list)
    pcb_pours: list[dict[str, Any]] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "project_dir": self.project_dir,
            "project_name": self.project_name,
            "project_file": self.project_file,
            "schematic_files": self.schematic_files,
            "pcb_files": self.pcb_files,
            "symbol_count": len(self.symbols),
            "footprint_count": len(self.footprints),
            "sch_component_count": len(self.sch_components),
            "sch_wire_count": len(self.sch_wires),
            "pcb_component_count": len(self.pcb_components),
            "pcb_track_count": len(self.pcb_tracks),
            "pcb_via_count": len(self.pcb_vias),
            "pcb_pour_count": len(self.pcb_pours),
            "nets": self.nets,
            "errors": self.errors,
        }


def transform_sch_point(
    rel_x: float,
    rel_y: float,
    comp_x: float,
    comp_y: float,
    rotation_deg: float = 0.0,
    is_mirror: bool = False,
) -> tuple[float, float]:
    """Transform a symbol-local point `(rel_x, rel_y)` (10 mil units) to schematic page coordinates."""
    px = -rel_x if is_mirror else rel_x
    py = rel_y
    rad = math.radians(rotation_deg % 360.0)
    cos_a = round(math.cos(rad), 6)
    sin_a = round(math.sin(rad), 6)
    wx = comp_x + (px * cos_a - py * sin_a)
    wy = comp_y + (px * sin_a + py * cos_a)
    return (round(wx, 3), round(wy, 3))


def transform_pcb_point(
    rel_x: float,
    rel_y: float,
    comp_x: float,
    comp_y: float,
    angle_deg: float = 0.0,
    layer_id: int = 1,
) -> tuple[float, float]:
    """Transform a footprint-local pad/point `(rel_x, rel_y)` (mil) to PCB coordinates."""
    px = -rel_x if layer_id == 2 else rel_x
    py = rel_y
    rad = math.radians(angle_deg % 360.0)
    cos_a = round(math.cos(rad), 6)
    sin_a = round(math.sin(rad), 6)
    wx = comp_x + (px * cos_a - py * sin_a)
    wy = comp_y + (px * sin_a + py * cos_a)
    return (round(wx, 3), round(wy, 3))


def _parse_symbol_block(blk: dict[str, Any]) -> SymbolDef:
    sym_uuid = str(blk["dochead"].get("uuid", ""))
    part_id = sym_uuid
    title = sym_uuid
    bbox: tuple[float, float, float, float] = (-20.0, -20.0, 20.0, 20.0)
    raw_pins: dict[str, dict[str, Any]] = {}
    pin_attrs: dict[str, dict[str, str]] = {}

    for rec in blk["records"]:
        rtype = str(rec["meta"].get("type", ""))
        rid = str(rec["meta"].get("id", ""))
        p = rec["payload"]
        if not isinstance(p, dict):
            continue
        if rtype == "PART":
            part_id = rid or part_id
            title = str(p.get("title") or part_id)
            raw_bbox = p.get("BBOX")
            if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                bbox = (float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]), float(raw_bbox[3]))
        elif rtype == "META":
            title = str(p.get("title") or title)
        elif rtype == "PIN":
            raw_pins[rid] = p
        elif rtype == "ATTR":
            parent_id = str(p.get("parentId") or "")
            key = str(p.get("key") or "")
            val = str(p.get("value") or "")
            if parent_id and key:
                pin_attrs.setdefault(parent_id, {})[key] = val

    pins: list[SymbolPinDef] = []
    for pid, pp in raw_pins.items():
        attrs = pin_attrs.get(pid, {})
        pins.append(
            SymbolPinDef(
                pin_id=pid,
                pin_number=attrs.get("Pin Number", ""),
                pin_name=attrs.get("Pin Name", ""),
                pin_type=attrs.get("Pin Type", "IO"),
                x=float(pp.get("x") or 0.0),
                y=float(pp.get("y") or 0.0),
                length=float(pp.get("length") or 10.0),
                rotation=float(pp.get("rotation") or 0.0),
            )
        )
    return SymbolDef(uuid=sym_uuid, part_id=part_id, title=title, bbox=bbox, pins=pins)


def _parse_footprint_block(blk: dict[str, Any]) -> FootprintDef:
    fp_uuid = str(blk["dochead"].get("uuid", ""))
    title = fp_uuid
    pads: list[FootprintPadDef] = []
    min_x, min_y, max_x, max_y = 1e9, 1e9, -1e9, -1e9

    for rec in blk["records"]:
        rtype = str(rec["meta"].get("type", ""))
        rid = str(rec["meta"].get("id", ""))
        p = rec["payload"]
        if not isinstance(p, dict):
            continue
        if rtype == "META":
            title = str(p.get("title") or title)
        elif rtype == "PAD":
            cx = float(p.get("centerX") or 0.0)
            cy = float(p.get("centerY") or 0.0)
            dpad = p.get("defaultPad") or {}
            w = float(dpad.get("width") or p.get("width") or 40.0)
            h = float(dpad.get("height") or p.get("height") or 40.0)
            hole = p.get("hole") or {}
            hole_d = float(hole.get("width") or 0.0) if isinstance(hole, dict) else 0.0
            layer_id = int(p.get("layerId") or 1)
            num = str(p.get("num") or "")
            pads.append(
                FootprintPadDef(
                    pad_id=rid,
                    num=num,
                    center_x=cx,
                    center_y=cy,
                    width=w,
                    height=h,
                    layer_id=layer_id,
                    hole_dia=hole_d,
                )
            )
            min_x = min(min_x, cx - w * 0.5 - 15.0)
            min_y = min(min_y, cy - h * 0.5 - 15.0)
            max_x = max(max_x, cx + w * 0.5 + 15.0)
            max_y = max(max_y, cy + h * 0.5 + 15.0)

    if min_x > max_x:
        bbox = (-60.0, -40.0, 60.0, 40.0)
    else:
        bbox = (round(min_x, 2), round(min_y, 2), round(max_x, 2), round(max_y, 2))
    return FootprintDef(uuid=fp_uuid, title=title, bbox=bbox, pads=pads)


def load_eprj3_project(project_path: str | Path) -> Eprj3ProjectModel:
    """Parse an entire `.eprj3` project folder into `Eprj3ProjectModel`."""
    target = Path(project_path).resolve()
    if not target.exists():
        return Eprj3ProjectModel(
            project_dir=str(target),
            project_name=target.stem,
            project_file=None,
            errors=[f"Project path does not exist: {target}"],
        )

    if target.is_file():
        project_file: Path | None = target
        root = target.parent
    else:
        root = target
        candidates = sorted(root.glob("*.eprj3"))
        project_file = candidates[0] if candidates else None

    project_name = root.name
    errors: list[str] = []
    if project_file is None:
        errors.append("Missing .eprj3 index file in project root.")
    else:
        try:
            idx_obj = json.loads(project_file.read_text(encoding="utf-8", errors="replace"))
            project_name = str(idx_obj.get("name") or project_name)
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid JSON in {project_file.name}: {exc}")

    model = Eprj3ProjectModel(
        project_dir=str(root),
        project_name=project_name,
        project_file=str(project_file) if project_file else None,
        errors=errors,
    )
    net_set: set[str] = set()

    # 1. Parse schematics (.esch2)
    sch_root = root / "sch"
    if sch_root.is_dir():
        for esch in sorted(sch_root.rglob("*.esch2")):
            rel = str(esch.relative_to(root)).replace("\\", "/")
            model.schematic_files.append(rel)
            blocks, errs = parse_v3_stream(esch.read_text(encoding="utf-8", errors="replace"), rel)
            model.errors.extend(errs)
            for blk in blocks:
                dtype = str(blk["dochead"].get("docType", ""))
                if dtype == "SYMBOL":
                    sym = _parse_symbol_block(blk)
                    model.symbols[sym.uuid] = sym
                    model.symbols_by_part_id[sym.part_id] = sym
                elif dtype == "FOOTPRINT":
                    fp = _parse_footprint_block(blk)
                    model.footprints[fp.uuid] = fp
                elif dtype == "SCH_PAGE":
                    comp_raw: dict[str, dict[str, Any]] = {}
                    comp_attrs: dict[str, dict[str, str]] = {}
                    for rec in blk["records"]:
                        rtype = str(rec["meta"].get("type", ""))
                        rid = str(rec["meta"].get("id", ""))
                        p = rec["payload"]
                        if not isinstance(p, dict):
                            continue
                        if rtype == "COMPONENT":
                            comp_raw[rid] = p
                        elif rtype == "ATTR":
                            parent_id = str(p.get("parentId") or "")
                            key = str(p.get("key") or "")
                            val = str(p.get("value") or "")
                            if parent_id and key:
                                comp_attrs.setdefault(parent_id, {})[key] = val
                            if key in ("Global Net Name", "Net", "NetName") and val.strip():
                                net_set.add(val.strip())
                        elif rtype == "LINE" and p.get("lineGroup"):
                            model.sch_wires.append(
                                (
                                    float(p.get("startX") or 0.0),
                                    float(p.get("startY") or 0.0),
                                    float(p.get("endX") or 0.0),
                                    float(p.get("endY") or 0.0),
                                )
                            )
                        elif rtype in ("NETLABEL", "PORT"):
                            nname = str(p.get("net") or p.get("name") or p.get("value") or "").strip()
                            if nname:
                                net_set.add(nname)
                                model.sch_netlabels.append(
                                    {
                                        "id": rid,
                                        "net": nname,
                                        "x": float(p.get("x") or 0.0),
                                        "y": float(p.get("y") or 0.0),
                                    }
                                )

                    for cid, cp in comp_raw.items():
                        attrs = dict(comp_attrs.get(cid, {}))
                        inline_attrs = cp.get("attrs")
                        if isinstance(inline_attrs, dict):
                            for k, v in inline_attrs.items():
                                attrs[str(k)] = str(v)
                        des = attrs.get("Designator", "")
                        gnet = attrs.get("Global Net Name") or attrs.get("Name") or ""
                        if not des and gnet and cp.get("partId") == "pid8a0e77bacb214e":
                            net_set.add(gnet)
                            model.sch_netlabels.append(
                                {
                                    "id": cid,
                                    "net": gnet,
                                    "x": float(cp.get("x") or 0.0),
                                    "y": float(cp.get("y") or 0.0),
                                }
                            )
                            continue
                        if not des and "@Project Name" in attrs:
                            # Drawing frame / title block
                            continue
                        model.sch_components.append(
                            PlacedSchComponent(
                                comp_id=cid,
                                unique_id=attrs.get("Unique ID", ""),
                                designator=des,
                                value=attrs.get("Value", ""),
                                part_id=str(cp.get("partId") or ""),
                                symbol_uuid=attrs.get("Symbol", ""),
                                footprint_uuid=attrs.get("Footprint", ""),
                                device_uuid=attrs.get("Device", ""),
                                lcsc_code=attrs.get("Supplier Part", attrs.get("LCSC Part", "")),
                                x=float(cp.get("x") or 0.0),
                                y=float(cp.get("y") or 0.0),
                                rotation=float(cp.get("rotation") or 0.0),
                                is_mirror=bool(cp.get("isMirror", False)),
                            )
                        )

    # 2. Parse PCBs (.epcb2)
    pcb_root = root / "pcb"
    if pcb_root.is_dir():
        for epcb in sorted(pcb_root.rglob("*.epcb2")):
            rel = str(epcb.relative_to(root)).replace("\\", "/")
            model.pcb_files.append(rel)
            blocks, errs = parse_v3_stream(epcb.read_text(encoding="utf-8", errors="replace"), rel)
            model.errors.extend(errs)
            for blk in blocks:
                dtype = str(blk["dochead"].get("docType", ""))
                if dtype == "FOOTPRINT":
                    fp = _parse_footprint_block(blk)
                    model.footprints[fp.uuid] = fp
                elif dtype == "PCB":
                    pcb_comp_raw: dict[str, dict[str, Any]] = {}
                    pcb_comp_attrs: dict[str, dict[str, str]] = {}
                    pcb_pad_nets: dict[str, dict[str, str]] = {}
                    for rec in blk["records"]:
                        rtype = str(rec["meta"].get("type", ""))
                        rid = str(rec["meta"].get("id", ""))
                        p = rec["payload"]
                        if not isinstance(p, dict):
                            continue
                        if rtype == "NET":
                            try:
                                parsed_id = json.loads(rid)
                                if isinstance(parsed_id, list) and len(parsed_id) >= 2 and parsed_id[1]:
                                    net_set.add(str(parsed_id[1]))
                            except json.JSONDecodeError:
                                pass
                        elif rtype == "COMPONENT":
                            pcb_comp_raw[rid] = p
                        elif rtype == "ATTR":
                            parent_id = str(p.get("parentId") or "")
                            key = str(p.get("key") or "")
                            val = str(p.get("value") or "")
                            if parent_id and key:
                                pcb_comp_attrs.setdefault(parent_id, {})[key] = val
                        elif rtype == "PAD_NET":
                            try:
                                parsed_id = json.loads(rid)
                                if isinstance(parsed_id, list) and len(parsed_id) >= 3:
                                    comp_ref = str(parsed_id[1])
                                    pad_num = str(parsed_id[2])
                                    pnet = str(p.get("padNet") or "")
                                    pcb_pad_nets.setdefault(comp_ref, {})[pad_num] = pnet
                                    if pnet:
                                        net_set.add(pnet)
                            except json.JSONDecodeError:
                                pass
                        elif rtype == "LINE":
                            lid = int(p.get("layerId") or 1)
                            sx = float(p.get("startX") or 0.0)
                            sy = float(p.get("startY") or 0.0)
                            ex = float(p.get("endX") or 0.0)
                            ey = float(p.get("endY") or 0.0)
                            if lid == 11:
                                model.pcb_outline_lines.append((sx, sy, ex, ey))
                            elif lid in (1, 2):
                                nname = str(p.get("netName") or "")
                                if nname:
                                    net_set.add(nname)
                                model.pcb_tracks.append(
                                    PcbTrackRecord(
                                        track_id=rid,
                                        net_name=nname,
                                        layer_id=lid,
                                        start_x=sx,
                                        start_y=sy,
                                        end_x=ex,
                                        end_y=ey,
                                        width=float(p.get("width") or 10.0),
                                    )
                                )
                        elif rtype == "VIA":
                            nname = str(p.get("netName") or "")
                            if nname:
                                net_set.add(nname)
                            model.pcb_vias.append(
                                PcbViaRecord(
                                    via_id=rid,
                                    net_name=nname,
                                    x=float(p.get("x") or p.get("centerX") or 0.0),
                                    y=float(p.get("y") or p.get("centerY") or 0.0),
                                    outer_dia=float(p.get("diameter") or p.get("outerDiameter") or 24.0),
                                    hole_dia=float(p.get("holeDiameter") or p.get("innerDiameter") or 12.0),
                                )
                            )
                        elif rtype == "POUR":
                            nname = str(p.get("netName") or "")
                            if nname:
                                net_set.add(nname)
                            model.pcb_pours.append(
                                {
                                    "id": rid,
                                    "net_name": nname,
                                    "layer_id": int(p.get("layerId") or 1),
                                    "path": p.get("path"),
                                }
                            )

                    for cid, cp in pcb_comp_raw.items():
                        attrs = dict(pcb_comp_attrs.get(cid, {}))
                        inline = cp.get("attrs")
                        if isinstance(inline, dict):
                            for k, v in inline.items():
                                attrs[str(k)] = str(v)
                        model.pcb_components.append(
                            PlacedPcbComponent(
                                comp_id=cid,
                                unique_id=attrs.get("Unique ID", ""),
                                designator=attrs.get("Designator", ""),
                                footprint_uuid=attrs.get("Footprint", ""),
                                device_uuid=attrs.get("Device", ""),
                                layer_id=int(cp.get("layerId") or 1),
                                x=float(cp.get("x") or 0.0),
                                y=float(cp.get("y") or 0.0),
                                angle=float(cp.get("angle") or 0.0),
                                pad_nets=pcb_pad_nets.get(cid, {}),
                            )
                        )

    model.nets = sorted(net_set)
    return model


def write_eprj3_skeleton(
    project_dir: str | Path,
    project_name: str,
    sch_lines: list[str],
    pcb_lines: list[str],
    board_title: str | None = None,
    schematic_title: str = "MainSchematic",
    sheet_title: str = "P1",
    pcb_title: str = "PCB",
) -> dict[str, str]:
    """Write a complete `.eprj3` directory layout matching EasyEDA Pro V4.1.x specification."""
    root = Path(project_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    board_uuid = new_uuid32()[:16]
    sch_uuid = new_uuid32()
    sheet_uuid = new_uuid32()
    pcb_uuid = new_uuid32()
    user_uuid = new_uuid32()
    client_id = new_uuid32()[:16]
    b_title = board_title or project_name

    config_lines = [
        format_v3_record(
            {"type": "DOCHEAD", "ticket": 1},
            {
                "docType": "BOARD",
                "client": client_id,
                "uuid": board_uuid,
                "updateTime": now_ms,
                "version": str(now_ms),
                "editVersion": "4.1.128",
                "user": {"uuid": user_uuid, "nickname": "wishcraft", "username": "wishcraft", "avatar": ""},
            },
        ),
        format_v3_record({"type": "META", "ticket": 2, "id": "META"}, {"title": b_title, "zIndex": 1}),
        format_v3_record(
            {"type": "DOCHEAD", "ticket": 3},
            {
                "docType": "CONFIG",
                "client": client_id,
                "uuid": "CONFIG",
                "updateTime": now_ms,
                "version": str(now_ms),
                "editVersion": "4.1.128",
                "user": {"uuid": user_uuid, "nickname": "wishcraft", "username": "wishcraft", "avatar": ""},
            },
        ),
        format_v3_record({"type": "META", "ticket": 4, "id": "META"}, {"defaultSheet": sheet_uuid}),
    ]

    eprj3_index = {
        "name": project_name,
        "owner_uuid": user_uuid,
        "creator_uuid": user_uuid,
        "created_at": now_str,
        "updated_at": now_str,
        "modifier_uuid": user_uuid,
        "content": "",
        "archive": False,
        "cbb_project": 0,
        "thumb": "",
        "ticket": 1,
        "g_ticket": 1,
        "boards": [],
        "block_symbol_attrs_groups": {},
        "default_sheet": sheet_uuid,
        "branch_uuid": "",
        "pcb_count": 1,
        "format": "folder",
        "config": "\n".join(config_lines),
        "profile": {
            "boards": {board_uuid: {"uuid": board_uuid, "title": b_title, "zIndex": 1}},
            "schematics": {
                sch_uuid: {
                    "uuid": sch_uuid,
                    "name": schematic_title,
                    "board": board_uuid,
                    "version": str(now_ms),
                    "updateTime": now_ms,
                }
            },
            "sheets": {
                sheet_uuid: {
                    "uuid": sheet_uuid,
                    "title": sheet_title,
                    "schematic_uuid": sch_uuid,
                    "zIndex": 1,
                    "version": str(now_ms),
                    "updateTime": now_ms,
                }
            },
            "pcbs": {
                pcb_uuid: {
                    "uuid": pcb_uuid,
                    "title": pcb_title,
                    "board": board_uuid,
                    "zIndex": 1,
                    "parent_uuid": "",
                    "version": str(now_ms),
                    "updateTime": now_ms,
                }
            },
            "panels": {},
            "blockSymbols": {},
        },
    }

    eprj3_file = root / f"{project_name}.eprj3"
    eprj3_file.write_text(json.dumps(eprj3_index, ensure_ascii=False, indent=2), encoding="utf-8")

    sch_folder = root / "sch" / schematic_title
    sch_folder.mkdir(parents=True, exist_ok=True)
    esch_file = sch_folder / f"{sheet_title}.esch2"
    ecfg_file = sch_folder / f"{schematic_title}.ecfg"

    sheet_dochead = format_v3_record(
        {"type": "DOCHEAD", "ticket": 1},
        {
            "docType": "SCH_PAGE",
            "client": client_id,
            "uuid": sheet_uuid,
            "updateTime": now_ms,
            "version": str(now_ms),
            "editVersion": "4.1.128",
            "user": {"uuid": user_uuid, "nickname": "wishcraft", "username": "wishcraft", "avatar": ""},
        },
    )
    # Place embedded SYMBOL/FOOTPRINT/DEVICE records first, then SCH_PAGE block
    embedded_lines = [ln for ln in sch_lines if not ln.startswith("@@SCH_BODY@@")]
    body_lines = [ln[len("@@SCH_BODY@@") :] for ln in sch_lines if ln.startswith("@@SCH_BODY@@")]
    full_sch_lines = [*embedded_lines, sheet_dochead, *body_lines]
    esch_file.write_text("\n".join(full_sch_lines) + "\n", encoding="utf-8")
    ecfg_file.write_text(json.dumps({"rules": {}, "version": "4.1.128"}, ensure_ascii=False, indent=2), encoding="utf-8")

    pcb_folder = root / "pcb"
    pcb_folder.mkdir(parents=True, exist_ok=True)
    epcb_file = pcb_folder / f"{pcb_title}.epcb2"
    pcb_dochead = format_v3_record(
        {"type": "DOCHEAD", "ticket": 1},
        {
            "docType": "PCB",
            "client": client_id,
            "uuid": pcb_uuid,
            "updateTime": now_ms,
            "version": str(now_ms),
            "editVersion": "4.1.128",
            "user": {"uuid": user_uuid, "nickname": "wishcraft", "username": "wishcraft", "avatar": ""},
        },
    )
    pcb_embedded = [ln for ln in pcb_lines if not ln.startswith("@@PCB_BODY@@")]
    pcb_body = [ln[len("@@PCB_BODY@@") :] for ln in pcb_lines if ln.startswith("@@PCB_BODY@@")]
    full_pcb_lines = [*pcb_embedded, pcb_dochead, *pcb_body]
    epcb_file.write_text("\n".join(full_pcb_lines) + "\n", encoding="utf-8")

    return {
        "project_dir": str(root).replace("\\", "/"),
        "project_file": str(eprj3_file).replace("\\", "/"),
        "schematic_file": str(esch_file).replace("\\", "/"),
        "pcb_file": str(epcb_file).replace("\\", "/"),
    }
