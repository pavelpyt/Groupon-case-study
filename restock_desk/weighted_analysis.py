"""Compare called/ worked vs no recorded human activity using identical band weights."""
import argparse
import csv
from collections import defaultdict
from statistics import mean


def compare(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r['automation']].append(r)
    out = []
    for regime, group in sorted(groups.items()):
        bands = defaultdict(list)
        for r in group:
            bands[r['size_band']].append(r)
        details = []
        for band, records in sorted(bands.items()):
            c = [float(r['gp_30d_after_gbp']) for r in records if r['activity']=='called']
            a = [float(r['gp_30d_after_gbp']) for r in records if r['activity']=='attempted']
            l = [float(r['gp_30d_after_gbp']) for r in records if r['activity']=='left_alone']
            w = c+a
            if not c or not l: continue  # identical common support for both comparisons
            d = dict(automation=regime, band=band, n=len(records), called_n=len(c), attempted_n=len(a), alone_n=len(l), called_gp=mean(c), attempted_gp=mean(a) if a else '', alone_gp=mean(l), worked_gp=mean(w), called_delta=mean(c)-mean(l), worked_delta=mean(w)-mean(l))
            details.append(d); out.append(d)
        if details:
            total=sum(r['n'] for r in details)
            out.append(dict(automation=regime,band='standardized',n=total,called_delta=sum(r['n']*r['called_delta'] for r in details)/total,worked_delta=sum(r['n']*r['worked_delta'] for r in details)/total))
    return out

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('events'); p.add_argument('output'); a=p.parse_args()
    with open(a.events,newline='') as f: rows=compare(csv.DictReader(f))
    with open(a.output,'w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['automation','band','n','called_n','attempted_n','alone_n','called_gp','attempted_gp','alone_gp','worked_gp','called_delta','worked_delta']); w.writeheader(); w.writerows(rows)
