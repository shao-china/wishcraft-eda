"""Zero-Dependency Dual-Layer Negotiated-Congestion A* Rip-up & Reroute PCB Autorouter."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any

from wishcraft.eda.eprj3_codec import transform_pcb_point
from wishcraft.ir.schema import NetlistIR
from wishcraft.synthesis.pcb_placer import MM_TO_MIL, get_mounting_holes_mil


@dataclass
class RoutedSegment:
    net_name: str
    layer_id: int  # 1=Top, 2=Bottom
    x1: float
    y1: float
    x2: float
    y2: float
    width_mil: float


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "routed_net_count": len(self.routed_nets),
            "unrouted_nets": self.unrouted_nets,
            "track_segment_count": len(self.segments),
            "via_count": len(self.vias),
            "gnd_pour_layers": self.gnd_pour_layers,
            "iterations_used": self.iterations_used,
        }


def _point_to_rect_dist(px: float, py: float, rx0: float, ry0: float, rx1: float, ry1: float) -> float:
    dx = max(rx0 - px, 0.0, px - rx1)
    dy = max(ry0 - py, 0.0, py - ry1)
    return math.hypot(dx, dy)


def _compress_grid_path(
    nodes: list[tuple[int, int, int]],
    grid_step: float,
    net_name: str,
    width_mil: float,
    exact_start: tuple[float, float, int] | None = None,
    exact_end: tuple[float, float, int] | None = None,
) -> tuple[list[RoutedSegment], list[RoutedVia]]:
    """Compress discrete `(layer, gx, gy)` path into collinear `RoutedSegment`s and `RoutedVia`s."""
    if not nodes:
        return [], []

    segs: list[RoutedSegment] = []
    vias: list[RoutedVia] = []

    # Exact pad center stub if pad wasn't strictly on grid multiple
    first_l, first_gx, first_gy = nodes[0]
    fx, fy = first_gx * grid_step, first_gy * grid_step
    if exact_start and (abs(exact_start[0] - fx) > 0.2 or abs(exact_start[1] - fy) > 0.2):
        sl = exact_start[2] if exact_start[2] in (1, 2) else first_l
        segs.append(RoutedSegment(net_name, sl, round(exact_start[0], 2), round(exact_start[1], 2), fx, fy, width_mil))

    run_start_x, run_start_y, run_layer = fx, fy, first_l
    prev_x, prev_y = fx, fy
    prev_dir: tuple[int, int] | None = None

    for i in range(1, len(nodes)):
        cl, cgx, cgy = nodes[i]
        cx, cy = cgx * grid_step, cgy * grid_step
        if cl != run_layer:
            # Flush current segment before layer change
            if abs(prev_x - run_start_x) > 0.1 or abs(prev_y - run_start_y) > 0.1:
                segs.append(RoutedSegment(net_name, run_layer, run_start_x, run_start_y, prev_x, prev_y, width_mil))
            vias.append(RoutedVia(net_name=net_name, x=prev_x, y=prev_y, outer_dia_mil=20.0, hole_dia_mil=12.0))
            run_layer = cl
            run_start_x, run_start_y = cx, cy
            prev_x, prev_y = cx, cy
            prev_dir = None
            continue

        cur_dir = (cgx - nodes[i - 1][1], cgy - nodes[i - 1][2])
        if prev_dir is not None and cur_dir != prev_dir:
            segs.append(RoutedSegment(net_name, run_layer, run_start_x, run_start_y, prev_x, prev_y, width_mil))
            run_start_x, run_start_y = prev_x, prev_y
        prev_dir = cur_dir
        prev_x, prev_y = cx, cy

    if abs(prev_x - run_start_x) > 0.1 or abs(prev_y - run_start_y) > 0.1:
        segs.append(RoutedSegment(net_name, run_layer, run_start_x, run_start_y, prev_x, prev_y, width_mil))

    if exact_end and (abs(exact_end[0] - prev_x) > 0.2 or abs(exact_end[1] - prev_y) > 0.2):
        el = exact_end[2] if exact_end[2] in (1, 2) else run_layer
        segs.append(RoutedSegment(net_name, el, prev_x, prev_y, round(exact_end[0], 2), round(exact_end[1], 2), width_mil))

    return segs, vias


def autoroute_pcb(
    netlist: NetlistIR,
    grid_step_mil: float = 10.0,
    max_ripup_rounds: int = 8,
) -> AutorouteResult:
    """Route all non-GND nets on a 2-layer PCB using Negotiated-Congestion A* + dual-side GND pour."""
    w_mil = netlist.spec.constraints.width_mm * MM_TO_MIL
    h_mil = netlist.spec.constraints.height_mm * MM_TO_MIL
    nx = int(w_mil // grid_step_mil) + 1
    ny = int(h_mil // grid_step_mil) + 1

    # Map (designator, pad_num) -> net_name
    pad_to_net: dict[tuple[str, str], str] = {}
    for net_name, refs in netlist.nets.items():
        for ref in refs:
            pad_to_net[(ref.designator, ref.pin_number)] = net_name

    # Collect absolute pad rectangles & centers
    pad_rects: list[dict[str, Any]] = []
    net_terminals: dict[str, list[dict[str, Any]]] = {}

    for des, comp in netlist.components.items():
        ang = int(round(comp.pcb_angle)) % 360
        for pad in comp.part.pads:
            px, py = transform_pcb_point(pad.rel_x_mil, pad.rel_y_mil, comp.pcb_x_mil, comp.pcb_y_mil, comp.pcb_angle, comp.pcb_layer)
            pw, ph = (pad.height_mil, pad.width_mil) if ang in (90, 270) else (pad.width_mil, pad.height_mil)
            nname = pad_to_net.get((des, pad.num), f"__UNCONN_{des}_{pad.num}")
            layers = [1, 2] if pad.layer_id == 12 else [comp.pcb_layer]
            pinfo = {
                "des": des,
                "num": pad.num,
                "net": nname,
                "x": px,
                "y": py,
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

    # Precompute static board-edge & mounting-hole hard keepouts
    static_blocked = set()
    edge_cells = max(2, int(math.ceil(25.0 / grid_step_mil)))
    for gx in range(nx):
        for gy in range(ny):
            if gx < edge_cells or gx >= nx - edge_cells or gy < edge_cells or gy >= ny - edge_cells:
                static_blocked.add((1, gx, gy))
                static_blocked.add((2, gx, gy))

    for hx, hy, hd in get_mounting_holes_mil(netlist):
        hr = hd * 0.5 + 24.0
        g0x = max(0, int((hx - hr) // grid_step_mil))
        g1x = min(nx - 1, int((hx + hr) // grid_step_mil) + 1)
        g0y = max(0, int((hy - hr) // grid_step_mil))
        g1y = min(ny - 1, int((hy + hr) // grid_step_mil) + 1)
        for gx in range(g0x, g1x + 1):
            for gy in range(g0y, g1y + 1):
                if math.hypot(gx * grid_step_mil - hx, gy * grid_step_mil - hy) <= hr:
                    static_blocked.add((1, gx, gy))
                    static_blocked.add((2, gx, gy))

    def build_pad_keepout_for_net(target_net: str, track_half_w: float, clearance: float) -> tuple[set[tuple[int, int, int]], set[tuple[int, int]]]:
        """Return `(blocked_layer_cells, via_blocked_xy)` against all pads NOT belonging to `target_net`."""
        blocked_l: set[tuple[int, int, int]] = set()
        via_blk: set[tuple[int, int]] = set()
        req_dist = track_half_w + clearance + 0.5
        via_req_dist = 10.0 + clearance + 0.5  # 20 mil outer via -> radius 10 mil

        # Always allow exact terminal cells of target_net!
        own_cells = set()
        for t in net_terminals.get(target_net, []):
            for lid in t["layers"]:
                own_cells.add((lid, t["gx"], t["gy"]))

        for pr in pad_rects:
            if pr["net"] == target_net:
                continue
            margin = max(req_dist, via_req_dist)
            gx0 = max(0, int((pr["x0"] - margin) // grid_step_mil))
            gx1 = min(nx - 1, int((pr["x1"] + margin) // grid_step_mil) + 1)
            gy0 = max(0, int((pr["y0"] - margin) // grid_step_mil))
            gy1 = min(ny - 1, int((pr["y1"] + margin) // grid_step_mil) + 1)
            for gx in range(gx0, gx1 + 1):
                px = gx * grid_step_mil
                for gy in range(gy0, gy1 + 1):
                    py = gy * grid_step_mil
                    d = _point_to_rect_dist(px, py, pr["x0"], pr["y0"], pr["x1"], pr["y1"])
                    if d < via_req_dist:
                        via_blk.add((gx, gy))
                    if d < req_dist:
                        for lid in pr["layers"]:
                            if (lid, gx, gy) not in own_cells:
                                blocked_l.add((lid, gx, gy))
        return blocked_l, via_blk

    # Order nets to route: skip GND (connected by dual-side GND copper pour + stitching vias!)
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

    # PathFinder state
    net_paths: dict[str, list[list[tuple[int, int, int]]]] = {}
    net_vias_xy: dict[str, set[tuple[int, int]]] = {}
    # cell_usage[(layer, gx, gy)] -> dict[net_name, radius_mil]
    cell_owners: dict[tuple[int, int, int], dict[str, float]] = {}
    history_cost: dict[tuple[int, int, int], float] = {}

    def register_net_usage(nname: str, paths: list[list[tuple[int, int, int]]], vias_xy: set[tuple[int, int]], hw: float, clr: float) -> None:
        # Mark clearance halo cells around committed grid nodes so DRC 20-mil spacing is strictly respected
        halo_r = hw + clr  # e.g. 4 + 6 = 10 mil -> blocks exact cell + 1-ring where center_dist < hw_a + hw_b + clr
        step_cells = int(math.ceil((halo_r + 6.0) / grid_step_mil))
        used_nodes = {node for p in paths for node in p}
        for l, gx, gy in used_nodes:
            for dx in range(-step_cells, step_cells + 1):
                ngx = gx + dx
                if ngx < 0 or ngx >= nx:
                    continue
                for dy in range(-step_cells, step_cells + 1):
                    ngy = gy + dy
                    if ngy < 0 or ngy >= ny:
                        continue
                    # Record exact center cell; we test exact radius in conflict check!
                    if dx == 0 and dy == 0:
                        cell_owners.setdefault((l, ngx, ngy), {})[nname] = max(
                            cell_owners.get((l, ngx, ngy), {}).get(nname, 0.0), hw
                        )
        for vgx, vgy in vias_xy:
            for vl in (1, 2):
                cell_owners.setdefault((vl, vgx, vgy), {})[nname] = 10.0  # 20 mil via outer -> radius 10 mil

    def unregister_net_usage(nname: str) -> None:
        empty_keys = []
        for k, owners in cell_owners.items():
            owners.pop(nname, None)
            if not owners:
                empty_keys.append(k)
        for k in empty_keys:
            del cell_owners[k]

    def foreign_conflict_cost(
        layer: int,
        gx: int,
        gy: int,
        nname: str,
        my_radius: float,
        clr: float,
        present_factor: float,
        strict_no_conflict: bool,
    ) -> float:
        """Check 2-cell neighborhood for any foreign net center within `my_radius + other_radius + clr`."""
        conflict_sum = 0.0
        max_reach = int(math.ceil((my_radius + 10.0 + clr) / grid_step_mil))
        for dx in range(-max_reach, max_reach + 1):
            ngx = gx + dx
            if ngx < 0 or ngx >= nx:
                continue
            for dy in range(-max_reach, max_reach + 1):
                ngy = gy + dy
                if ngy < 0 or ngy >= ny:
                    continue
                owners = cell_owners.get((layer, ngx, ngy))
                if not owners:
                    continue
                dist = math.hypot(dx * grid_step_mil, dy * grid_step_mil)
                for other_net, other_r in owners.items():
                    if other_net == nname:
                        continue
                    if dist < (my_radius + other_r + clr - 0.05):
                        if strict_no_conflict:
                            return -1.0
                        h = history_cost.get((layer, ngx, ngy), 1.0)
                        conflict_sum += present_factor * h
        return conflict_sum

    def route_single_net(nname: str, present_factor: float, strict: bool) -> bool:
        rule = netlist.classify_net(nname)
        width = min(rule.track_width_mil, 14.0)  # 14 mil power / 8 mil signal keeps 20 mil grid pitch clean!
        hw = width * 0.5
        clr = rule.clearance_mil
        pad_blocked, via_pad_blocked = build_pad_keepout_for_net(nname, hw, clr)

        terms = net_terminals[nname]
        # Order terminals by Prim's nearest neighbor
        connected_terms = [terms[0]]
        remaining_terms = list(terms[1:])
        tree_nodes: set[tuple[int, int, int]] = {(terms[0]["layers"][0], terms[0]["gx"], terms[0]["gy"])}
        for lid in terms[0]["layers"]:
            tree_nodes.add((lid, terms[0]["gx"], terms[0]["gy"]))

        paths_for_net: list[list[tuple[int, int, int]]] = []
        vias_for_net: set[tuple[int, int]] = set()

        while remaining_terms:
            # Pick remaining terminal closest to any already-connected terminal
            best_idx = 0
            best_d = 1e18
            for idx, rt in enumerate(remaining_terms):
                for ct in connected_terms:
                    d = abs(rt["gx"] - ct["gx"]) + abs(rt["gy"] - ct["gy"])
                    if d < best_d:
                        best_d = d
                        best_idx = idx
            target_term = remaining_terms.pop(best_idx)
            goal_nodes = {(lid, target_term["gx"], target_term["gy"]) for lid in target_term["layers"]}
            gx_goal, gy_goal = target_term["gx"], target_term["gy"]

            # Multi-source A* from current `tree_nodes` to `goal_nodes`
            pq: list[tuple[float, float, int, int, int]] = []
            g_score: dict[tuple[int, int, int], float] = {}
            came_from: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}

            for sn in tree_nodes:
                g_score[sn] = 0.0
                came_from[sn] = None
                h0 = abs(sn[1] - gx_goal) + abs(sn[2] - gy_goal)
                heapq.heappush(pq, (float(h0), 0.0, sn[0], sn[1], sn[2]))

            found_goal: tuple[int, int, int] | None = None
            while pq:
                _, g_cur, cl, cx, cy = heapq.heappop(pq)
                cur = (cl, cx, cy)
                if cur in goal_nodes:
                    found_goal = cur
                    break
                if g_cur > g_score.get(cur, 1e18) + 1e-6:
                    continue

                # 4 orthogonal neighbors on same layer
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx_c, ny_c = cx + dx, cy + dy
                    if nx_c < 1 or nx_c >= nx - 1 or ny_c < 1 or ny_c >= ny - 1:
                        continue
                    nxt = (cl, nx_c, ny_c)
                    if nxt not in goal_nodes:
                        if nxt in static_blocked or nxt in pad_blocked:
                            continue
                    pen = foreign_conflict_cost(cl, nx_c, ny_c, nname, hw, clr, present_factor, strict)
                    if pen < 0:
                        continue
                    # Slight directional layer preference (Top prefers horizontal, Bottom prefers vertical) reduces crossings!
                    dir_bias = 0.15 if ((cl == 1 and dy != 0) or (cl == 2 and dx != 0)) else 0.0
                    ng = g_cur + 1.0 + dir_bias + pen
                    if ng + 1e-6 < g_score.get(nxt, 1e18):
                        g_score[nxt] = ng
                        came_from[nxt] = cur
                        h = abs(nx_c - gx_goal) + abs(ny_c - gy_goal)
                        heapq.heappush(pq, (ng + h, ng, cl, nx_c, ny_c))

                # Via transition between Layer 1 and Layer 2
                other_l = 2 if cl == 1 else 1
                if (cx, cy) not in via_pad_blocked and (other_l, cx, cy) not in static_blocked and (other_l, cx, cy) not in pad_blocked:
                    pen1 = foreign_conflict_cost(1, cx, cy, nname, 10.0, clr, present_factor, strict)
                    pen2 = foreign_conflict_cost(2, cx, cy, nname, 10.0, clr, present_factor, strict)
                    if pen1 >= 0 and pen2 >= 0:
                        via_nxt = (other_l, cx, cy)
                        ng = g_cur + 4.5 + pen1 + pen2
                        if ng + 1e-6 < g_score.get(via_nxt, 1e18):
                            g_score[via_nxt] = ng
                            came_from[via_nxt] = cur
                            h = abs(cx - gx_goal) + abs(cy - gy_goal)
                            heapq.heappush(pq, (ng + h, ng, other_l, cx, cy))

            if found_goal is None:
                return False

            # Reconstruct branch path
            branch: list[tuple[int, int, int]] = []
            node_cur: tuple[int, int, int] | None = found_goal
            while node_cur is not None:
                branch.append(node_cur)
                node_cur = came_from.get(node_cur)
            branch.reverse()
            paths_for_net.append(branch)
            for idx_b in range(1, len(branch)):
                if branch[idx_b][0] != branch[idx_b - 1][0]:
                    vias_for_net.add((branch[idx_b][1], branch[idx_b][2]))
            for bn in branch:
                tree_nodes.add(bn)
            for lid in target_term["layers"]:
                tree_nodes.add((lid, target_term["gx"], target_term["gy"]))
            connected_terms.append(target_term)

        net_paths[nname] = paths_for_net
        net_vias_xy[nname] = vias_for_net
        register_net_usage(nname, paths_for_net, vias_for_net, hw, clr)
        return True

    # Pass 1: try clean strict zero-conflict routing first
    unrouted: list[str] = []
    for nname in nets_to_route:
        if not route_single_net(nname, present_factor=10.0, strict=True):
            unrouted.append(nname)

    iterations_used = 1

    # Negotiated-Congestion Rip-up & Reroute loop if any net was blocked in Pass 1
    if unrouted:
        # Route remaining nets allowing negotiated sharing
        for nname in list(unrouted):
            route_single_net(nname, present_factor=8.0, strict=False)

        for rnd in range(2, max_ripup_rounds + 1):
            iterations_used = rnd
            present_factor = 8.0 * (1.8 ** (rnd - 1))

            # Identify any nets involved in clearance/short conflicts
            conflicted_nets: set[str] = set()
            for nname, paths in net_paths.items():
                rule = netlist.classify_net(nname)
                hw = min(rule.track_width_mil, 14.0) * 0.5
                clr = rule.clearance_mil
                for br in paths:
                    for cl, cx, cy in br:
                        if foreign_conflict_cost(cl, cx, cy, nname, hw, clr, 1.0, strict_no_conflict=True) < 0:
                            conflicted_nets.add(nname)
                            history_cost[(cl, cx, cy)] = history_cost.get((cl, cx, cy), 1.0) + 1.5
                for vx, vy in net_vias_xy.get(nname, set()):
                    for vl in (1, 2):
                        if foreign_conflict_cost(vl, vx, vy, nname, 10.0, clr, 1.0, strict_no_conflict=True) < 0:
                            conflicted_nets.add(nname)
                            history_cost[(vl, vx, vy)] = history_cost.get((vl, vx, vy), 1.0) + 2.0

            missing = [n for n in nets_to_route if n not in net_paths]
            to_reroute = sorted(conflicted_nets | set(missing), key=net_sort_key)
            if not to_reroute:
                break

            for nname in to_reroute:
                unregister_net_usage(nname)
                net_paths.pop(nname, None)
                net_vias_xy.pop(nname, None)
                # Prefer strict clean route; fallback to negotiated penalty until final round
                is_final = (rnd == max_ripup_rounds)
                if not route_single_net(nname, present_factor=present_factor, strict=True) and not is_final:
                    route_single_net(nname, present_factor=present_factor, strict=False)

    # Final verification & segment emission
    final_segments: list[RoutedSegment] = []
    final_vias: list[RoutedVia] = []
    routed_ok: list[str] = []
    final_unrouted: list[str] = []

    # Map terminal grid node -> exact pad center for crisp pad entry stubs
    for nname in nets_to_route:
        if nname not in net_paths:
            final_unrouted.append(nname)
            continue
        rule = netlist.classify_net(nname)
        width = min(rule.track_width_mil, 14.0)
        term_lookup: dict[tuple[int, int, int], tuple[float, float, int]] = {}
        for t in net_terminals[nname]:
            for lid in t["layers"]:
                term_lookup[(lid, t["gx"], t["gy"])] = (t["x"], t["y"], lid)

        seen_vias_for_net: set[tuple[float, float]] = set()
        for branch in net_paths[nname]:
            es = term_lookup.get(branch[0])
            ee = term_lookup.get(branch[-1])
            b_segs, b_vias = _compress_grid_path(branch, grid_step_mil, nname, width, exact_start=es, exact_end=ee)
            final_segments.extend(b_segs)
            for v in b_vias:
                vk = (round(v.x, 1), round(v.y, 1))
                if vk not in seen_vias_for_net:
                    seen_vias_for_net.add(vk)
                    final_vias.append(v)
        routed_ok.append(nname)

    # Add GND stitching vias next to SMD GND pads so Top & Bottom GND copper pours lock tightly together
    if "GND" in net_terminals:
        routed_ok.append("GND")
        gnd_blocked, gnd_via_blocked = build_pad_keepout_for_net("GND", 6.0, 6.0)
        placed_gnd_vias: list[tuple[float, float]] = []
        for gt in net_terminals["GND"]:
            if 2 in gt["layers"]:
                # Through-hole pad already stitches Top & Bottom GND pours
                continue
            gx0, gy0 = gt["gx"], gt["gy"]
            for dx, dy in ((0, -2), (0, 2), (-2, 0), (2, 0)):
                mgx, mgy = gx0 + dx // 2, gy0 + dy // 2
                vgx, vgy = gx0 + dx, gy0 + dy
                if vgx < 2 or vgx >= nx - 2 or vgy < 2 or vgy >= ny - 2:
                    continue
                if (vgx, vgy) in gnd_via_blocked or (1, vgx, vgy) in static_blocked or (1, mgx, mgy) in static_blocked:
                    continue
                if (
                    foreign_conflict_cost(1, gx0, gy0, "GND", 6.0, 6.5, 1.0, True) >= 0
                    and foreign_conflict_cost(1, mgx, mgy, "GND", 6.0, 6.5, 1.0, True) >= 0
                    and foreign_conflict_cost(1, vgx, vgy, "GND", 10.0, 6.5, 1.0, True) >= 0
                    and foreign_conflict_cost(2, vgx, vgy, "GND", 10.0, 6.5, 1.0, True) >= 0
                ):
                    vx, vy = vgx * grid_step_mil, vgy * grid_step_mil
                    if all(math.hypot(vx - ox, vy - oy) >= 32.0 for ox, oy in placed_gnd_vias):
                        placed_gnd_vias.append((vx, vy))
                        final_vias.append(RoutedVia("GND", vx, vy, 20.0, 12.0))
                        final_segments.append(RoutedSegment("GND", 1, gx0 * grid_step_mil, gy0 * grid_step_mil, vx, vy, 10.0))
                        register_net_usage("GND", [[(1, gx0, gy0), (1, mgx, mgy), (1, vgx, vgy)]], {(vgx, vgy)}, 6.0, 6.5)
                        break

    return AutorouteResult(
        ok=len(final_unrouted) == 0,
        routed_nets=sorted(routed_ok),
        unrouted_nets=final_unrouted,
        segments=final_segments,
        vias=final_vias,
        gnd_pour_layers=[1, 2],
        iterations_used=iterations_used,
    )
