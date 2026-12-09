"""A bounded editorial window, not a second collector or an automatic approval."""
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo


def recent(candidate, report_date):
    value = (candidate.get('meta') or {}).get('published') or ''
    return (date.fromisoformat(report_date)-timedelta(days=7)).isoformat() <= value[:10] <= report_date


def review_window(report_date, rejections, runtime, now=None, enabled=True):
    cfg = runtime.get('editorial_window') or {}
    cutoff = cfg.get('release_after_local', '09:00')
    hour, minute = map(int, cutoff.split(':'))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError('invalid editorial deadline')
    now = now or datetime.now(ZoneInfo('Asia/Taipei'))
    local = now.astimezone(ZoneInfo('Asia/Taipei'))
    pending = sum(recent(c, report_date) and errors == ['awaiting-editorial-review'] for c, errors in rejections)
    waiting = (enabled and cfg.get('enabled') is True and local.date().isoformat() == report_date
               and (local.hour, local.minute) < (hour, minute) and pending > 0)
    return {'defer': bool(waiting), 'fresh_awaiting_review': pending, 'release_after_local': cutoff,
            'timezone': 'Asia/Taipei', 'reason': 'fresh-evidence-awaiting-review' if waiting else 'release-window-open'}


def fresh_first(survivors, report_date):
    # Stable within each group; existing score/category and all admission gates stay intact.
    return sorted(survivors, key=lambda c: not (recent(c, report_date)
        and (c.get('reader_copy') or {}).get('content_kind') == 'news'))
