"""Small visibility-graph baselines. All distances in metres."""
import math
import networkx as nx
from shapely.geometry import LineString, Polygon, MultiPolygon, box
from shapely.ops import unary_union

def build(scene, method='astar'):
    terminals = {'source':scene['source']['pos']}
    terminals.update({t['port_id']:t['port_pos'] for t in scene['targets']})
    pts = dict(terminals)
    domain = box(*scene['domain_bbox'])
    blocks = unary_union([Polygon(o['points']).buffer(0) for o in scene['obstacles']])
    hull = blocks.buffer(.32, join_style=2)
    for part in getattr(hull,'geoms',[hull]):
        for ring in [part.exterior,*part.interiors]:
            for p in list(ring.coords)[:-1]:
                if domain.covers(__import__('shapely').Point(p)):
                    pts['v'+str(len(pts))] = list(p)
    g = nx.Graph()
    g.add_nodes_from(pts)
    import shapely
    forbidden = blocks.buffer(.30)
    shapely.prepare(forbidden)
    keys = list(pts)
    for i,a in enumerate(keys):
        near = sorted(keys[:i]+keys[i+1:],key=lambda b: math.dist(pts[a],pts[b]))
        for b in near[:32]:
            if g.has_edge(a,b) or pts[a]==pts[b]: continue
            edge = LineString([pts[a],pts[b]])
            if forbidden.intersects(edge): continue
            weight = edge.length
            if method=='ca_astar':
                x,y = pts[a]; u,v = pts[b]
                angle = math.atan2(y-v,x-u)
                weight *= 1+.5*abs(math.sin(4*angle))
            g.add_edge(a,b,weight=weight)
    graph = g.subgraph(nx.node_connected_component(g,'source'))
    reachable = [k for k in terminals if k in graph]
    tree = nx.Graph()
    tree.add_nodes_from(terminals)
    if method=='steiner_kou' and len(reachable)>1:
        tree.add_edges_from(nx.algorithms.approximation.steiner_tree(graph,reachable,method='kou').edges)
    else:
        for end in reachable[1:]:
            path = (nx.dijkstra_path(graph,'source',end) if method=='dijkstra' else
                    nx.astar_path(graph,'source',end,heuristic=lambda a,b:math.dist(pts[a],pts[b])))
            nx.add_path(tree,path)
    nodes = [dict(id=k,pos=pts[k],kind='source' if k=='source' else
                  'port' if k in terminals else 'junction') for k in tree]
    edges = [dict(id=f'e{i}',u=a,v=b,polyline=[pts[a],pts[b]],kind='network')
             for i,(a,b) in enumerate(nx.minimum_spanning_tree(tree).edges)]
    for t in scene['targets']:
        nodes.append(dict(id=t['id'],pos=t['pos'],kind='target'))
        edges.append(dict(**t['fixed_attachment'],id='fixed_port_'+t['id'],kind='fixed_port_attachment'))
    return dict(schema='cad_network_output_v1',scene_id=scene['scene_id'],source_id='source',
                coordinate_unit='m',nodes=nodes,edges=edges,
                termination=dict(status='completed' if len(reachable)==len(terminals) else 'no_safe_solution',
                                 reason='visibility graph'))

