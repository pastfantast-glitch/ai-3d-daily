"""Allocate the existing daily discovery budget using observed source days."""
from datetime import date, timedelta
import json


def source_health(monitor, sid, today):
    cutoff = (date.fromisoformat(today) - timedelta(days=29)).isoformat()
    days = {}
    for sample in monitor.get('yield_history', []):
        day = sample.get('date', '')
        row = sample.get('sources', {}).get(sid, {})
        if cutoff <= day <= today and row.get('status') in ('checked', 'blocked', 'unavailable'):
            days[day] = days.get(day, False) or bool(row.get('evidence_extracted', 0))
    if len(days) < 3:
        return 'trial'
    if not any(days[d] for d in sorted(days)[-3:]):
        return 'abnormal'
    approved = monitor.get('yield_inventory', {}).get(sid, {}).get('approved_30d', 0)
    return 'stable' if approved and sum(days.values()) * 2 >= len(days) else 'low'


def budgets(monitor, today, selected, queued, base, cap):
    # Never shrink a queue's existing priority or transfer between probe phases.
    sizes = {}
    stable = []
    for sid in selected:
        tier = source_health(monitor, sid, today)
        if tier == 'stable':
            stable.append(sid)
        cut = {'low': base // 8, 'abnormal': base // 4}.get(tier, 0)
        sizes[sid] = max(base - cut, min(base, len(queued.get(sid, []))))
    spare = len(sizes) * base - sum(sizes.values())
    # Prefer sources where eligible links were actually deferred.
    stable.sort(key=lambda sid: -int(monitor.get('sources', {}).get(sid, {}).get('deferred_links') or 0))
    for _ in range(min(max(0, cap - base), base // 4)):
        for sid in stable:
            if not spare:
                return sizes
            sizes[sid] += 1
            spare -= 1
    return sizes


def observation_days(monitor, sid, today):
    """After three empty days, rotate deep checks. Still probe the index every day."""
    if source_health(monitor, sid, today) != 'abnormal':
        return False
    # Spread full checks across days without relying on process-randomized hash().
    return (date.fromisoformat(today).toordinal() + sum(sid.encode())) % 3 != 0


def daily_budgets(root, today, selected, queued, config):
    path = root / 'data/ops/collection-monitor.json'
    if not path.exists() or 'adaptive_page_cap' not in config:
        return {}
    monitor = json.loads(path.read_text('utf8'))
    sizes = budgets(monitor, today, selected, queued, int(config['max_pages_per_source']),
                    int(config['adaptive_page_cap']))
    for sid in sizes:
        if observation_days(monitor, sid, today):
            sizes[sid] = min(sizes[sid], max(4, len(queued.get(sid, []))))
    return sizes
