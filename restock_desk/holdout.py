"""Offline pilot assignment and 30-day intention-to-treat readout. Never writes to routing/API."""
import argparse
import csv
import hashlib
import json
import math
from datetime import date, timedelta
from pathlib import Path
from statistics import mean, variance

KEYS = ['merchant_id', 'deal_id', 'sold_out_id', 'sold_out_date']


def assign(rows, seed):
    """One first eligible event per merchant. Freeze this file before intervention."""
    seen = set(); result = []
    if not seed: raise ValueError('A fixed pilot seed is required')
    for r in sorted(rows, key=lambda x: (x['sold_out_date'], x['sold_out_id'])):
        if not all(r.get(k, '').strip() for k in KEYS): raise ValueError('Missing cohort identity')
        date.fromisoformat(r['sold_out_date'])
        if r['merchant_id'] in seen: continue
        seen.add(r['merchant_id'])
        digest = hashlib.sha256((seed+'\0'+r['merchant_id']).encode()).digest()
        arm = 'treatment' if int.from_bytes(digest[:8], 'big') < 2**63 else 'control'
        result.append({**{k:r[k] for k in KEYS}, 'arm':arm})
    return result


def num(row, key):
    v = float(row[key])
    if not math.isfinite(v): raise ValueError(f'Invalid {key}')
    return v


def readout(cohort, outcomes, as_of, hourly):
    """Outcomes include every enrolled event, even if no task was created."""
    if not math.isfinite(hourly) or hourly < 0: raise ValueError('Invalid hourly cost')
    if len({r['merchant_id'] for r in cohort}) != len(cohort) or len({r['sold_out_id'] for r in cohort}) != len(cohort): raise ValueError('Duplicate cohort identity')
    indexed = {}
    for r in outcomes:
        k=r['sold_out_id']
        if k in indexed: raise ValueError('Duplicate outcome')
        indexed[k]=r
    groups = {'control': [], 'treatment': []}; pending=[]
    for r in cohort:
        if r['arm'] not in groups: raise ValueError('Invalid arm')
        k=r['sold_out_id']; o=indexed.get(k)
        if as_of < date.fromisoformat(r['sold_out_date'])+timedelta(days=30) or not o or not o.get('gp_30d_after_gbp','').strip() or not o.get('rep_minutes','').strip():
            pending.append(k); continue
        if any(o.get(field)!=r[field] for field in KEYS): raise ValueError('Outcome identity mismatch')
        gp=num(o,'gp_30d_after_gbp'); minutes=num(o,'rep_minutes')
        if minutes<0: raise ValueError('Negative rep minutes')
        groups[r['arm']].append((gp,minutes,gp-minutes*hourly/60))
    result={'status':'pending' if pending else 'complete','enrolled':len(cohort),'pending':len(pending),'hourly_gbp':hourly,'arms':{}}
    for arm, vals in groups.items():
        result['arms'][arm]={'n':len(vals),'enrolled':sum(r['arm']==arm for r in cohort)}
        if vals: result['arms'][arm].update(mean_gp=mean(x[0] for x in vals),mean_minutes=mean(x[1] for x in vals),mean_net=mean(x[2] for x in vals))
    if pending or not all(groups.values()):
        result['status']='pending' if pending else 'insufficient_arms'; return result
    t,c=result['arms']['treatment'],result['arms']['control']
    result.update(incremental_gp_per_merchant=t['mean_gp']-c['mean_gp'],minutes_saved_per_merchant=c['mean_minutes']-t['mean_minutes'],net_capacity_adjusted_per_merchant=t['mean_net']-c['mean_net'])
    if min(map(len,groups.values()))>=2:
        se=math.sqrt(sum(variance(x[2] for x in v)/len(v) for v in groups.values())); d=result['net_capacity_adjusted_per_merchant']; result['approx_95pct_interval']=[d-1.96*se,d+1.96*se]
    return result


def load(p):
    with open(p,newline='') as f: return list(csv.DictReader(f))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('assign'); a.add_argument('eligible_csv'); a.add_argument('cohort_csv'); a.add_argument('--seed',required=True)
    r=sub.add_parser('readout'); r.add_argument('cohort_csv'); r.add_argument('outcomes_csv'); r.add_argument('--as-of',required=True,type=date.fromisoformat); r.add_argument('--hourly',required=True,type=float)
    args=p.parse_args()
    if args.cmd=='assign':
        rows=assign(load(args.eligible_csv),args.seed)
        with open(args.cohort_csv,'x',newline='') as f:
            w=csv.DictWriter(f,fieldnames=KEYS+['arm']); w.writeheader(); w.writerows(rows)
    else: print(json.dumps(readout(load(args.cohort_csv),load(args.outcomes_csv),args.as_of,args.hourly),indent=2))
