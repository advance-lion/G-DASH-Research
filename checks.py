from __future__ import annotations
import math
import networkx as nx
from shapely import STRtree
from shapely.geometry import LineString, Point, box
class GeometryRules:
    clearance_m=0.30
    geometry_epsilon_m=1e-7
    endpoint_equality_tolerance_m=0.001
    output_decimal_places_min=6
    minimum_junction_ray_angle_deg=45
    angle_tolerance_deg=5

def polyline_length(pts):
    return sum(math.dist(a,b) for a,b in zip(pts,pts[1:]))

def angle_between_rays_deg(a,b):
    return math.degrees(math.atan2(abs(a[0]*b[1]-a[1]*b[0]),a[0]*b[0]+a[1]*b[1]))

OUTPUT_SCHEMA="cad_network_output_v1"


TOP_KEYS = {"schema", "scene_id", "coordinate_unit", "source_id", "nodes", "edges", "termination"}
TERMINATION_KEYS = {"status", "reason", "unreachable_terminals"}
TERMINATION_STATUSES = {"completed", "budget_exhausted", "stagnated", "no_safe_solution",
                        "invalid_output", "infrastructure_error", "not_run_backend_unavailable"}
NODE_KINDS = {"source", "target", "port", "junction"}
EDGE_KINDS = {"network", "fixed_port_attachment"}


def _finite(v) -> bool:
    try:
        return all(math.isfinite(float(c)) for c in v)
    except (TypeError, ValueError):
        return False


def validate_structure(output: dict, endpoint_tolerance_m: float,
                       decimal_places_min: int) -> list[dict]:
    """H01 结构校验。返回违规列表（每项带对象 ID/字段证据）。"""
    v: list[dict] = []
    if not isinstance(output, dict):
        return [{"object": "top", "issue": "output_is_not_object"}]
    if output.get("schema") != OUTPUT_SCHEMA:
        v.append({"object": "top", "issue": "schema_mismatch",
                  "evidence": output.get("schema")})
    unknown = sorted(set(output.keys()) - TOP_KEYS)
    for key in unknown:
        v.append({"object": "top", "issue": "invalid_field", "field": key})
    for key in TOP_KEYS - {"termination"}:
        if key not in output:
            v.append({"object": "top", "issue": "missing_field", "field": key})
    if "nodes" not in output or not isinstance(output["nodes"], list):
        v.append({"object": "top", "issue": "nodes_not_list"})
        return v
    if "edges" not in output or not isinstance(output["edges"], list):
        v.append({"object": "top", "issue": "edges_not_list"})
        return v
    nodes: dict[str, dict] = {}
    seen_node_ids: set[str] = set()
    source_nodes = 0
    for node in output["nodes"]:
        for key in sorted(set(node) - {"id", "pos", "kind"}):
            v.append({"object": "node", "issue": "invalid_field",
                      "node_id": node.get("id"), "field": key})
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            v.append({"object": "node", "issue": "bad_id", "evidence": node})
            continue
        if nid in seen_node_ids:
            v.append({"object": "node", "issue": "duplicate_id", "node_id": nid})
        seen_node_ids.add(nid)
        pos = node.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) != 2 or not _finite(pos):
            v.append({"object": "node", "issue": "bad_position", "node_id": nid})
            continue
        if node.get("kind") not in NODE_KINDS:
            v.append({"object": "node", "issue": "bad_kind", "node_id": nid,
                      "evidence": node.get("kind")})
        if node.get("kind") == "source":
            source_nodes += 1
        nodes[nid] = {"pos": (float(pos[0]), float(pos[1])), "kind": node.get("kind")}
    if source_nodes != 1:
        v.append({"object": "top", "issue": f"source_node_count_{source_nodes}"})
    seen_edge_ids: set[str] = set()
    for edge in output["edges"]:
        for key in sorted(set(edge) - {"id", "u", "v", "polyline", "kind"}):
            v.append({"object": "edge", "issue": "invalid_field",
                      "edge_id": edge.get("id"), "field": key})
        eid = edge.get("id")
        if not isinstance(eid, str) or not eid:
            v.append({"object": "edge", "issue": "bad_id", "evidence": edge})
            continue
        if eid in seen_edge_ids:
            v.append({"object": "edge", "issue": "duplicate_id", "edge_id": eid})
        seen_edge_ids.add(eid)
        u, vv = edge.get("u"), edge.get("v")
        if u not in nodes or vv not in nodes:
            v.append({"object": "edge", "issue": "missing_node_ref", "edge_id": eid,
                      "u": u, "v": vv})
            continue
        if edge.get("kind") not in EDGE_KINDS:
            v.append({"object": "edge", "issue": "bad_kind", "edge_id": eid,
                      "evidence": edge.get("kind")})
        poly = edge.get("polyline")
        if not isinstance(poly, list) or len(poly) < 2:
            v.append({"object": "edge", "issue": "bad_polyline", "edge_id": eid})
            continue
        if any(not isinstance(p, (list, tuple)) or len(p) != 2 or not _finite(p)
               for p in poly):
            v.append({"object": "edge", "issue": "non_finite_polyline_point", "edge_id": eid})
            continue
        for p in poly:
            if isinstance(p[0], float) and len(repr(p[0]).split(".")[-1]) < decimal_places_min:
                pass  # 精度提示仅记录在评分器软指标，不在此判违规
        # 端点必须与节点坐标一致（拓扑 ID 一致 + 坐标容差）
        for end_key, end_pos in (("u", nodes[u]["pos"]), ("v", nodes[vv]["pos"])):
            p = poly[0] if end_key == "u" else poly[-1]
            if math.hypot(p[0] - end_pos[0], p[1] - end_pos[1]) > endpoint_tolerance_m:
                v.append({"object": "edge", "issue": "endpoint_mismatch", "edge_id": eid,
                          "node_id": u if end_key == "u" else vv,
                          "polyline_end": p, "node_pos": list(end_pos)})
    term = output.get("termination")
    if not isinstance(term, dict):
        v.append({"object": "termination", "issue": "missing_or_not_object"})
    else:
        if term.get("status") not in TERMINATION_STATUSES:
            v.append({"object": "termination", "issue": "bad_status",
                      "evidence": term.get("status")})
        if not isinstance(term.get("reason"), str):
            v.append({"object": "termination", "issue": "missing_reason"})
        unk = sorted(set(term.keys()) - TERMINATION_KEYS)
        for key in unk:
            v.append({"object": "termination", "issue": "invalid_field", "field": key})
    return v

