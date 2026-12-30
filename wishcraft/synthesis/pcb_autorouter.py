"""Self-Developed Dual-Layer 45-Degree Octilinear PCB Autorouter (Skill 06 Core Engine).

Key Algorithms (Zero Official/External Autorouter Dependency):
1. 8-Directional Octilinear A* Search (0/45/90/135/180/225/270/315 deg) with Octile Heuristic.
2. Explicit Bend Penalty (0 for straight, small for 45 deg chamfer, high for 90 deg, forbids <90 deg acute acid traps).
3. Exact Continuous Spatial-Hash Clearance Check (segment-to-segment, segment-to-pad-AABB, segment-to-via)
   eliminating diagonal corner-clipping.
4. Post-Routing Octilinear Dogleg Visibility Smoother + Whole-Net Topological Deduplicator
   (eliminates stair-steps, micro-jogs, and 180-deg backtracking stubs).
5. Negotiated-Congestion Rip-up & Reroute (PathFinder) + Sparse Low-Inductance GND Via Stitching.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any

from wishcraft.eda.eprj3_codec import transform_pcb_point
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.pcb_placer import MM_TO_MIL, get_mounting_holes_mil, rotated_bbox

SQRT2 = math.sqrt(2.0)

# 8 Octilinear directions indexed 0..7 in counter-clockwise 45-degree increments
OCT_DIRS: tuple[tuple[int, int, float], ...] = (
    (1, 0, 1.0),     # 0: 0 deg (E)
    (1, 1, SQRT2),   # 1: 45 deg (NE)
    (0, 1, 1.0),     # 2: 90 deg (N)
    (-1, 1, SQRT2),  # 3: 135 deg (NW)
    (-1, 0, 1.0),    # 4: 180 deg (W)
    (-1, -1, SQRT2), # 5: 225 deg (SW)
    (0, -1, 1.0),    # 6: 270 deg (S)
    (1, -1, SQRT2),  # 7: 315 deg (SE)
)


@dataclass
class RoutedSegment:
    net_name: str
    layer_id: int  # 1=Top, 2=Bottom
    x1: float
    y1: float
    x2: float
    y2: float
    width_mil: float

    def length_mil(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)

    def is_diagonal_45(self) -> bool:
        dx = abs(self.x2 - self.x1)
        dy = abs(self.y2 - self.y1)
        return dx > 1.0 and dy > 1.0 and abs(dx - dy) <= 1.5


@dataclass
class RoutedVia:
    net_name: str
    x: float
    y: float
    outer_dia_mil: float = 20.0
    hole_dia_mil: float = 12.0


@dataclass
class AutorouteResult:
    ok: bool
    routed_nets: list[str] = field(default_factory=list)
    unrouted_nets: list[str] = field(default_factory=list)
    segments: list[RoutedSegment] = field(default_factory=list)
    vias: list[RoutedVia] = field(default_factory=list)
    gnd_pour_layers: list[int] = field(default_factory=lambda: [1, 2])
    iterations_used: int = 1
    total_length_mil: float = 0.0
    diagonal_segment_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        top_cnt = sum(1 for s in self.segments if s.layer_id == 1)
        bot_cnt = sum(1 for s in self.segments if s.layer_id == 2)
        return {
            "ok": self.ok,
            "algorithm": "octilinear_45deg_negotiated_congestion_astar",
            "routed_net_count": len(self.routed_nets),
            "unrouted_nets": self.unrouted_nets,
            "track_segment_count": len(self.segments),
            "top_layer_segments": top_cnt,
            "bottom_layer_segments": bot_cnt,
            "diagonal_45deg_segments": self.diagonal_segment_count,
            "via_count": len(self.vias),
            "total_wirelength_mil": round(self.total_length_mil, 1),
            "gnd_pour_layers": self.gnd_pour_layers,
            "iterations_used": self.iterations_used,
        }


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(ax: float, ay: float, bx: float, by: float, px: float, py: float) -> bool:
    return (
        min(ax, bx) - 1e-7 <= px <= max(ax, bx) + 1e-7
        and min(ay, by) - 1e-7 <= py <= max(ay, by) + 1e-7
    )


def segments_intersect(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> bool:
    o1 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    o2 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    o3 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    o4 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    if (o1 * o2 < 0.0) and (o3 * o4 < 0.0):
        return True
    if abs(o1) <= 1e-7 and _on_segment(ax1, ay1, ax2, ay2, bx1, by1):
        return True
    if abs(o2) <= 1e-7 and _on_segment(ax1, ay1, ax2, ay2, bx2, by2):
        return True
    if abs(o3) <= 1e-7 and _on_segment(bx1, by1, bx2, by2, ax1, ay1):
        return True
    if abs(o4) <= 1e-7 and _on_segment(bx1, by1, bx2, by2, ax2, ay2):
        return True
    return False


def seg_seg_dist(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> float:
    if segments_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def pt_rect_dist(px: float, py: float, rx0: float, ry0: float, rx1: float, ry1: float) -> float:
    dx = max(rx0 - px, 0.0, px - rx1)
    dy = max(ry0 - py, 0.0, py - ry1)
    return math.hypot(dx, dy)


def seg_rect_dist(
    ax1: float, ay1: float, ax2: float, ay2: float,
    rx0: float, ry0: float, rx1: float, ry1: float,
) -> float:
    """Exact Euclidean distance between segment `(ax1,ay1)-(ax2,ay2)` and axis-aligned rectangle."""
    if rx0 <= ax1 <= rx1 and ry0 <= ay1 <= ry1:
        return 0.0
    if rx0 <= ax2 <= rx1 and ry0 <= ay2 <= ry1:
        return 0.0
    edges = (
        (rx0, ry0, rx1, ry0),
        (rx1, ry0, rx1, ry1),
        (rx1, ry1, rx0, ry1),
        (rx0, ry1, rx0, ry0),
    )
    for ex1, ey1, ex2, ey2 in edges:
        if segments_intersect(ax1, ay1, ax2, ay2, ex1, ey1, ex2, ey2):
            return 0.0
    return min(
        pt_rect_dist(ax1, ay1, rx0, ry0, rx1, ry1),
        pt_rect_dist(ax2, ay2, rx0, ry0, rx1, ry1),
        pt_seg_dist(rx0, ry0, ax1, ay1, ax2, ay2),
        pt_seg_dist(rx1, ry0, ax1, ay1, ax2, ay2),
        pt_seg_dist(rx1, ry1, ax1, ay1, ax2, ay2),
        pt_seg_dist(rx0, ry1, ax1, ay1, ax2, ay2),
    )


def _octile_heuristic(gx1: int, gy1: int, gx2: int, gy2: int) -> float:
    dx = abs(gx2 - gx1)
    dy = abs(gy2 - gy1)
    return max(dx, dy) + (SQRT2 - 1.0) * min(dx, dy)


def _dir_turn_steps(d_prev: int, d_cur: int) -> int:
    """Return turn steps in multiples of 45 deg (`0, 1, 2, 3, 4`)."""
    diff = abs(d_cur - d_prev) % 8
    return min(diff, 8 - diff)


class _SpatialObstacleIndex:
    """Fast 2D spatial hash grid (`50 mil` buckets) for exact continuous clearance queries."""

    def __init__(self, bucket_mil: float = 50.0) -> None:
        self.bucket_mil = bucket_mil
        # (layer, bx, by) -> list of (net_name, x1, y1, x2, y2, half_width)
        self.seg_buckets: dict[tuple[int, int, int], list[tuple[str, float, float, float, float, float]]] = {}
        # (bx, by) -> list of (net_name, vx, vy, radius)
        self.via_buckets: dict[tuple[int, int], list[tuple[str, float, float, float]]] = {}
        self.net_seg_entries: dict[str, list[tuple[tuple[int, int, int], tuple[str, float, float, float, float, float]]]] = {}
        self.net_via_entries: dict[str, list[tuple[tuple[int, int], tuple[str, float, float, float]]]] = {}

    def _b_range(self, x0: float, y0: float, x1: float, y1: float, margin: float) -> tuple[int, int, int, int]:
        inv = 1.0 / self.bucket_mil
        bx0 = int(math.floor((min(x0, x1) - margin) * inv))
        bx1 = int(math.floor((max(x0, x1) + margin) * inv))
        by0 = int(math.floor((min(y0, y1) - margin) * inv))
        by1 = int(math.floor((max(y0, y1) + margin) * inv))
        return bx0, bx1, by0, by1

    def add_net(self, net_name: str, segs: list[RoutedSegment], vias: list[RoutedVia]) -> None:
        s_entries = []
        for s in segs:
            hw = s.width_mil * 0.5
            item = (net_name, s.x1, s.y1, s.x2, s.y2, hw)
            bx0, bx1, by0, by1 = self._b_range(s.x1, s.y1, s.x2, s.y2, hw + 2.0)
            for bx in range(bx0, bx1 + 1):
                for by in range(by0, by1 + 1):
                    key = (s.layer_id, bx, by)
                    self.seg_buckets.setdefault(key, []).append(item)
                    s_entries.append((key, item))
        self.net_seg_entries[net_name] = s_entries

        v_entries = []
        for v in vias:
            vr = v.outer_dia_mil * 0.5
            vitem = (net_name, v.x, v.y, vr)
            bx0, bx1, by0, by1 = self._b_range(v.x, v.y, v.x, v.y, vr + 2.0)
            for bx in range(bx0, bx1 + 1):
                for by in range(by0, by1 + 1):
                    vkey = (bx, by)
                    self.via_buckets.setdefault(vkey, []).append(vitem)
                    v_entries.append((vkey, vitem))
        self.net_via_entries[net_name] = v_entries

    def remove_net(self, net_name: str) -> None:
        for key, item in self.net_seg_entries.pop(net_name, []):
            lst = self.seg_buckets.get(key)
            if lst and item in lst:
                lst.remove(item)
        for vkey, vitem in self.net_via_entries.pop(net_name, []):
            vlst = self.via_buckets.get(vkey)
            if vlst and vitem in vlst:
                vlst.remove(vitem)

    def segment_foreign_conflicts(
        self,
        layer: int,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        net_name: str,
        my_hw: float,
        clr: float,
    ) -> set[str]:
        """Return set of foreign net names violating continuous clearance against segment `(x1,y1)-(x2,y2)`."""
        hits: set[str] = set()
        margin = my_hw + 12.0 + clr
        bx0, bx1, by0, by1 = self._b_range(x1, y1, x2, y2, margin)
        seen_segs: set[tuple[str, float, float, float, float]] = set()
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                for onet, ox1, oy1, ox2, oy2, ohw in self.seg_buckets.get((layer, bx, by), ()):
                    if onet == net_name:
                        continue
                    skey = (onet, ox1, oy1, ox2, oy2)
                    if skey in seen_segs:
                        continue
                    seen_segs.add(skey)
                    if seg_seg_dist(x1, y1, x2, y2, ox1, oy1, ox2, oy2) < (my_hw + ohw + clr - 0.05):
                        hits.add(onet)
                for onet, vx, vy, vr in self.via_buckets.get((bx, by), ()):
                    if onet == net_name:
                        continue
                    if pt_seg_dist(vx, vy, x1, y1, x2, y2) < (my_hw + vr + clr - 0.05):
                        hits.add(onet)
        return hits

    def via_foreign_conflicts(
        self,
        vx: float,
        vy: float,
        net_name: str,
        via_r: float,
        clr: float,
    ) -> set[str]:
        hits: set[str] = set()
        margin = via_r + 12.0 + clr
        bx0, bx1, by0, by1 = self._b_range(vx, vy, vx, vy, margin)
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                for lid in (1, 2):
                    for onet, ox1, oy1, ox2, oy2, ohw in self.seg_buckets.get((lid, bx, by), ()):
                        if onet == net_name:
                            continue
                        if pt_seg_dist(vx, vy, ox1, oy1, ox2, oy2) < (via_r + ohw + clr - 0.05):
                            hits.add(onet)
                for onet, ovx, ovy, ovr in self.via_buckets.get((bx, by), ()):
                    if onet == net_name:
                        continue
                    if math.hypot(vx - ovx, vy - ovy) < (via_r + ovr + clr - 0.05):
                        hits.add(onet)
        return hits


def _octilinear_dogleg_candidates(x1: float, y1: float, x2: float, y2: float) -> list[list[tuple[float, float]]]:
    """Generate canonical 1-segment or 2-segment 45-degree octilinear paths between `(x1,y1)` and `(x2,y2)`."""
    dx = x2 - x1
    dy = y2 - y1
    adx, ady = abs(dx), abs(dy)
    if adx < 1e-4 and ady < 1e-4:
        return []
    # Exact horizontal, vertical, or 45-degree single segment
    if adx < 1e-4 or ady < 1e-4 or abs(adx - ady) < 1e-4:
        return [[(x1, y1), (x2, y2)]]

    sx = 1.0 if dx > 0 else -1.0
    sy = 1.0 if dy > 0 else -1.0
    diag = min(adx, ady)
    # Candidate A: 45-deg diagonal first, then straight
    c1 = (round(x1 + sx * diag, 3), round(y1 + sy * diag, 3))
    # Candidate B: straight first, then 45-deg diagonal
    c2 = (round(x2 - sx * diag, 3), round(y2 - sy * diag, 3))
    return [[(x1, y1), c1, (x2, y2)], [(x1, y1), c2, (x2, y2)]]


def _angle_ok(p_prev: tuple[float, float] | None, p_cur: tuple[float, float], p_next: tuple[float, float] | None) -> bool:
    """Verify junction at `p_cur` does not form an acute (< 89 deg) or 180-deg foldback angle."""
    if p_prev is None or p_next is None:
        return True
    ux, uy = p_cur[0] - p_prev[0], p_cur[1] - p_prev[1]
    vx, vy = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
    lu = math.hypot(ux, uy)
    lv = math.hypot(vx, vy)
    if lu < 1e-4 or lv < 1e-4:
        return True
    # Forward dot product: cos(0)=1 (straight), cos(45)=0.707, cos(90)=0; < -0.02 means >90 deg turn (acute interior angle!)
    cos_turn = (ux * vx + uy * vy) / (lu * lv)
    return cos_turn >= -0.02


def _deduplicate_and_merge_net_segments(segments: list[RoutedSegment]) -> list[RoutedSegment]:
    """Merge collinear touching/overlapping segments on the same `(net, layer)` and drop zero/foldback micro-stubs."""
    by_group: dict[tuple[str, int], list[RoutedSegment]] = {}
    for s in segments:
        if math.hypot(s.x2 - s.x1, s.y2 - s.y1) < 0.35:
            continue
        by_group.setdefault((s.net_name, s.layer_id), []).append(s)

    cleaned: list[RoutedSegment] = []
    for (net_name, layer_id), group in by_group.items():
        # Iteratively merge any two segments that share orientation and overlap or share an endpoint
        pool = list(group)
        changed = True
        while changed:
            changed = False
            n = len(pool)
            for i in range(n):
                a = pool[i]
                adx, ady = a.x2 - a.x1, a.y2 - a.y1
                alen = math.hypot(adx, ady)
                if alen < 0.35:
                    pool.pop(i)
                    changed = True
                    break
                ux, uy = adx / alen, ady / alen
                merged_pair = False
                for j in range(i + 1, n):
                    b = pool[j]
                    bdx, bdy = b.x2 - b.x1, b.y2 - b.y1
                    blen = math.hypot(bdx, bdy)
                    if blen < 0.35:
                        continue
                    # Check parallel/anti-parallel collinearity
                    cross = abs(ux * (bdy / blen) - uy * (bdx / blen))
                    if cross > 1e-3:
                        continue
                    # Check perpendicular distance from b.start to line of `a`
                    perp = abs((b.x1 - a.x1) * (-uy) + (b.y1 - a.y1) * ux)
                    if perp > 0.35:
                        continue
                    # Project all 4 endpoints onto axis `u`
                    t_a1 = 0.0
                    t_a2 = alen
                    t_b1 = (b.x1 - a.x1) * ux + (b.y1 - a.y1) * uy
                    t_b2 = (b.x2 - a.x1) * ux + (b.y2 - a.y1) * uy
                    b_lo, b_hi = min(t_b1, t_b2), max(t_b1, t_b2)
                    if b_hi < t_a1 - 0.35 or b_lo > t_a2 + 0.35:
                        continue
                    # Overlapping or touching collinear segments -> merge into single span!
                    lo = min(t_a1, b_lo)
                    hi = max(t_a2, b_hi)
                    nx1 = round(a.x1 + lo * ux, 2)
                    ny1 = round(a.y1 + lo * uy, 2)
                    nx2 = round(a.x1 + hi * ux, 2)
                    ny2 = round(a.y1 + hi * uy, 2)
                    pool[i] = RoutedSegment(net_name, layer_id, nx1, ny1, nx2, ny2, max(a.width_mil, b.width_mil))
                    pool.pop(j)
                    changed = True
                    merged_pair = True
                    break
                if merged_pair:
                    break
        cleaned.extend(s for s in pool if s.length_mil() >= 0.5)
    return cleaned


def autoroute_pcb(
    netlist: NetlistIR,
    grid_step_mil: float = 10.0,
    max_ripup_rounds: int = 10,
) -> AutorouteResult:
    """Route all non-GND nets on a 2-layer PCB using 45-degree Octilinear Negotiated-Congestion A*."""
    w_mil = netlist.spec.constraints.width_mm * MM_TO_MIL
    h_mil = netlist.spec.constraints.height_mm * MM_TO_MIL
    nx = int(w_mil // grid_step_mil) + 1
    ny = int(h_mil // grid_step_mil) + 1
    board_margin = 25.0

    # Map (designator, pad_num) -> net_name
    pad_to_net: dict[tuple[str, str], str] = {}
    for net_name, refs in netlist.nets.items():
        for ref in refs:
            pad_to_net[(ref.designator, ref.pin_number)] = net_name

    # Collect absolute pad rectangles & component courtyards (for soft under-belly penalty)
    pad_rects: list[dict[str, Any]] = []
    net_terminals: dict[str, list[dict[str, Any]]] = {}
    ic_courtyards: list[tuple[str, float, float, float, float]] = []

    for des, comp in netlist.components.items():
        ang = int(round(comp.pcb_angle)) % 360
        if comp.part.category == "U":
            bx0, by0, bx1, by1 = rotated_bbox(comp.part.footprint_bbox_mil, comp.pcb_angle)
            ic_courtyards.append((des, comp.pcb_x_mil + bx0 + 25.0, comp.pcb_y_mil + by0 + 25.0, comp.pcb_x_mil + bx1 - 25.0, comp.pcb_y_mil + by1 - 25.0))
        for pad in comp.part.pads:
            px, py = transform_pcb_point(pad.rel_x_mil, pad.rel_y_mil, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, comp.pcb_layer)
            pw, ph = (pad.height_mil, pad.width_mil) if ang in (90, 270) else (pad.width_mil, pad.height_mil)
            nname = pad_to_net.get((des, pad.num), f"__UNCONN_{des}_{pad.num}")
            layers = [1, 2] if pad.layer_id == 12 else [comp.pcb_layer]
            pinfo = {
                "des": des,
                "num": pad.num,
                "net": nname,
                "x": round(px, 2),
                "y": round(py, 2),
                "gx": max(2, min(nx - 3, int(round(px / grid_step_mil)))),
                "gy": max(2, min(ny - 3, int(round(py / grid_step_mil)))),
                "x0": px - pw * 0.5,
                "y0": py - ph * 0.5,
                "x1": px + pw * 0.5,
                "y1": py + ph * 0.5,
                "layers": layers,
            }
            pad_rects.append(pinfo)
            if not nname.startswith("__UNCONN_"):
                net_terminals.setdefault(nname, []).append(pinfo)

    # Index static pads & mounting holes into spatial buckets for fast continuous segment-to-pad clearance
    pad_bucket_size = 60.0
    pad_buckets: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    for pr in pad_rects:
        bx0 = int(math.floor((pr["x0"] - 25.0) / pad_bucket_size))
        bx1 = int(math.floor((pr["x1"] + 25.0) / pad_bucket_size))
        by0 = int(math.floor((pr["y0"] - 25.0) / pad_bucket_size))
        by1 = int(math.floor((pr["y1"] + 25.0) / pad_bucket_size))
        for lid in pr["layers"]:
            for bx in range(bx0, bx1 + 1):
                for by in range(by0, by1 + 1):
                    pad_buckets.setdefault((lid, bx, by), []).append(pr)

    mounting_holes = get_mounting_holes_mil(netlist)

    def segment_hits_static_obstacle(
        layer: int,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        target_net: str,
        hw: float,
        clr: float,
    ) -> bool:
        """Exact continuous check of segment `(x1,y1)-(x2,y2)` against board outline, mounting holes, and foreign pads."""
        if (
            min(x1, x2) < board_margin
            or max(x1, x2) > w_mil - board_margin
            or min(y1, y2) < board_margin
            or max(y1, y2) > h_mil - board_margin
        ):
            return True
        for hx, hy, hd in mounting_holes:
            # Mounting holes are grounded/keepout; keep signal/power traces away
            if target_net.upper() != "GND":
                if pt_seg_dist(hx, hy, x1, y1, x2, y2) < (hd * 0.5 + 18.0 + hw + clr):
                    return True
        req = hw + clr + 0.35
        bx0 = int(math.floor((min(x1, x2) - req) / pad_bucket_size))
        bx1 = int(math.floor((max(x1, x2) + req) / pad_bucket_size))
        by0 = int(math.floor((min(y1, y2) - req) / pad_bucket_size))
        by1 = int(math.floor((max(y1, y2) + req) / pad_bucket_size))
        seen_ids: set[int] = set()
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                for pr in pad_buckets.get((layer, bx, by), ()):
                    pid = id(pr)
                    if pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                    if pr["net"] == target_net:
                        continue
                    if seg_rect_dist(x1, y1, x2, y2, pr["x0"], pr["y0"], pr["x1"], pr["y1"]) < req:
                        return True
        return False

    def via_hits_static_obstacle(vx: float, vy: float, target_net: str, via_r: float, clr: float) -> bool:
        if vx < board_margin + 5.0 or vx > w_mil - board_margin - 5.0 or vy < board_margin + 5.0 or vy > h_mil - board_margin - 5.0:
            return True
        for hx, hy, hd in mounting_holes:
            if math.hypot(vx - hx, vy - hy) < (hd * 0.5 + 18.0 + via_r + clr):
                return True
        req = via_r + clr + 0.35
        bx0 = int(math.floor((vx - req) / pad_bucket_size))
        bx1 = int(math.floor((vx + req) / pad_bucket_size))
        by0 = int(math.floor((vy - req) / pad_bucket_size))
        by1 = int(math.floor((vy + req) / pad_bucket_size))
        for lid in (1, 2):
            for bx in range(bx0, bx1 + 1):
                for by in range(by0, by1 + 1):
                    for pr in pad_buckets.get((lid, bx, by), ()):
                        # Do not punch signal vias inside ANY SMD pad (even own SMD pad, prevent via-in-pad solder wicking!)
                        if pr["net"] == target_net:
                            if pt_rect_dist(vx, vy, pr["x0"], pr["y0"], pr["x1"], pr["y1"]) < 4.0:
                                return True
                        elif pt_rect_dist(vx, vy, pr["x0"], pr["y0"], pr["x1"], pr["y1"]) < req:
                            return True
        return False

    def under_foreign_ic_penalty(layer: int, px: float, py: float, target_comp_set: set[str]) -> float:
        if layer != 1:
            return 0.0
        for des, ix0, iy0, ix1, iy1 in ic_courtyards:
            if des not in target_comp_set and ix0 <= px <= ix1 and iy0 <= py <= iy1:
                return 0.45
        return 0.0

    # Nets to route (non-GND nets with >= 2 pads)
    nets_to_route: list[str] = [
        n for n, terms in net_terminals.items()
        if n.upper() != "GND" and len(terms) >= 2
    ]

    def net_sort_key(n: str) -> tuple[int, float, str]:
        rule = netlist.classify_net(n)
        terms = net_terminals[n]
        xs = [t["x"] for t in terms]
        ys = [t["y"] for t in terms]
        span = (max(xs) - min(xs)) + (max(ys) - min(ys))
        return (-rule.priority, span, n)

    nets_to_route.sort(key=net_sort_key)

    spatial = _SpatialObstacleIndex(bucket_mil=50.0)
    net_segments: dict[str, list[RoutedSegment]] = {}
    net_vias: dict[str, list[RoutedVia]] = {}
    history_cell_cost: dict[tuple[int, int, int], float] = {}

    def smooth_layer_polyline(
        pts: list[tuple[float, float]],
        layer: int,
        nname: str,
        hw: float,
        clr: float,
        strict: bool,
        pinned_pts: set[tuple[float, float]],
    ) -> list[tuple[float, float]]:
        """Collapse jagged grid steps into clean 45-degree octilinear doglegs while preserving Steiner junctions."""
        if len(pts) <= 2:
            return pts

        # 1. Merge exact collinear consecutive grid steps first (never dropping pinned Steiner tap points!)
        compact = [pts[0]]
        for k in range(1, len(pts) - 1):
            if pts[k] in pinned_pts:
                compact.append(pts[k])
                continue
            ax, ay = pts[k][0] - compact[-1][0], pts[k][1] - compact[-1][1]
            bx, by = pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1]
            if abs(ax * by - ay * bx) <= 1e-4 and (ax * bx + ay * by) >= 0:
                continue
            compact.append(pts[k])
        compact.append(pts[-1])
        if len(compact) <= 2:
            return compact

        # 2. Greedy octilinear dogleg shortcutting (never skipping across a pinned Steiner tap point!)
        out = [compact[0]]
        i = 0
        m = len(compact)
        while i < m - 1:
            best_next_i = i + 1
            best_replacement: list[tuple[float, float]] | None = None
            p_prev = out[-2] if len(out) >= 2 else None

            # Find furthest j we are allowed to shortcut to without skipping a pinned junction
            max_j = m - 1
            for k_pin in range(i + 1, m - 1):
                if compact[k_pin] in pinned_pts:
                    max_j = k_pin
                    break

            for j in range(max_j, i + 1, -1):
                old_len = sum(
                    math.hypot(compact[k + 1][0] - compact[k][0], compact[k + 1][1] - compact[k][1])
                    for k in range(i, j)
                )
                p_after = compact[j + 1] if j + 1 < m else None
                for cand in _octilinear_dogleg_candidates(compact[i][0], compact[i][1], compact[j][0], compact[j][1]):
                    new_len = sum(
                        math.hypot(cand[k + 1][0] - cand[k][0], cand[k + 1][1] - cand[k][1])
                        for k in range(len(cand) - 1)
                    )
                    if new_len > old_len + 0.5:
                        continue
                    # Check acute-angle rules at start, middle (if 3 pts), and end
                    if not _angle_ok(p_prev, cand[0], cand[1]):
                        continue
                    if len(cand) == 3 and not _angle_ok(cand[0], cand[1], cand[2]):
                        continue
                    if not _angle_ok(cand[-2], cand[-1], p_after):
                        continue
                    # Check continuous static + dynamic foreign clearances on every sub-segment
                    clear = True
                    for k in range(len(cand) - 1):
                        sx1, sy1 = cand[k]
                        sx2, sy2 = cand[k + 1]
                        if segment_hits_static_obstacle(layer, sx1, sy1, sx2, sy2, nname, hw, clr):
                            clear = False
                            break
                        if strict and spatial.segment_foreign_conflicts(layer, sx1, sy1, sx2, sy2, nname, hw, clr):
                            clear = False
                            break
                    if clear:
                        best_next_i = j
                        best_replacement = cand[1:]
                        break
                if best_replacement is not None:
                    break

            if best_replacement is not None:
                out.extend(best_replacement)
                i = best_next_i
            else:
                out.append(compact[i + 1])
                i += 1

        return out

    def route_single_net(nname: str, present_factor: float, strict: bool) -> bool:
        rule = netlist.classify_net(nname)
        width = min(rule.track_width_mil, 14.0)
        hw = width * 0.5
        clr = rule.clearance_mil
        terms = net_terminals[nname]
        own_comps = {t["des"] for t in terms}

        connected_terms = [terms[0]]
        remaining_terms = list(terms[1:])
        tree_nodes: set[tuple[int, int, int]] = set()
        for lid in terms[0]["layers"]:
            tree_nodes.add((lid, terms[0]["gx"], terms[0]["gy"]))

        raw_branches: list[list[tuple[int, int, int]]] = []
        via_coords_set: set[tuple[float, float]] = set()
        visited_term_grids: set[tuple[int, int, int]] = set(tree_nodes)

        while remaining_terms:
            best_idx = 0
            best_d = 1e18
            for idx, rt in enumerate(remaining_terms):
                for ct in connected_terms:
                    d = _octile_heuristic(rt["gx"], rt["gy"], ct["gx"], ct["gy"])
                    if d < best_d:
                        best_d = d
                        best_idx = idx
            target_term = remaining_terms.pop(best_idx)
            goal_nodes = {(lid, target_term["gx"], target_term["gy"]) for lid in target_term["layers"]}
            gx_goal, gy_goal = target_term["gx"], target_term["gy"]

            # State: (layer, gx, gy); track incoming direction `came_dir` for explicit bend penalty
            pq: list[tuple[float, float, int, int, int]] = []
            g_score: dict[tuple[int, int, int], float] = {}
            came_from: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}
            came_dir: dict[tuple[int, int, int], int] = {}

            for sn in tree_nodes:
                g_score[sn] = 0.0
                came_from[sn] = None
                came_dir[sn] = -1
                h0 = _octile_heuristic(sn[1], sn[2], gx_goal, gy_goal)
                heapq.heappush(pq, (h0, 0.0, sn[0], sn[1], sn[2]))

            found_goal: tuple[int, int, int] | None = None
            while pq:
                _, g_cur, cl, cx, cy = heapq.heappop(pq)
                cur = (cl, cx, cy)
                if cur in goal_nodes:
                    found_goal = cur
                    break
                if g_cur > g_score.get(cur, 1e18) + 1e-6:
                    continue

                p_dir = came_dir.get(cur, -1)
                x1, y1 = cx * grid_step_mil, cy * grid_step_mil

                # 8-Directional Octilinear expansion
                for d_idx, (dx, dy, step_len) in enumerate(OCT_DIRS):
                    if p_dir >= 0:
                        t_steps = _dir_turn_steps(p_dir, d_idx)
                        if t_steps >= 3:
                            # Forbid 135-deg acute hairpins and 180-deg reversals!
                            continue
                        bend_pen = 0.0 if t_steps == 0 else (0.42 if t_steps == 1 else 1.45)
                    else:
                        bend_pen = 0.0

                    nx_c, ny_c = cx + dx, cy + dy
                    if nx_c < 2 or nx_c >= nx - 2 or ny_c < 2 or ny_c >= ny - 2:
                        continue
                    nxt = (cl, nx_c, ny_c)
                    x2, y2 = nx_c * grid_step_mil, ny_c * grid_step_mil

                    if segment_hits_static_obstacle(cl, x1, y1, x2, y2, nname, hw, clr):
                        continue

                    conflicts = spatial.segment_foreign_conflicts(cl, x1, y1, x2, y2, nname, hw, clr)
                    if conflicts:
                        if strict:
                            continue
                        h_mult = history_cell_cost.get(nxt, 1.0)
                        dyn_pen = len(conflicts) * present_factor * h_mult
                    else:
                        dyn_pen = 0.0

                    # Subtle layer preference & under-IC courtyard deterrence
                    layer_bias = 0.12 if cl == 2 else 0.0
                    belly_pen = under_foreign_ic_penalty(cl, x2, y2, own_comps)
                    ng = g_cur + step_len + bend_pen + layer_bias + belly_pen + dyn_pen

                    if ng + 1e-6 < g_score.get(nxt, 1e18):
                        g_score[nxt] = ng
                        came_from[nxt] = cur
                        came_dir[nxt] = d_idx
                        h = _octile_heuristic(nx_c, ny_c, gx_goal, gy_goal)
                        heapq.heappush(pq, (ng + h, ng, cl, nx_c, ny_c))

                # Via transition between Layer 1 and Layer 2 (high via penalty = 11.5 keeps single-layer traces clean!)
                other_l = 2 if cl == 1 else 1
                if not via_hits_static_obstacle(x1, y1, nname, 10.0, clr):
                    v_conflicts = spatial.via_foreign_conflicts(x1, y1, nname, 10.0, clr)
                    if not (strict and v_conflicts):
                        v_pen = (
                            len(v_conflicts) * present_factor * (history_cell_cost.get((other_l, cx, cy), 1.0) + 0.5)
                            if v_conflicts
                            else 0.0
                        )
                        via_nxt = (other_l, cx, cy)
                        ng = g_cur + 11.5 + v_pen
                        if ng + 1e-6 < g_score.get(via_nxt, 1e18):
                            g_score[via_nxt] = ng
                            came_from[via_nxt] = cur
                            came_dir[via_nxt] = -1
                            h = _octile_heuristic(cx, cy, gx_goal, gy_goal)
                            heapq.heappush(pq, (ng + h, ng, other_l, cx, cy))

            if found_goal is None:
                return False

            branch: list[tuple[int, int, int]] = []
            cur_n: tuple[int, int, int] | None = found_goal
            while cur_n is not None:
                branch.append(cur_n)
                cur_n = came_from.get(cur_n)
            branch.reverse()
            raw_branches.append(branch)
            for bn in branch:
                tree_nodes.add(bn)
            for lid in target_term["layers"]:
                tn = (lid, target_term["gx"], target_term["gy"])
                tree_nodes.add(tn)
                visited_term_grids.add(tn)
            connected_terms.append(target_term)

        # Collect all Steiner branch endpoints & layer-change via points so smoother never disconnects a T-junction!
        pinned_junctions: dict[int, set[tuple[float, float]]] = {1: set(), 2: set()}
        for branch in raw_branches:
            if not branch:
                continue
            pinned_junctions[branch[0][0]].add((branch[0][1] * grid_step_mil, branch[0][2] * grid_step_mil))
            pinned_junctions[branch[-1][0]].add((branch[-1][1] * grid_step_mil, branch[-1][2] * grid_step_mil))
            for idx_b in range(1, len(branch)):
                if branch[idx_b][0] != branch[idx_b - 1][0]:
                    pt_v = (branch[idx_b - 1][1] * grid_step_mil, branch[idx_b - 1][2] * grid_step_mil)
                    pinned_junctions[1].add(pt_v)
                    pinned_junctions[2].add(pt_v)

        # Convert branches into smoothed octilinear segments & vias
        segs_for_net: list[RoutedSegment] = []
        vias_for_net: list[RoutedVia] = []

        for branch in raw_branches:
            if not branch:
                continue
            # Split branch into single-layer runs separated by vias
            run_layer = branch[0][0]
            run_pts: list[tuple[float, float]] = [(branch[0][1] * grid_step_mil, branch[0][2] * grid_step_mil)]
            for idx_b in range(1, len(branch)):
                bl, bgx, bgy = branch[idx_b]
                bx, by = bgx * grid_step_mil, bgy * grid_step_mil
                if bl != run_layer:
                    smoothed = smooth_layer_polyline(run_pts, run_layer, nname, hw, clr, strict=strict, pinned_pts=pinned_junctions[run_layer])
                    for k in range(len(smoothed) - 1):
                        segs_for_net.append(
                            RoutedSegment(nname, run_layer, smoothed[k][0], smoothed[k][1], smoothed[k + 1][0], smoothed[k + 1][1], width)
                        )
                    prev_pt = run_pts[-1]
                    vk = (round(prev_pt[0], 2), round(prev_pt[1], 2))
                    if vk not in via_coords_set:
                        via_coords_set.add(vk)
                        vias_for_net.append(RoutedVia(nname, vk[0], vk[1], 20.0, 12.0))
                    run_layer = bl
                    run_pts = [(bx, by)]
                else:
                    run_pts.append((bx, by))

            smoothed = smooth_layer_polyline(run_pts, run_layer, nname, hw, clr, strict=strict, pinned_pts=pinned_junctions[run_layer])
            for k in range(len(smoothed) - 1):
                segs_for_net.append(
                    RoutedSegment(nname, run_layer, smoothed[k][0], smoothed[k][1], smoothed[k + 1][0], smoothed[k + 1][1], width)
                )

        # Attach AT MOST ONE pad-center micro-anchor per terminal pad (prevents double-backtracking stubs!)
        for t in terms:
            gx_mil, gy_mil = t["gx"] * grid_step_mil, t["gy"] * grid_step_mil
            if math.hypot(t["x"] - gx_mil, t["y"] - gy_mil) <= 0.35:
                continue
            # Find which layer actually touched (t["gx"], t["gy"])
            chosen_l = t["layers"][0]
            for lid in t["layers"]:
                if any(
                    s.layer_id == lid
                    and (
                        (abs(s.x1 - gx_mil) < 0.4 and abs(s.y1 - gy_mil) < 0.4)
                        or (abs(s.x2 - gx_mil) < 0.4 and abs(s.y2 - gy_mil) < 0.4)
                    )
                    for s in segs_for_net
                ):
                    chosen_l = lid
                    break
            segs_for_net.append(RoutedSegment(nname, chosen_l, gx_mil, gy_mil, t["x"], t["y"], width))

        segs_for_net = _deduplicate_and_merge_net_segments(segs_for_net)
        net_segments[nname] = segs_for_net
        net_vias[nname] = vias_for_net
        spatial.add_net(nname, segs_for_net, vias_for_net)
        return True

    # Pass 1: Strict zero-conflict octilinear routing
    unrouted: list[str] = []
    for nname in nets_to_route:
        if not route_single_net(nname, present_factor=12.0, strict=True):
            unrouted.append(nname)

    iterations_used = 1

    # Negotiated-Congestion Rip-up & Reroute loop if any net was blocked in Pass 1
    if unrouted:
        for nname in list(unrouted):
            route_single_net(nname, present_factor=10.0, strict=False)

        for rnd in range(2, max_ripup_rounds + 1):
            iterations_used = rnd
            present_factor = 10.0 * (1.75 ** (rnd - 1))
            conflicted_nets: set[str] = set()

            for nname, segs in net_segments.items():
                rule = netlist.classify_net(nname)
                hw = min(rule.track_width_mil, 14.0) * 0.5
                clr = rule.clearance_mil
                for s in segs:
                    hits = spatial.segment_foreign_conflicts(s.layer_id, s.x1, s.y1, s.x2, s.y2, nname, hw, clr)
                    if hits:
                        conflicted_nets.add(nname)
                        conflicted_nets.update(hits)
                        mgx = int(round(((s.x1 + s.x2) * 0.5) / grid_step_mil))
                        mgy = int(round(((s.y1 + s.y2) * 0.5) / grid_step_mil))
                        ck = (s.layer_id, mgx, mgy)
                        history_cell_cost[ck] = history_cell_cost.get(ck, 1.0) + 2.0
                for v in net_vias.get(nname, []):
                    vhits = spatial.via_foreign_conflicts(v.x, v.y, nname, v.outer_dia_mil * 0.5, clr)
                    if vhits:
                        conflicted_nets.add(nname)
                        conflicted_nets.update(vhits)
                        vgx, vgy = int(round(v.x / grid_step_mil)), int(round(v.y / grid_step_mil))
                        for vl in (1, 2):
                            history_cell_cost[(vl, vgx, vgy)] = history_cell_cost.get((vl, vgx, vgy), 1.0) + 2.5

            missing = [n for n in nets_to_route if n not in net_segments]
            to_reroute = sorted(conflicted_nets | set(missing), key=net_sort_key)
            if not to_reroute:
                break

            is_final = (rnd == max_ripup_rounds)
            for nname in to_reroute:
                spatial.remove_net(nname)
                net_segments.pop(nname, None)
                net_vias.pop(nname, None)
                if not route_single_net(nname, present_factor=present_factor, strict=True) and not is_final:
                    route_single_net(nname, present_factor=present_factor, strict=False)

    # Assemble final clean output
    final_segments: list[RoutedSegment] = []
    final_vias: list[RoutedVia] = []
    routed_ok: list[str] = []
    final_unrouted: list[str] = []

    for nname in nets_to_route:
        if nname not in net_segments:
            final_unrouted.append(nname)
            continue
        final_segments.extend(net_segments[nname])
        final_vias.extend(net_vias.get(nname, []))
        routed_ok.append(nname)

    # Sparse, clean GND plane stitching vias (only when no other GND PTH/via exists within 180 mil)
    if "GND" in net_terminals:
        routed_ok.append("GND")
        existing_gnd_anchors: list[tuple[float, float]] = [
            (gt["x"], gt["y"]) for gt in net_terminals["GND"] if 2 in gt["layers"]
        ]
        for gt in net_terminals["GND"]:
            if 2 in gt["layers"]:
                continue
            if any(math.hypot(gt["x"] - ax, gt["y"] - ay) < 180.0 for ax, ay in existing_gnd_anchors):
                continue
            gx0, gy0 = gt["gx"], gt["gy"]
            px0, py0 = gx0 * grid_step_mil, gy0 * grid_step_mil
            for dx, dy in ((0, -3), (0, 3), (-3, 0), (3, 0)):
                vx, vy = (gx0 + dx) * grid_step_mil, (gy0 + dy) * grid_step_mil
                if via_hits_static_obstacle(vx, vy, "GND", 10.0, 6.5):
                    continue
                if segment_hits_static_obstacle(1, px0, py0, vx, vy, "GND", 5.0, 6.5):
                    continue
                if spatial.via_foreign_conflicts(vx, vy, "GND", 10.0, 6.5):
                    continue
                if spatial.segment_foreign_conflicts(1, px0, py0, vx, vy, "GND", 5.0, 6.5):
                    continue
                existing_gnd_anchors.append((vx, vy))
                g_via = RoutedVia("GND", vx, vy, 20.0, 12.0)
                g_stubs = [RoutedSegment("GND", 1, px0, py0, vx, vy, 10.0)]
                if math.hypot(gt["x"] - px0, gt["y"] - py0) > 0.35:
                    g_stubs.append(RoutedSegment("GND", 1, gt["x"], gt["y"], px0, py0, 10.0))
                g_stubs = _deduplicate_and_merge_net_segments(g_stubs)
                final_vias.append(g_via)
                final_segments.extend(g_stubs)
                spatial.add_net(f"GND_STITCH_{len(existing_gnd_anchors)}", g_stubs, [g_via])
                break

    total_len = sum(s.length_mil() for s in final_segments)
    diag_cnt = sum(1 for s in final_segments if s.is_diagonal_45())

    return AutorouteResult(
        ok=len(final_unrouted) == 0,
        routed_nets=sorted(routed_ok),
        unrouted_nets=final_unrouted,
        segments=final_segments,
        vias=final_vias,
        gnd_pour_layers=[1, 2],
        iterations_used=iterations_used,
        total_length_mil=total_len,
        diagonal_segment_count=diag_cnt,
    )
