#!/usr/bin/env python3
"""Summarize monitor-power.sh logs: per-node peak/mean of each power rail, and the cluster total.

usage: power_summary.py <out-dir> [--nodes 01,02,...] [--from EPOCH] [--to EPOCH] [--phases phases.txt]
phases.txt lines: "<name> <start-epoch> <end-epoch>" (e.g. written by the measuring script) -> per-phase tables.

Cluster total: samples are grouped into 1 s bins (node clocks are only NTP-aligned); per bin, the max of each
node is summed. "peak" = max over bins (slightly conservative), "mean" = mean of per-bin sums of node means.
"""
import argparse, json, pathlib, re, statistics, sys
from collections import defaultdict

ap = argparse.ArgumentParser()
ap.add_argument('dir'); ap.add_argument('--nodes'); ap.add_argument('--from', dest='t0', type=float)
ap.add_argument('--to', dest='t1', type=float); ap.add_argument('--phases')
a = ap.parse_args()
d = pathlib.Path(a.dir)
rail = re.compile(r'(VDD_[A-Z_0-9]+) (\d+)mW/(\d+)mW')

data = {}  # node -> list of (t, {rail: mW})
for p in sorted(d.glob('power-*.log')):
    node = p.stem.split('-')[1]
    if a.nodes and node not in a.nodes.split(','):
        continue
    rows = []
    for line in p.read_text(errors='replace').splitlines():
        parts = line.split(' ', 1)
        try:
            t = float(parts[0])
        except (ValueError, IndexError):
            continue
        r = {k: int(cur) for k, cur, _ in rail.findall(line)}
        if r:
            rows.append((t, r))
    data[node] = rows

def table(t0, t1):
    out = {'nodes': {}, 'cluster': {}}
    bins = defaultdict(lambda: defaultdict(list))
    for node, rows in data.items():
        sel = [(t, r) for t, r in rows if (t0 is None or t >= t0) and (t1 is None or t <= t1)]
        if not sel:
            continue
        rails = sorted({k for _, r in sel for k in r})
        out['nodes'][node] = {k: dict(peak=max(r.get(k, 0) for _, r in sel),
                                      mean=round(statistics.mean(r.get(k, 0) for _, r in sel))) for k in rails}
        out['nodes'][node]['samples'] = len(sel)
        for t, r in sel:
            bins[int(t)][node].append(r.get('VDD_IN', 0))
    full = [b for b in bins.values() if len(b) == len(out['nodes'])]
    if full:
        out['cluster'] = dict(VDD_IN_peak=max(sum(max(v) for v in b.values()) for b in full),
                              VDD_IN_mean=round(statistics.mean(sum(statistics.mean(v) for v in b.values()) for b in full)),
                              seconds=len(full))
    return out

phases = [('all', a.t0, a.t1)]
if a.phases:
    phases += [(n, float(s), float(e)) for n, s, e in (l.split() for l in open(a.phases) if l.strip())]
res = {name: table(s, e) for name, s, e in phases}
json.dump(res, open(d / 'power-summary.json', 'w'), indent=1)
for name, r in res.items():
    print(f'== {name}')
    for node, x in r['nodes'].items():
        vin = x.get('VDD_IN', {})
        other = ' '.join(f"{k[4:]} {v['peak']}/{v['mean']}" for k, v in x.items() if k not in ('VDD_IN', 'samples'))
        print(f"  {node}: VDD_IN peak {vin.get('peak')} mW, mean {vin.get('mean')} mW  ({other}; n={x['samples']})")
    if r['cluster']:
        c = r['cluster']
        print(f"  total: VDD_IN peak {c['VDD_IN_peak']} mW, mean {c['VDD_IN_mean']} mW over {c['seconds']} s")