def port_contract_exact(target: dict, output_attachment: dict, eps: float) -> bool:
    """端口例外匹配：冻结 ID、端点和精确轨迹逐点一致。"""
    frozen = target["fixed_attachment"]
    if output_attachment.get("kind") != "fixed_port_attachment":
        return False
    if output_attachment.get("u") != frozen["u"] or output_attachment.get("v") != frozen["v"]:
        return False
    a = frozen["polyline"]
    b = output_attachment.get("polyline") or []
    if len(a) != len(b):
        return False
    for pa, pb in zip(a, b):
        dx = pa[0] - pb[0]
        dy = pa[1] - pb[1]
        if math.hypot(dx, dy) > eps:
            return False
    return True

HARD_RULES = ("H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08")


def _node_map(output: dict) -> dict[str, dict]:
    return {n["id"]: {"pos": tuple(n["pos"]), "kind": n["kind"]} for n in output.get("nodes", [])}


def _edge_lines(output: dict) -> dict[str, LineString]:
    return {e["id"]: LineString([tuple(p) for p in e["polyline"]])
            for e in output.get("edges", [])}


def h01_structure(output: dict, rules: GeometryRules) -> dict:
    violations = validate_structure(output, rules.endpoint_equality_tolerance_m,
                                     rules.output_decimal_places_min)
    return {"passed": not violations, "violations": violations}


