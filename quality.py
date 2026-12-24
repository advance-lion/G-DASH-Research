from __future__ import annotations

import argparse
import bisect
import hashlib
import itertools
import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from shapely import STRtree
from shapely.geometry import LineString, Point

@dataclass(frozen=True)
class Config:
    angle_tolerance_deg: float = 5.0
    wall_radius_m: float = 10.0
    wall_sample_step_m: float = 0.5
    short_bend_run_m: float = 2.0
    minimum_wall_coverage: float = 0.5
    epsilon_m: float = 1e-7
    epsilon_deg: float = 1e-7


def angle(a, b):
    return math.degrees(math.atan2(abs(a[0]*b[1]-a[1]*b[0]), a[0]*b[0]+a[1]*b[1]))


def vector(a, b):
    return (b[0]-a[0], b[1]-a[1])


def axial_error(a, b):
    value = angle(a, b)
    return min(value, 180.0-value)


def segment_graph(topology):
    pos = {n["id"]: tuple(n["pos"]) for n in topology["nodes"]}
    adjacency = defaultdict(list)
    segments = []
    skipped = []
    for edge in topology["edges"]:
        if edge.get("kind") == "fixed_port_attachment":
            continue
        vertices = [edge["u"]]
        for index, point in enumerate(edge["polyline"][1:-1], 1):
            nid = (edge["id"], index)
            if nid in pos:
                raise ValueError("Synthetic vertex collision")
            pos[nid] = tuple(point)
            vertices.append(nid)
        vertices.append(edge["v"])
        for u, v in zip(vertices, vertices[1:]):
            length = math.dist(pos[u], pos[v])
            if length <= 1e-9:
                skipped.append({"parent_edge_id": edge["id"], "u": str(u), "v": str(v)})
                continue
            sid = len(segments)
            segments.append({"u": u, "v": v, "length": length, "parent_edge_id": edge["id"]})
            adjacency[u].append(sid)
            adjacency[v].append(sid)
    return pos, segments, adjacency, skipped


def other(segment, node):
    return segment["v"] if segment["u"] == node else segment["u"]


def trace_terminal(node, segments, adjacency, protected):
    """Read-only role inference: terminal to first junction/protected terminal."""
    if len(adjacency[node]) != 1:
        return set()
    current, sid = node, adjacency[node][0]
    used = set()
    while sid not in used:
        used.add(sid)
        current = other(segments[sid], current)
        if current in protected or len(adjacency[current]) != 2:
            break
        sid = next(s for s in adjacency[current] if s != sid)
    return used


def chains_of_graph(segments, adjacency, protected):
    """Decompose at real junctions/terminals, independent of degree-2 splits."""
    visited = set()
    chains = []
    starts = [node for node in adjacency if len(adjacency[node]) != 2 or node in protected]
    for start in starts + list(adjacency):
        for first in adjacency[start]:
            if first in visited:
                continue
            nodes, sids = [start], []
            current, sid = start, first
            while sid not in visited:
                visited.add(sid)
                sids.append(sid)
                current = other(segments[sid], current)
                nodes.append(current)
                if current == start or current in protected or len(adjacency[current]) != 2:
                    break
                sid = next(s for s in adjacency[current] if s != sid)
            chains.append((nodes, sids))
    assert len(visited) == len(segments)
    return chains


