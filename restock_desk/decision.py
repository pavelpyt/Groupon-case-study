"""Deterministic recommendations; no writes, no routing authorization."""
from datetime import date
from finance import Costs, evaluate


def day(value):
    return date.fromisoformat(str(value)[:10])


def boolean(value):
    if value in (True, 1, '1', 'true', 'True'):
        return True
    if value in (False, 0, '0', 'false', 'False'):
        return False
    return None


def automation_context(task, schedules, alerts, as_of):
    """None means source unavailable. Empty list means successfully read, no rows.
    No inferred schedule phase: start_date is not a confirmed next execution.
    Historical model uses schedules active on sold-out date and same-day alerts.
    """
    sold, now = day(task['sold_out_date']), day(as_of)
    if sold > now:
        raise ValueError('Sold-out is in the future')
    def matches(r):
        return r.get('merchant_id') == task['merchant_id'] and r.get('deal_id') == task['deal_id']
    def active(r, when):
        return (matches(r) and day(r['start_date']) <= when
                and (not r.get('end_date') or day(r['end_date']) >= when)
                and int(r['top_up_qty']) > 0)
    historical = None if schedules is None else [r for r in schedules if active(r, sold)]
    current = None if schedules is None else [r for r in schedules if active(r, now)]
    sent = None if alerts is None else any(matches(r) and r.get('alert_type') == 'sold_out'
        and day(r['sent_date']) == sold for r in alerts)
    regime = ('active_schedule' if historical else
              'alert_only' if historical == [] and sent is True else
              'neither_observed' if historical == [] and sent is False else 'unknown')
    return {'regime': regime, 'current_schedules': current, 'same_day_alert': sent,
            'schedule_changed': historical is not None and current is not None and
            {r['schedule_id'] for r in historical} != {r['schedule_id'] for r in current}}


def recommend(task, merchant, model, schedules, alerts, finding, as_of, *,
              costs=Costs(), mark=None, max_failed_attempts=3,
              max_wait_days=None, confirmed_next_topup=None, evidence_days=180,
              suppressed_deal_ids=()):
    """Return advice only. A wait threshold and actual next date must be supplied
    explicitly; neither is inferred from free text or cadence. Never suppress.
    """
    now = day(as_of)
    if merchant.get('merchant_id') != task.get('merchant_id'):
        raise ValueError('Merchant mismatch')
    ctx = automation_context(task, schedules, alerts, as_of)
    money = evaluate(model, merchant.get('category'), merchant.get('size_band'), ctx['regime'], costs)
    valid_finding = (isinstance(finding, dict) and finding.get('merchant_id') == task['merchant_id']
                     and finding.get('status') in ('signals_found', 'insufficient_evidence')
                     and finding.get('as_of') == str(as_of))
    evidence = []
    recent = set()
    if valid_finding:
        for flag in finding.get('flags', []):
            for e in flag.get('evidence', []):
                age = (now - day(e['date'])).days
                if age < 0 or e.get('deal_id') not in (None, '', task['deal_id']):
                    continue
                evidence.append({**e, 'flag': flag['type'], 'age_days': age, 'historical': age > evidence_days})
                if age <= evidence_days:
                    recent.add(flag['type'])
    def result(action, code, reason):
        return {'sold_out_id': task.get('sold_out_id', task.get('task_id')), 'merchant_id': task['merchant_id'],
                'deal_id': task['deal_id'], 'action': action, 'reason_code': code, 'reason': reason,
                'finance': money, 'automation': ctx, 'evidence': evidence,
                'recent_flags': sorted(recent), 'detector_available': valid_finding,
                'provisional': not costs.confirmed, 'eligible_for_suppression': False,
                'routing_authorized': False}
    restrictions = [boolean(merchant.get('do_not_contact'))]
    if 'do_not_contact' in task:
        restrictions.append(boolean(task['do_not_contact']))
    if True in restrictions:
        return result('NO_CALL', 'DO_NOT_CONTACT', 'Existing do-not-contact restriction.')
    if task['deal_id'] in suppressed_deal_ids:
        return result('NO_CALL', 'EXISTING_SUPPRESSION', 'Existing operations exclusion.')
    if None in restrictions:
        return result('REVIEW', 'CONTACT_STATUS_UNKNOWN', 'Check contact restrictions.')
    callback = boolean(task.get('callback_promised'))
    if callback is True:
        return result('CALL', 'PROMISED_CALLBACK', 'Honour the promised callback; do not assume a cap raise is appropriate.')
    if callback is None:
        return result('REVIEW', 'CALLBACK_UNKNOWN', 'Check whether a callback was promised.')
    if mark and mark.get('mark') == 'no_call' and str(mark.get('reason') or '').strip():
        return result('NO_CALL', 'REP_MARK', 'Rep marked no call: ' + mark['reason'])
    attempts = task.get('failed_attempts')
    if attempts is None or attempts == '':
        return result('REVIEW', 'ATTEMPTS_UNKNOWN', 'Check previous contact attempts.')
    if int(attempts) >= max_failed_attempts:
        return result('REVIEW', 'CONTACT_PAUSED', 'Existing failed-attempt threshold reached.')
    if not valid_finding:
        return result('REVIEW', 'EVIDENCE_UNAVAILABLE', 'Merchant evidence was not successfully evaluated for this date.')
    if recent & {'capacity_exhausted', 'merchant_declined', 'fulfilment_risk', 'conflicting_evidence'}:
        return result('REVIEW', 'RISK_OR_CONFLICT', 'Recent evidence suggests capacity, consent, fulfilment risk or conflicting information.')
    if recent & {'hard_to_reach'}:
        return result('REVIEW', 'ALTERNATIVE_CONTACT', 'Repeated contact problems; check an alternative approach.')
    if ctx['current_schedules'] is None or ctx['schedule_changed']:
        return result('REVIEW', 'AUTOMATION_UNCERTAIN', 'Automation data missing or changed since sold-out.')
    if ctx['current_schedules']:
        if max_wait_days is not None and confirmed_next_topup is not None:
            wait = (day(confirmed_next_topup) - now).days
            if 0 <= wait <= max_wait_days and not recent & {'needs_assistance'}:
                return result('WAIT', 'CONFIRMED_TOPUP', 'Confirmed top-up within the configured wait threshold.')
        return result('REVIEW', 'TOPUP_UNCONFIRMED', 'Active schedule exists; verify the next top-up before deciding to wait.')
    if recent & {'self_restocking', 'needs_assistance'}:
        return result('REVIEW', 'SELF_SERVICE_OR_ASSISTANCE', 'Check merchant self-service or support needs; an alert alone is not proof of restock.')
    if money['net_value'] is None:
        return result('REVIEW', 'INSUFFICIENT_FINANCIAL_DATA', 'No supported historical comparison.')
    if money['financial_signal'] == 'positive':
        return result('CALL', 'POSITIVE_VALUE', 'Historical estimate of intervention value is positive; confirm capacity before raising cap.')
    return result('NO_CALL', 'NON_POSITIVE_VALUE', 'Historical estimate does not cover configured costs; recommendation only.')