def h02_fidelity(output: dict, scene: dict, rules: GeometryRules) -> dict:
    violations: list[dict] = []
    tol = rules.endpoint_equality_tolerance_m
    eps = rules.geometry_epsilon_m
    nodes = _node_map(output)
    if output.get("scene_id") != scene["scene_id"]:
        violations.append({"issue": "scene_id_mismatch", "evidence": output.get("scene_id")})
    if output.get("coordinate_unit") != scene["coordinate_unit"]:
        violations.append({"issue": "coordinate_unit_mismatch",
                           "evidence": output.get("coordinate_unit")})
    src = scene["source"]
    src_node = nodes.get(src["id"])
    if src_node is None or src_node["kind"] != "source":
        violations.append({"issue": "source_node_missing_or_wrong_kind", "source_id": src["id"]})
    elif math.hypot(src_node["pos"][0] - src["pos"][0],
                    src_node["pos"][1] - src["pos"][1]) > tol:
        violations.append({"issue": "source_moved", "source_id": src["id"],
                           "output_pos": list(src_node["pos"])})
    edges = output.get("edges", [])
    edge_by_id = {e["id"]: e for e in edges}
    target_nodes = [n for n in nodes.values() if n["kind"] == "target"]
    port_nodes = [n for n in nodes.values() if n["kind"] == "port"]
    if len(target_nodes) != len(scene["targets"]):
        violations.append({"issue": "target_node_count_changed",
                           "expected": len(scene["targets"]), "got": len(target_nodes)})
    if len(port_nodes) != len(scene["targets"]):
        violations.append({"issue": "port_node_count_changed",
                           "expected": len(scene["targets"]), "got": len(port_nodes)})
    for target in scene["targets"]:
        tnode = nodes.get(target["id"])
        if tnode is None:
            violations.append({"issue": "target_missing", "target_id": target["id"]})
            continue
        if tnode["kind"] != "target":
            violations.append({"issue": "target_wrong_kind", "target_id": target["id"]})
        if math.hypot(tnode["pos"][0] - target["pos"][0],
                      tnode["pos"][1] - target["pos"][1]) > tol:
            violations.append({"issue": "target_moved", "target_id": target["id"],
                               "output_pos": list(tnode["pos"])})
        pnode = nodes.get(target["port_id"])
        if pnode is None:
            violations.append({"issue": "port_missing", "port_id": target["port_id"]})
        elif pnode["kind"] != "port":
            violations.append({"issue": "port_wrong_kind", "port_id": target["port_id"]})
        elif math.hypot(pnode["pos"][0] - target["port_pos"][0],
                        pnode["pos"][1] - target["port_pos"][1]) > tol:
            violations.append({"issue": "port_moved", "port_id": target["port_id"],
                               "output_pos": list(pnode["pos"])})
        fixed_id = f"fixed_port_{target['id']}"
        fed = edge_by_id.get(fixed_id)
        if fed is None:
            violations.append({"issue": "fixed_attachment_missing", "edge_id": fixed_id})
            continue
        frozen = dict(target["fixed_attachment"])
        frozen["id"] = fixed_id
        frozen["kind"] = "fixed_port_attachment"
        frozen["polyline"] = [tuple(p) for p in frozen["polyline"]]
        if not port_contract_exact(target, fed, eps) or fed.get("id") != fixed_id:
            violations.append({"issue": "fixed_attachment_modified", "edge_id": fixed_id,
                               "evidence": "id/endpoints/or exact trajectory differs from scene"})
    return {"passed": not violations, "violations": violations}


def h03_connectivity(output: dict, scene: dict) -> dict:
    violations: list[dict] = []
    nodes = _node_map(output)
    g = nx.Graph()
    g.add_nodes_from(nodes)
    for e in output.get("edges", []):
        if e.get("u") in nodes and e.get("v") in nodes:
            g.add_edge(e["u"], e["v"], edge_id=e["id"])
    source_id = scene["source"]["id"]
    if source_id not in g:
        violations.append({"issue": "source_node_absent", "source_id": source_id})
        return {"passed": False, "violations": violations, "components": len(list(nx.connected_components(g))),
                "unreachable_targets": [t["id"] for t in scene["targets"]]}
    src_comp = set(nx.node_connected_component(g, source_id))
    components = list(nx.connected_components(g))
    unreachable = []
    for target in scene["targets"]:
        if target["port_id"] not in src_comp:
            unreachable.append(target["id"])
    if len(components) != 1:
        extra = sorted(
            (sorted(c)[:5] for c in components if source_id not in c),
            key=lambda c: c[0])
        violations.append({"issue": "extra_components", "n_components": len(components),
                           "extra_component_examples": extra})
    if unreachable:
        violations.append({"issue": "targets_unreachable", "target_ids": unreachable})
    return {"passed": not violations, "violations": violations,
            "components": len(components), "unreachable_targets": unreachable}


def h04_structure_graph(output: dict, rules: GeometryRules) -> dict:
    violations: list[dict] = []
    eps = rules.geometry_epsilon_m
    nodes = _node_map(output)
    g = nx.Graph()
    g.add_nodes_from(nodes)
    pair_edges: dict[frozenset, list[str]] = {}
    for e in output.get("edges", []):
        u, v = e.get("u"), e.get("v")
        if u not in nodes or v not in nodes:
            continue
        g.add_edge(u, v, edge_id=e["id"])
        pair_edges.setdefault(frozenset((u, v)), []).append(e["id"])
        if u == v:
            violations.append({"issue": "self_loop", "edge_id": e["id"]})
        pts = [tuple(p) for p in e.get("polyline", [])]
        if len(pts) >= 2 and polyline_length(pts) <= eps:
            violations.append({"issue": "zero_length_edge", "edge_id": e["id"]})
    for pair, eids in sorted(pair_edges.items(), key=lambda kv: sorted(kv[1])):
        if len(eids) > 1:
            violations.append({"issue": "duplicate_edges", "node_pair": sorted(pair),
                               "edge_ids": sorted(eids)})
    # 环检测（DFS 回边，确定性）
    seen: set[str] = set()
    for start in sorted(g.nodes()):
        if start in seen:
            continue
        stack: list[tuple[str, str | None, dict]] = [(start, None, {})]
        while stack:
            node, prev, path = stack.pop()
            if node in path:
                cycle_nodes = [node]
                cur = prev
                while cur is not None and cur != node:
                    cycle_nodes.append(cur)
                    cur = path[cur]
                if len(cycle_nodes) >= 3:
                    violations.append({"issue": "cycle", "node_path": list(reversed(cycle_nodes))})
                continue
            if node in seen:
                continue
            seen.add(node)
            new_path = dict(path)
            new_path[node] = prev
            for nb in sorted(g.neighbors(node)):
                if nb == prev:
                    continue
                stack.append((nb, node, new_path))
    return {"passed": not violations, "violations": violations}


