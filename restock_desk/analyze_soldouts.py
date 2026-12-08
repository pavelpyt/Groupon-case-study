#!/usr/bin/env python3
"""Offline descriptive sold-out analysis; requires pandas. No API/key needed."""
import argparse
from pathlib import Path
from zipfile import ZipFile
import pandas as pd


def analyze(pack, output, hourly=30, minutes=12, extra_risk=0):
    with ZipFile(pack) as z:
        def read(name, dates=()):
            return pd.read_csv(z.open(f'data/{name}.csv'), parse_dates=list(dates))
        s = read('sold_out_deals', ['sold_out_date', 'restocked_date'])
        a = read('activities', ['activity_date'])
        m = read('merchants')
        sc = read('auto_replenish_schedules', ['start_date', 'end_date'])
        alerts = read('deal_alert_sends', ['sent_date'])
        reps = read('reps')
    assert s.sold_out_id.is_unique and m.merchant_id.is_unique
    gp = 'gp_30d_after_gbp'
    # Match the memo's dates and use mature outcomes only.
    e = s[s.sold_out_date.between('2025-10-01', '2026-09-30') & s[gp].notna()].copy()
    e = e.merge(m[['merchant_id','size_band','category','do_not_contact']], on='merchant_id', validate='many_to_one')
    keys = ['sold_out_id','merchant_id','sold_out_date','restocked_date']
    raw = a.merge(e[keys], on=['sold_out_id','merchant_id'], validate='many_to_one')
    def classify(rows):
        connected = rows.type.eq('call') & rows.duration_s.ge(120)
        return rows.assign(connected=connected).groupby('sold_out_id').connected.agg(lambda x: 'called' if x.any() else 'attempted')
    e['memo_activity'] = e.sold_out_id.map(classify(raw)).fillna('left_alone')
    dup = a.duplicated([c for c in a if c != 'activity_id'])
    a = a[~dup].copy()
    linked = a.merge(e[keys], on=['sold_out_id','merchant_id'], validate='many_to_one')
    # Remove known automated CRM artifact, and activity outside the event window.
    artifact = linked.subject.str.strip().str.lower().eq('deal alert sent')
    after = linked.restocked_date.notna() & linked.activity_date.gt(linked.restocked_date)
    valid = (~artifact & ~after & linked.owner_id.isin(reps.rep_id)
             & linked.activity_date.ge(linked.sold_out_date)
             & linked.activity_date.le(linked.sold_out_date + pd.Timedelta(days=30)))
    e['activity'] = e.sold_out_id.map(classify(linked[valid])).fillna('left_alone')
    e['worked'] = e.activity.ne('left_alone')
    # Active at sell-out, not proof of actual successful or imminent top-up.
    j = e[['sold_out_id','deal_id','merchant_id','sold_out_date']].merge(sc, on=['deal_id','merchant_id'])
    active = j.start_date.le(j.sold_out_date) & (j.end_date.isna() | j.end_date.ge(j.sold_out_date)) & j.top_up_qty.gt(0)
    e['active_auto'] = e.sold_out_id.isin(j.loc[active,'sold_out_id'])
    # Same-day sold-out alert only. Later reminders are not baseline features.
    al = alerts[alerts.alert_type.eq('sold_out')].rename(columns={'sent_date':'sold_out_date'})
    ak = ['deal_id','merchant_id','sold_out_date']
    e['same_day_alert'] = pd.MultiIndex.from_frame(e[ak]).isin(pd.MultiIndex.from_frame(al[ak]))
    e['automation'] = 'neither_observed'
    e.loc[e.same_day_alert, 'automation'] = 'alert_only'
    e.loc[e.active_auto, 'automation'] = 'active_schedule'
    e['days_to_restock'] = (e.restocked_date - e.sold_out_date).dt.days
    e['restock_30d'] = e.days_to_restock.between(0,30)
    e['restock_days_30d'] = e.days_to_restock.where(e.restock_30d)
    e['cap_increase_30d'] = e.restock_30d & e.new_cap.gt(e.cap)
    cost = hourly * minutes / 60
    def aggregate(by):
        return e.groupby(by, observed=True).agg(n=(gp,'size'), mean_gp=(gp,'mean'), restock_pct=('restock_30d','mean'), median_days=('restock_days_30d','median'), cap_increase_pct=('cap_increase_30d','mean')).reset_index()
    def compare(by):
        g = aggregate(by + ['worked'])
        result = g[g.worked].drop(columns='worked').merge(g[~g.worked].drop(columns='worked'), on=by, suffixes=('_worked','_alone'), how='outer')
        result['gp_difference'] = result.mean_gp_worked - result.mean_gp_alone
        result['net_scenario'] = result.gp_difference - cost - extra_risk
        result['adequate_sample'] = result.n_worked.ge(30) & result.n_alone.ge(30)
        return result
    output.mkdir(parents=True, exist_ok=True)
    tables = {'memo': e.groupby('memo_activity').agg(n=(gp,'size'),mean_gp=(gp,'mean')).reset_index(),
              'cleaned_activity':aggregate(['activity']), 'automation':compare(['active_auto']),
              'automation_alert':compare(['automation']), 'size_automation':compare(['size_band','active_auto']),
              'category_size_automation':compare(['category','size_band','active_auto'])}
    for name,t in tables.items():
        t.to_csv(output/f'{name}.csv', index=False, float_format='%.4f')
    e.to_csv(output/'events.csv', index=False)
    lines = [f'Study period: 2025-10-01 to 2026-09-30; mature events: {len(e)}',
             f'Duplicate CRM rows (all dates): {dup.sum()}',
             f'Missing GP (all dates): {s[gp].isna().sum()}',
             f'Alert artifacts (study, deduplicated): {artifact.sum()}',
             f'Post-restock activities (study, deduplicated): {after.sum()}',
             f'Events reclassified vs memo: {e.activity.ne(e.memo_activity).sum()}',
             f'Active schedule at event: {e.active_auto.sum()} ({e.active_auto.mean():.1%})',
             f'Same-day alert: {e.same_day_alert.sum()} ({e.same_day_alert.mean():.1%})',
             f'Scenario cost per worked task: GBP {cost:.2f}; extra refund risk: GBP {extra_risk:.2f}',
             'GP already net of 30-day refunds; extra risk is a scenario, not estimated from data.',
             'Restock rates are fractions; median days only among restocked within 30 days.',
             'Worked includes attempted contacts and connected calls. Same-day event ordering unknown.',
             'Comparisons observational; selection/time-to-event bias remains. No causal inference or suppression authorization.',
             'Active schedule is not evidence that a specific top-up occurred; alert sent is not evidence of self-service.',
             'Sample flag requires 30 in both groups (heuristic, not statistical significance).']
    for name,t in tables.items():
        if name != 'category_size_automation':
            lines += ['', name, t.round(3).to_string(index=False)]
    report = '\n'.join(lines)+'\n'
    (output/'report.txt').write_text(report)
    print(report)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('pack', type=Path)
    p.add_argument('--out', type=Path, default=Path('analysis_output'))
    p.add_argument('--hourly', type=float, default=30, help='Illustrative rep cost GBP/hour')
    p.add_argument('--minutes', type=float, default=12)
    p.add_argument('--extra-risk', type=float, default=0, help='Additional refund risk GBP/task, scenario only')
    args = p.parse_args()
    if min(args.hourly,args.minutes,args.extra_risk) < 0: p.error('Costs and duration must be non-negative')
    analyze(args.pack,args.out,args.hourly,args.minutes,args.extra_risk)
