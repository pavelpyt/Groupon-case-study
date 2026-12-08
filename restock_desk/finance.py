"""Small offline financial model for sold-outs; Python standard library only.

Historical GP differences are descriptive proxies, not causal call effects.
This module never authorizes routing suppression or changes a cap.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

REGIMES = {'active_schedule', 'alert_only', 'neither_observed'}
BANDS = {'A', 'B', 'C', 'D'}


@dataclass(frozen=True)
class Costs:
    hourly_gbp: float = 30.0  # illustrative until confirmed by Analytics
    minutes: float = 12.0
    extra_refund_gbp: float = 0.0  # incremental risk NOT in 30-day GP
    confirmed: bool = False

    def __post_init__(self):
        if any(not math.isfinite(x) or x < 0 for x in
               (self.hourly_gbp, self.minutes, self.extra_refund_gbp)):
            raise ValueError('Costs must be finite and non-negative')


def keys(category, band, regime):
    # Never pool automated and non-automated regimes together.
    return [(category, band, regime), ('*', band, regime)]


def fit(events_file: Path):
    """Build lookup statistics from cleaned mature events (one row/event)."""
    groups = defaultdict(lambda: {True: [], False: []})
    seen = set()
    with open(events_file, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            eid = row['sold_out_id']
            if eid in seen:
                raise ValueError(f'Duplicate sold-out: {eid}')
            seen.add(eid)
            if not row['gp_30d_after_gbp']:
                continue
            gp = float(row['gp_30d_after_gbp'])
            if not math.isfinite(gp):
                raise ValueError(f'Invalid GP: {eid}')
            regime, band = row['automation'], row['size_band']
            if regime not in REGIMES or band not in BANDS:
                continue
            worked = row['worked'].lower()
            if worked not in {'true', 'false'}:
                raise ValueError(f'Invalid worked flag: {eid}')
            # Current DNC status isn't historical DNC status; avoid training on it.
            for k in keys(row['category'], band, regime):
                groups[k][worked == 'true'].append(gp)
    model = {}
    for key, g in groups.items():
        if g[True] and g[False]:
            model['|'.join(key)] = {
                'n_worked': len(g[True]), 'n_alone': len(g[False]),
                'gp_worked': math.fsum(g[True])/len(g[True]),
                'gp_alone': math.fsum(g[False])/len(g[False]),
            }
    return model


def evaluate(model, category, band, regime, costs=Costs(), min_n=30):
    """Estimate value per worked restock task, including failed attempts.

    Unknown regime or sparse data => abstain. Negative value is a financial
    signal, not authorization to skip a promised callback or suppress a task.
    """
    if min_n < 1:
        raise ValueError('min_n must be positive')
    base = {'category': category, 'size_band': band, 'automation': regime,
            'cost_assumptions': asdict(costs), 'estimate_type': 'observational_proxy',
            'routing_authorized': False}
    if regime in REGIMES and band in BANDS and category:
        for k in keys(category, band, regime):
            key = '|'.join(k)
            s = model.get(key)
            if not s or min(s['n_worked'], s['n_alone']) < min_n:
                continue
            uplift = s['gp_worked'] - s['gp_alone']
            rep_cost = costs.hourly_gbp * costs.minutes / 60
            net = uplift - rep_cost - costs.extra_refund_gbp
            return {**base, 'segment': key,
                    'n_worked': s['n_worked'], 'n_alone': s['n_alone'],
                    'gp_with_intervention': round(s['gp_worked'], 2),
                    'gp_without_intervention': round(s['gp_alone'], 2),
                    'incremental_gp_proxy': round(uplift, 2),
                    'rep_cost': round(rep_cost, 2),
                    'additional_refund_risk': costs.extra_refund_gbp,
                    'net_value': round(net, 2),
                    'financial_signal': 'positive' if round(net, 2) > 0 else 'non_positive'}
    return {**base, 'segment': None, 'net_value': None,
            'financial_signal': 'insufficient_data'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    build = sub.add_parser('fit')
    build.add_argument('events', type=Path)
    build.add_argument('output', type=Path)
    score = sub.add_parser('score')
    score.add_argument('model', type=Path)
    score.add_argument('--category', required=True)
    score.add_argument('--band', required=True, choices=sorted(BANDS))
    score.add_argument('--automation', required=True, choices=sorted(REGIMES))
    score.add_argument('--hourly', type=float, default=30)
    score.add_argument('--minutes', type=float, default=12)
    score.add_argument('--extra-risk', type=float, default=0)
    args = p.parse_args()
    if args.command == 'fit':
        model = fit(args.events)
        args.output.write_text(json.dumps(model, indent=2, sort_keys=True)+'\n')
        print(f'Wrote {len(model)} segments to {args.output}')
    else:
        costs = Costs(args.hourly, args.minutes, args.extra_risk)
        print(json.dumps(evaluate(json.loads(args.model.read_text()), args.category,
                                  args.band, args.automation, costs), indent=2))


if __name__ == '__main__':
    main()
