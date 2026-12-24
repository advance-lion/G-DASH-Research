"""Recompute archived results without calling any model."""
import csv
import json
import statistics
from pathlib import Path
from checks import check
from quality import measure

ROOT = Path(__file__).parent

def load(path):
    return json.loads(path.read_bytes())

def compare(row):
    folder = ROOT / 'data' / row['scene']
    t = load(folder / row['file'])
    s = load(folder / 'scene.json')
    hard = check(t, s)
    failed = [k for k,v in hard.items() if not v['passed']]
    q = measure(t,s)[0]['quality_score']
    expected = float(row['Q']) if row['Q'] else None
    if (not failed) != (row['hard_pass']=='true') or (
            q != expected and (None in (q, expected) or abs(q-expected)>1e-5)):
        return (row['scene'],row['file'],failed,q,expected)

if __name__ == '__main__':
    from concurrent.futures import ProcessPoolExecutor
    with (ROOT/'results.csv').open() as f:
        rows = list(csv.DictReader(f))
    for method in sorted({r['method'] for r in rows}):
        group = [r for r in rows if r['method']==method and r['scene']!='S01']
        scores = [float(r['Q']) for r in group if r['Q']]
        print(method, sum(r['hard_pass']=='true' for r in group), '/', len(group),
              'Q', round(statistics.mean(scores),2) if scores else 'NA')
    files = [r for r in rows if r['file']]
    with ProcessPoolExecutor(max_workers=4) as pool:
        errors = list(filter(None,pool.map(compare,files)))
    print(len(files), 'topologies checked;', len(errors), 'differences')
    for err in errors:
        print(err)
    raise SystemExit(bool(errors))
