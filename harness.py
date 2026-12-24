"""Public example: global scheduling, local proposals and atomic validation."""
import argparse
import base64
import io
import json
import math
import os
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen
from itertools import combinations
import networkx as nx
from PIL import Image, ImageDraw
from shapely.geometry import box, LineString, Polygon
from audit import ROOT, load
from checks import check
from quality import measure
from draft import build

def render(scene, graph, region):
    x,y,u,v = region.bounds
    scale = 730 / max(u-x,v-y,1)
    def pixels(line):
        return [(20+(a-x)*scale,20+(v-b)*scale) for a,b in line]
    image = Image.new('RGB',(770,770),'white')
    draw = ImageDraw.Draw(image)
    for obstacle in scene['obstacles']:
        draw.polygon(pixels(obstacle['points']),fill='#dce2e6')
    for line in graph.get('segments',[]) or [e['polyline'] for e in graph.get('edges',[])]:
        draw.line(pixels(line),fill='#1265ac',width=3)
    for t in scene['targets']+[scene['source']]:
        draw.ellipse(tuple(c+d for d in [-4,4] for c in pixels([t['pos']])[0]),fill='#bc4023')
    return image

def ask(text, images=()):
    if os.environ.get('GDASH_BACKEND') == 'codex-sdk':
        pngs = []
        for image in images:
            buf = io.BytesIO()
            image.save(buf, format='PNG')
            pngs.append(base64.b64encode(buf.getvalue()).decode('ascii'))
        reply = subprocess.run(
            ['node', str(ROOT / 'codex_bridge.mjs')],
            input=json.dumps(dict(text=text, images=pngs)).encode(),
            stdout=subprocess.PIPE, timeout=145, check=True)
        return json.loads(reply.stdout)
    # Only send explicitly requested public examples to a configured endpoint.
    endpoint = os.environ['MODEL_URL']
    if not endpoint.startswith('https://'):
        raise ValueError('Use an HTTPS chat completions endpoint')
    content = [{'type':'text','text':text}]
    for image in images:
        buf = io.BytesIO()
        image.save(buf,format='PNG')
        content.append({'type':'image_url','image_url':{'url':'data:image/png;base64,'+
                        base64.b64encode(buf.getvalue()).decode()}})
    body = dict(model=os.environ['MODEL_ID'],messages=[dict(role='user',content=content if images else text)])
    req = Request(endpoint,data=json.dumps(body).encode(),headers={
        'Authorization':'Bearer '+os.environ['MODEL_TOKEN'],'Content-Type':'application/json'})
    with urlopen(req,timeout=90) as res:
        return json.loads(json.load(res)['choices'][0]['message']['content'])

def evaluate(scene,graph):
    checks = check(graph,scene)
    bad = {k:v['violations'] for k,v in checks.items() if not v['passed']}
    score = None if 'H01' in bad else measure(graph,scene)[0]['quality_score']
    return bad,score

def schedule(graph,bad):
    affected = set()
    for group in bad.values():
        for v in group:
            affected.update(v.get('edge_ids',[]))
            affected.add(v.get('edge_id'))
    edges = {e['id']:e for e in graph['edges'] if e['kind']=='network'}
    rois = {k:box(*LineString(e['polyline']).bounds).buffer(2).envelope
            for k,e in edges.items() if k in affected}
    conflicts = nx.Graph()
    conflicts.add_nodes_from(rois)
    for a,b in combinations(rois,2):
        if rois[a].intersects(rois[b]):
            conflicts.add_edge(a,b)
    colors = nx.coloring.greedy_color(conflicts)
    for k in sorted(colors,key=colors.get):
        yield edges[k],rois[k]

def proposals(scene,graph,edge,region,model,issues):
    a,b = edge['polyline'][0],edge['polyline'][-1]
    if model:
        context = dict(violations=issues,bounds=region.bounds,edge=edge,
            buildings=[o['points'] for o in scene['obstacles'] if Polygon(o['points']).intersects(region)],
            pipes=[e['polyline'] for e in graph['edges'] if LineString(e['polyline']).intersects(region)])
        points = ask('Return only JSON {"bends":[[x,y],...]} with interior bends for this edge. '
                     'Stay in bounds, avoid crossings, clear buildings by 0.3 m, prefer right angles. '
                     +json.dumps(context))['bends']
        if len(points)<=12 and all(len(p)==2 and all(math.isfinite(c) for c in p) for p in points):
            yield [a,*points,b]

def repair(scene,graph,limit,model=False,visual=False):
    bad,score = evaluate(scene,graph)
    if not bad or not model: return graph
    for index,(edge,region) in enumerate(schedule(graph,bad)):
        if index>=limit: break
        issues = [dict(v,check=k) for k,items in bad.items() for v in items
                  if edge['id']==v.get('edge_id') or edge['id'] in v.get('edge_ids',[])]
        if not issues: continue
        for line in proposals(scene,graph,edge,region,model,issues):
            if line==edge['polyline'] or not region.covers(LineString(line)):continue
            trial = dict(graph,edges=[dict(e,polyline=line) if e['id']==edge['id'] else e for e in graph['edges']])
            errors,q = evaluate(scene,trial)
            if errors or q is None:continue
            if visual and ask('Is layout two preferable for pipe routing? Return JSON {"accept":true} or {"accept":false}.',
                              [render(scene,g,region) for g in (graph,trial)]).get('accept') is not True:continue
            return trial
    return graph

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('scene',choices=[f'S{i:02}' for i in range(1,10)])
    source = ap.add_mutually_exclusive_group()
    source.add_argument('--input',help='Explicit archived JSON file, e.g. draft.json')
    source.add_argument('--build',default='astar',choices=['astar','dijkstra','ca_astar','steiner_kou'])
    ap.add_argument('--limit',type=int,default=0)
    ap.add_argument('--model',action='store_true')
    ap.add_argument('--visual',action='store_true')
    args = ap.parse_args()
    d = ROOT/'data'/args.scene
    s = load(d/'scene.json')
    t = load(d/args.input) if args.input else build(s,args.build)
    out = ROOT/'runs'/args.scene
    out.mkdir(exist_ok=True,parents=True)
    if 'edges' in t:
        (out/'initial.json').write_text(json.dumps(t))
        if args.limit>0:t=repair(s,t,args.limit,args.model,args.visual)
        bad,q = evaluate(s,t)
        print('Failed checks:',list(bad),'Q:',q)
        (out/'network.json').write_text(json.dumps(t))
    render(s,t,box(*s['domain_bbox'])).save(out/'view.png')
