"""Bounded editorial tracking rules shared by discovery and release admission.

Rules choose candidates, never approve evidence. Dates are source calendar dates;
news covers yesterday and today at the scheduled Taipei morning collection.
"""
from datetime import date
import re


def validate_rule(rule):
    if not isinstance(rule, dict) or set(rule) != {'mode', 'subjects', 'events', 'lookback_days'}:
        raise ValueError('tracking: invalid fields')
    if rule['mode'] not in ('news', 'tool'):
        raise ValueError('tracking: mode must be news or tool')
    for key in ('subjects', 'events'):
        values = rule[key]
        if (not isinstance(values, list) or len(values) > 30
                or any(not isinstance(v, str) or not v.strip() or len(v) > 80
                       or any(ord(c) < 32 for c in v) for v in values)):
            raise ValueError('tracking: invalid keyword group')
    if not rule['events'] or (rule['mode'] == 'tool' and not rule['subjects']):
        raise ValueError('tracking: events and tool subjects are required')
    limit = 1 if rule['mode'] == 'news' else 366
    if type(rule['lookback_days']) is not int or not 0 <= rule['lookback_days'] <= limit:
        raise ValueError('tracking: invalid source date window')
    return rule


def focused(settings):
    active = [c for c in (settings or {}).get('navigation', []) if c.get('enabled')]
    return bool(active) and all(c.get('tracking') for c in active)


def settings_for(data):
    return (data.get('metadata') or {}).get('collection_settings') or {}


def matches(meta, rule, reference_date):
    validate_rule(rule)
    try:
        age = (date.fromisoformat(reference_date) - date.fromisoformat(
            str(meta.get('published') or meta.get('source_published_at') or '')[:10])).days
    except (ValueError, TypeError):
        return False
    if not 0 <= age <= rule['lookback_days']:
        return False
    # Original title/description, not page navigation or unrelated comments.
    text = ' '.join(str(meta.get(k) or '') for k in ('title', 'description', 'summary')).casefold()
    def contains(term):
        term = term.casefold().strip()
        return bool(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', text)) if term.isascii() else term in text
    return (not rule['subjects'] or any(contains(t) for t in rule['subjects'])) and any(contains(t) for t in rule['events'])


def reviewed_routes(candidate, settings, reference_date):
    """Only human/ChatGPT-reviewed news may enter the news route."""
    from navigation_categories import collection_category_ids
    routes = collection_category_ids(candidate['meta'], {'id': candidate['source_id']}, settings, reference_date)
    kind = (candidate.get('reader_copy') or {}).get('content_kind')
    return [cid for cid in routes if next(c for c in settings['navigation'] if c['id'] == cid).get('tracking', {}).get('mode') != 'news' or kind == 'news']


def release_errors(data):
    settings = settings_for(data)
    if not focused(settings):
        return []
    from collection_settings import all_items
    errors = []
    for item in all_items(data):
        routes = item.get('navigation_category_ids') or []
        if not routes:
            errors.append(f"{item.get('id')}: tracking requires an approved route")
        for cid in routes:
            c = next((c for c in settings['navigation'] if c['id'] == cid and c['enabled']), None)
            if not c or not c.get('tracking'):
                errors.append(f"{item.get('id')}: invalid tracking route")
                continue
            rule = c['tracking']
            try:
                age = (date.fromisoformat(data['date']) - date.fromisoformat(str(item.get('source_published_at', ''))[:10])).days
            except (ValueError, TypeError):
                age = -1
            if not 0 <= age <= rule['lookback_days']:
                errors.append(f"{item.get('id')}: tracking source date outside window")
            if rule['mode'] == 'news' and item.get('content_kind') != 'news':
                errors.append(f"{item.get('id')}: news route requires reviewed news, not practice/reference")
    return errors


def review_scope_errors(copies, packet, settings, reference_date):
    """PR uses the same original-language routing as Collector, before merge."""
    if not focused(settings):
        return []
    from urllib.parse import urlsplit
    articles = {a['id']: a for a in packet['articles']}
    errors = []
    for copy in copies:
        article = articles[copy['id']]
        host = (urlsplit(article['source_url']).hostname or '').removeprefix('www.')
        source = next((s for s in settings['sources'] if s['enabled'] and (
            host == (urlsplit(s['base_url']).hostname or '').removeprefix('www.')
            or host.endswith('.' + (urlsplit(s['base_url']).hostname or '').removeprefix('www.')))), None)
        candidate = {'source_id': source['id'] if source else '', 'reader_copy':copy,
                     'meta': {'title':article.get('source_title'), 'description':article.get('description'),
                              'published':article.get('source_published_at')}}
        if not source or not reviewed_routes(candidate, settings, reference_date):
            errors.append(f"{copy['id']}: reviewed content is outside active tracking rules/date window")
    return errors