def wall_samples(scene, segments, pos, main_ids, step):
    walls = []
    wall_lengths = []
    wall_vectors = []
    for obstacle in scene["obstacles"]:
        points = obstacle["points"]
        for a, b in zip(points, points[1:]+points[:1]):
            length = math.dist(a, b)
            if length <= 1e-9:
                continue
            walls.append(LineString([a, b])); wall_lengths.append(length); wall_vectors.append(vector(a,b))
    if not walls:
        return []
    tree = STRtree(walls)
    records = []
    core = [segments[sid] for sid in sorted(main_ids)]
    core_adj = defaultdict(list)
    for sid, seg in enumerate(core):
        core_adj[seg["u"]].append(sid); core_adj[seg["v"]].append(sid)
    # Sample at uniform arclength along complete structural chains. Sampling
    # restarts at junctions, not at arbitrary original edge subdivisions.
    for chain_index, (nodes, sids) in enumerate(chains_of_graph(core, core_adj, set())):
        cumulative = [0.]
        for sid in sids:
            cumulative.append(cumulative[-1]+core[sid]["length"])
        length = cumulative[-1]
        count = max(1, math.ceil(length/step-1e-10))
        for i in range(count):
            arclength = (i+.5)*length/count
            j = min(len(sids)-1,bisect.bisect_right(cumulative,arclength)-1)
            a,b = pos[nodes[j]],pos[nodes[j+1]]
            t = (arclength-cumulative[j])/core[sids[j]]["length"]
            p = Point(a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1]))
            matches, distances = tree.query_nearest(p, return_distance=True, all_matches=True)
            # Method-independent tie break: prefer the longest equally near
            # wall segment; final index refers only to the frozen scene.
            index = min((int(k) for k in matches), key=lambda k: (-wall_lengths[k], k))
            records.append({"chain_index": chain_index, "sample_index": i,
                            "length_weight_m": length/count,
                            "distance_m": float(min(distances)),
                            "parallel_error_deg": axial_error(vector(a,b), wall_vectors[index]),
                            "sample_pos": [float(p.x), float(p.y)]})
    return records