def h05_clearance(output: dict, scene: dict, rules: GeometryRules) -> dict:
    """净距/穿墙检查。豁免只匹配冻结 ID/端点/精确轨迹，且仅对所属建筑。"""
    violations: list[dict] = []
    clearance = rules.clearance_m
    eps = rules.geometry_epsilon_m
    dlimit = clearance - eps
    polys = {}
    for ob in scene["obstacles"]:
        from shapely.geometry import Polygon
        polys[ob["id"]] = Polygon(ob["points"])
    owner_of_target = {t["id"]: t["owner_obstacle_id"] for t in scene["targets"]}
    for e in output.get("edges", []):
        ls = LineString([tuple(p) for p in e.get("polyline", [])])
        # 精确豁免判定：边 ID、端点、轨迹与冻结合同逐点一致
        exempt_owner_ids: set[str] = set()
        if e.get("kind") == "fixed_port_attachment":
            tid = None
            if e.get("id", "").startswith("fixed_port_"):
                tid = e["id"][len("fixed_port_"):]
            target = next((t for t in scene["targets"] if t["id"] == tid), None)
            if target is not None and port_contract_exact(target, e, eps):
                declared_owners = target.get("owner_obstacle_ids")
                if (target.get("fixed_attachment_contract")
                        == "component_union_explicit_port_v1"
                        and isinstance(declared_owners, list)):
                    exempt_owner_ids.update(str(owner) for owner in declared_owners)
                else:
                    owner = owner_of_target.get(tid)
                    if owner is not None:
                        exempt_owner_ids.add(owner)
        for oid, poly in polys.items():
            if oid in exempt_owner_ids:
                continue
            d = ls.distance(poly)
            if d < dlimit:
                violations.append({
                    "issue": "clearance_violation", "edge_id": e.get("id"),
                    "obstacle_id": oid, "distance_m": round(d, 9),
                    "required_m": clearance,
                })
    return {"passed": not violations, "violations": violations}


def h06_intersections(output: dict, rules: GeometryRules) -> dict:
    """无未节点化交叉/假接通；共线重叠也检查。"""
    violations: list[dict] = []
    lines = _edge_lines(output)
    edges_by_id = {e["id"]: e for e in output.get("edges", [])}
    ids = sorted(lines)
    tree = STRtree([lines[i] for i in ids]) if ids else None
    for pos, eid1 in enumerate(ids):
        e1 = edges_by_id[eid1]
        ls1 = lines[eid1]
        cands = tree.query(ls1, predicate="intersects") if tree else []
        for pos2 in cands:
            if pos2 <= pos:
                continue
            eid2 = ids[pos2]
            e2 = edges_by_id[eid2]
            shared = ({e1["u"], e1["v"]} & {e2["u"], e2["v"]})
            inter = ls1.intersection(lines[eid2])
            if inter.is_empty:
                continue
            if inter.geom_type == "Point":
                pt = (inter.x, inter.y)
                if shared:
                    ok = False
                    for nid in shared:
                        pos_n = None
                        # 通过边端点坐标确定共享节点位置
                        for e in (e1, e2):
                            for ep, nkey in ((e["polyline"][0], e["u"]),
                                             (e["polyline"][-1], e["v"])):
                                if nkey == nid:
                                    pos_n = tuple(ep)
                        if pos_n and math.hypot(pos_n[0] - pt[0], pos_n[1] - pt[1]) <= 1e-6:
                            ok = True
                    if ok:
                        continue
                violations.append({"issue": "unnoded_intersection", "edge_ids": [eid1, eid2],
                                   "point": [round(pt[0], 6), round(pt[1], 6)]})
            elif inter.geom_type == "LineString":
                violations.append({"issue": "collinear_overlap", "edge_ids": [eid1, eid2],
                                   "overlap_length_m": round(inter.length, 6)})
            else:  # MultiPoint / GeometryCollection 等
                for sub in getattr(inter, "geoms", [inter]):
                    if sub.geom_type == "Point":
                        violations.append({"issue": "unnoded_intersection",
                                           "edge_ids": [eid1, eid2],
                                           "point": [round(sub.x, 6), round(sub.y, 6)]})
                    elif sub.geom_type == "LineString":
                        violations.append({"issue": "collinear_overlap",
                                           "edge_ids": [eid1, eid2],
                                           "overlap_length_m": round(sub.length, 6)})
    return {"passed": not violations, "violations": violations}


