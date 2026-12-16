"""A bounded editorial window, not a second collector or an automatic approval."""
import re
from datetime import datetime, date, timedelta
from collection_settings import PRIMARY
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


TARGET = 40


def allocation(rows, day, normal, maximum):
    """Protect discretionary slots, never withhold recent news or force a short edition."""
    primary = [r for r in rows if PRIMARY in r.get('topic_ids', [PRIMARY])]
    news = sum(recent(r, day) and r['reader_copy'].get('content_kind') == 'news' for r in primary)
    # A full 40 remaining after publication permits the maximum again.
    ceiling = min(maximum, max(normal, news, len(primary) - TARGET))
    return ceiling, len(primary), news


def planned_reserve(data, normal, maximum, remaining):
    """Only a normal-size, fully accounted edition may intentionally retain surplus."""
    meta = data.get('metadata') or {}
    plan = (meta.get('discovery_coverage') or {}).get('reserve_allocation')
    supply = meta.get('content_supply') or {}
    if not isinstance(plan, dict) or plan.get('target') != TARGET:
        return False
    size = len(data.get('items') or [])
    n, fresh = plan.get('primary_verified'), plan.get('recent_news')
    overflow = supply.get('approved_reserve')
    verified = supply.get('quality_pass_unpublished')
    if not all(type(v) is int for v in (n, fresh, overflow, verified)):
        return False
    if not isinstance(data.get('date'), str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', data['date']):
        return False
    try:
        date.fromisoformat(data['date'])
    except ValueError:
        return False
    news = sum(x.get('content_kind') == 'news' and
               recent({'meta': {'published': x.get('source_published_at')}}, data['date'])
               for x in data['items'])
    return (normal <= size < maximum and size == max(normal, fresh, n - TARGET)
            and 0 <= fresh == news <= size and size < n <= verified
            and supply.get('selected') == size and 0 <= remaining <= overflow and overflow > 0
            and size + len(data.get('topic_items') or []) + overflow == verified)


def release_key(title):
    # Explicit version-bearing release headlines only. Keep tutorials and previews apart.
    match = re.match(r'^(unreal engine|ue|blender|godot|unity|houdini|maya|substance 3d painter)\s*(\d+\.\d+(?:\.\d+)?)(?![\d.a-z])', title.strip(), re.I)
    if not match or re.search(r'alpha|beta|preview|dev\s*\d|\brc\d*\b|測試|預覽|教學|實作|案例|指南|候選', title, re.I):
        return None
    product = match[1].lower()
    return ('unreal engine' if product == 'ue' else product, match[2])


def feature_order(rows, day):
    """Prefer complementary viewpoints within each depth tier, with stable score tie breaks."""
    def matches(r, slot):
        copy = r['reader_copy']
        title = copy['title']
        kind = copy.get('content_kind')
        if slot == 0:
            return kind == 'news' and recent(r, day)
        if slot == 1:
            return r['category'] in ('emerging-case', 'ai-generation') or re.search('技術|研究|演算|模擬|渲染|重建', title)
        if slot == 2:
            return re.search('工具|外掛|插件|擴充|套件|編輯器|增效|Add-on', title, re.I)
        if slot == 3:
            return kind == 'practice'
        return r['ranking_score'] > r.get('base_ranking_score', r['ranking_score'])

    pool, featured, sources, events = list(rows), [], set(), set()
    def key(r):
        copy = r['reader_copy']
        event = release_key(copy['title']) if copy.get('content_kind') == 'news' else None
        return (event, r['meta']['published'][:10]) if event and (r.get('meta') or {}).get('published') else None

    for slot in range(min(5, len(pool))):
        def priority(r):
            copy = r['reader_copy']
            older = copy.get('content_kind') == 'historical' or (
                copy.get('content_kind') == 'news' and not recent(r, day))
            return (copy.get('analysis_level') != 'FULL', key(r) in events, older,
                    not matches(r, slot), r['source_id'] in sources,
                    -r['ranking_score'], r['source_url'])
        best = min(pool, key=priority)
        pool.remove(best)
        featured.append(best)
        sources.add(best['source_id'])
        if key(best):
            events.add(key(best))
    return featured + pool