def measure(topology, scene, config=Config(), *, cached_walls=None,
            overlay_evidence=False):
    pos, segments, adjacency, skipped = segment_graph(topology)
    source = scene["source"]["id"]
    ports = {t["port_id"] for t in scene["targets"]}
    protected = ports | {source}
    total_length = sum(s["length"] for s in segments)
    if total_length <= 0:
        raise ValueError("No routed geometry")

    # A: all internal bends and multiway ray pairs. Collinear degree-two
    # subdivisions do not create scoring opportunities.
    opportunities, nonstandard, bend_nodes = [], [], set()
    for node, incident in adjacency.items():
        rays = [vector(pos[node], pos[other(segments[sid], node)]) for sid in incident]
        if len(rays) == 2:
            alpha = angle(*rays)
            if 180-alpha <= config.angle_tolerance_deg+config.epsilon_deg:
                continue
            bend_nodes.add(node)
        for left, right in itertools.combinations(rays, 2):
            alpha = angle(left, right)
            error = min(abs(alpha-standard) for standard in (45.,90.,135.,180.))
            item = {"node": str(node), "pos": pos[node], "ray_angle_deg": alpha, "standard_error_deg": error}
            opportunities.append(item)
            if error > config.angle_tolerance_deg+config.epsilon_deg:
                nonstandard.append(item)
    q_angle = 100*(1-len(nonstandard)/len(opportunities)) if opportunities else 100.

    # P: the routed approach immediately outside each frozen building port.
    # Fixed attachment geometry is excluded. The source is never a building.
    port_records = []
    for target in scene["targets"]:
        port = target["port_id"]
        normal = target.get("normal_outward")
        if normal is None:
            raise ValueError("Missing frozen building-wall normal")
        errors = [axial_error(vector(pos[port],pos[other(segments[sid],port)]),normal) for sid in adjacency.get(port,[])]
        compliant = len(errors)==1 and errors[0] <= config.angle_tolerance_deg+config.epsilon_deg
        port_records.append({"target_id": target["id"], "port_id": port, "approach_errors_deg": errors,
                             "unique_approach": len(errors)==1, "compliant": compliant})
    q_port = 100*sum(p["compliant"] for p in port_records)/len(port_records) if port_records else None

    # W: structural role inference for the prototype, not the generator's own
    # labels. Separate terminal branches and the source lead-in from the core.
    branch_ids = set().union(*(trace_terminal(p,segments,adjacency,protected) for p in ports)) if ports else set()
    source_ids = trace_terminal(source,segments,adjacency,protected)
    main_ids = set(range(len(segments))) - branch_ids - source_ids
    main_length = sum(segments[s]["length"] for s in main_ids)
    samples = cached_walls if cached_walls is not None else wall_samples(scene,segments,pos,main_ids,config.wall_sample_step_m)
    eligible = [p for p in samples if p["distance_m"] <= config.wall_radius_m+config.epsilon_m]
    nearby_length = sum(p["length_weight_m"] for p in eligible)
    parallel_length = sum(p["length_weight_m"] for p in eligible if p["parallel_error_deg"] <= config.angle_tolerance_deg+config.epsilon_deg)
    wall_coverage = nearby_length/main_length if main_length else 0.
    q_wall = 100*parallel_length/nearby_length if nearby_length else None

    # R: union of short runs bounded by actual bends plus unserved leaf chains.
    # This is length-based, and never penalizes merely adding collinear nodes.
    fragmented_ids, unused_tail_ids = set(), set()
    short_run_records, tail_chain_records = [], []
    short_runs = 0
    for nodes, sids in chains_of_graph(segments,adjacency,protected):
        is_cycle = nodes[-1] == nodes[0]
        indices = [i for i,node in enumerate(nodes[:-1] if is_cycle else nodes) if node in bend_nodes]
        pairs = list(zip(indices,indices[1:]))
        if is_cycle and len(indices)>1:
            pairs.append((indices[-1],indices[0]+len(sids)))
        for a,b in pairs:
            run = [sids[i % len(sids)] for i in range(a,b)]
            length = sum(segments[i]["length"] for i in run)
            if length < config.short_bend_run_m-config.epsilon_m:
                fragmented_ids.update(run); short_runs += 1
                if overlay_evidence:
                    short_run_records.append({
                        "run_index": short_runs, "length_m": length,
                        "lines": [[list(pos[segments[sid]["u"]]), list(pos[segments[sid]["v"]])]
                                  for sid in run]})
    seen_tail_chains = set()
    for node in adjacency:
        if len(adjacency[node]) == 1 and node not in protected:
            chain = trace_terminal(node,segments,adjacency,protected)
            unused_tail_ids.update(chain)
            key = tuple(sorted(chain))
            if overlay_evidence and key and key not in seen_tail_chains:
                seen_tail_chains.add(key)
                tail_chain_records.append({
                    "chain_index": len(tail_chain_records)+1, "terminal_node": str(node),
                    "length_m": sum(segments[sid]["length"] for sid in chain),
                    "lines": [[list(pos[segments[sid]["u"]]), list(pos[segments[sid]["v"]])]
                              for sid in sorted(chain)]})
    bad_run_ids = fragmented_ids | unused_tail_ids
    bad_run_length = sum(segments[s]["length"] for s in bad_run_ids)
    q_regular = 100*(1-bad_run_length/total_length)

    components = {"standard_angle":q_angle,"wall_parallel":q_wall,"normal_entry":q_port,"nonfragmented_served_route":q_regular}
    score = sum(components.values())/4 if all(v is not None for v in components.values()) and wall_coverage>=config.minimum_wall_coverage else None
    evidence = {"nonstandard_angles":nonstandard,"building_entries":port_records,
                "zero_length_segments_excluded":skipped}
    if overlay_evidence:
        def segment_lines(ids):
            return [[list(pos[segments[sid]["u"]]), list(pos[segments[sid]["v"]])]
                    for sid in sorted(ids)]
        evidence["short_fragment_lines"] = segment_lines(fragmented_ids)
        evidence["unserved_tail_lines"] = segment_lines(unused_tail_ids)
        evidence["short_fragment_runs"] = short_run_records
        evidence["unserved_tail_chains"] = tail_chain_records
    result = {
        "quality_score":score,"components":components,
        "counts":{"angle_opportunities":len(opportunities),"nonstandard_angle_pairs":len(nonstandard),
                  "building_ports":len(port_records),"normal_entries":sum(p["compliant"] for p in port_records),
                  "short_interbend_runs":short_runs,"skipped_zero_length_segments":len(skipped)},
        "lengths_m":{"routed":total_length,"inferred_core":main_length,"wall_evaluated":nearby_length,
                     "wall_parallel":parallel_length,"short_interbend_runs":sum(segments[s]["length"] for s in fragmented_ids),
                     "unserved_leaf_chains":sum(segments[s]["length"] for s in unused_tail_ids),"union_irregular":bad_run_length},
        "wall_coverage":wall_coverage,
        "evidence":evidence,
    }
    return result, samples