def h07_domain(output: dict, scene: dict, rules: GeometryRules) -> dict:
    violations: list[dict] = []
    x0, y0, x1, y1 = scene["domain_bbox"]
    eps = rules.geometry_epsilon_m
    for e in output.get("edges", []):
        for p in e.get("polyline", []):
            if (p[0] < x0 - eps or p[0] > x1 + eps or p[1] < y0 - eps or p[1] > y1 + eps):
                violations.append({"issue": "out_of_domain", "edge_id": e.get("id"),
                                   "point": [round(float(p[0]), 6), round(float(p[1]), 6)]})
    return {"passed": not violations, "violations": violations}


def h08_angles(output: dict, rules: GeometryRules) -> dict:
    """非固定接入口连接处不出现 <40° 夹角（45°±5 硬下限）。"""
    violations: list[dict] = []
    min_angle = rules.minimum_junction_ray_angle_deg - rules.angle_tolerance_deg
    edges = {e["id"]: e for e in output.get("edges", [])}
    nodes = _node_map(output)
    incident: dict[str, list[tuple[str, tuple[float, float], bool]]] = {}
    for eid, e in sorted(edges.items()):
        poly = [tuple(p) for p in e["polyline"]]
        is_fixed = e.get("kind") == "fixed_port_attachment"
        if e.get("u") in nodes and len(poly) >= 2:
            ray = (poly[1][0] - poly[0][0], poly[1][1] - poly[0][1])
            incident.setdefault(e["u"], []).append((eid, ray, is_fixed))
        if e.get("v") in nodes and len(poly) >= 2:
            ray = (poly[-2][0] - poly[-1][0], poly[-2][1] - poly[-1][1])
            incident.setdefault(e["v"], []).append((eid, ray, is_fixed))
    for nid in sorted(incident):
        rays = incident[nid]
        for i in range(len(rays)):
            for j in range(i + 1, len(rays)):
                eid_a, ra, fixed_a = rays[i]
                eid_b, rb, fixed_b = rays[j]
                if fixed_a or fixed_b:
                    continue  # 任一射线为固定接入口段 → 该射线对豁免
                ang = angle_between_rays_deg(ra, rb)
                if ang < min_angle:
                    violations.append({"issue": "sharp_junction_angle",
                                       "node_id": nid, "edge_ids": [eid_a, eid_b],
                                       "angle_deg": round(ang, 6),
                                       "min_allowed_deg": round(min_angle, 6)})
    # 折线内部转点
    for eid, e in sorted(edges.items()):
        if e.get("kind") == "fixed_port_attachment":
            continue  # 固定接入口段整体豁免
        poly = [tuple(p) for p in e["polyline"]]
        for k in range(1, len(poly) - 1):
            r1 = (poly[k - 1][0] - poly[k][0], poly[k - 1][1] - poly[k][1])
            r2 = (poly[k + 1][0] - poly[k][0], poly[k + 1][1] - poly[k][1])
            ang = angle_between_rays_deg(r1, r2)
            if ang < min_angle:
                violations.append({"issue": "sharp_polyline_vertex_angle",
                                   "edge_id": eid, "vertex_index": k,
                                   "point": [round(poly[k][0], 6), round(poly[k][1], 6)],
                                   "angle_deg": round(ang, 6),
                                   "min_allowed_deg": round(min_angle, 6)})
    return {"passed": not violations, "violations": violations}



def check(t,s):
    r=GeometryRules()
    first=h01_structure(t,r)
    if not first['passed']:
        return {'H01':first}
    return dict(zip(HARD_RULES,[first,h02_fidelity(t,s,r),h03_connectivity(t,s),
        h04_structure_graph(t,r),h05_clearance(t,s,r),h06_intersections(t,r),
        h07_domain(t,s,r),h08_angles(t,r)]))
