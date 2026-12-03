"""Explicit same-day append: retain published prose, recheck sources, one writer."""
from copy import deepcopy
import hashlib
import json
from collection_settings import all_items
from daily_release_status import read, receipt_errors
from url_identity import canonicalize_url

COPY_FIELDS = ('id', 'source_url', 'source_published_at', 'title', 'summary',
               'full_analysis', 'analysis_level', 'brief_reason', 'content_kind')


def copy_hash(item):
    return hashlib.sha256(json.dumps({k: item[k] for k in COPY_FIELDS if k in item},
        sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def load_base(root, date):
    data = read(root / f'data/daily/{date}.json')
    receipt = read(root / f'data/publish/{date}.done.json')
    errors = receipt_errors(date, root, receipt, data, read(root / 'data/publish/latest-success.json'))
    if errors:
        raise ValueError('Append requires a verified current edition: ' + '; '.join(errors))
    return data, {'publish_commit': receipt['publish_commit_sha'],
                  'items': {i['id']: copy_hash(i) for i in all_items(data)}}


def retained_seeds(base, sources):
    from collection_queue import source_for
    entries = []
    for item in all_items(base):
        source = source_for(item['source_url'], sources)
        if source is None:
            raise ValueError('Retained article has no enabled source: ' + item['id'])
        entries.append(dict(source_url=item['source_url'], source_id=source['id'],
            title=item['title'], discovered_for=base['date'], source_published_at=item['source_published_at']))
    return entries


def recheck_retained(candidates, base, root):
    """Published copy is not a new approval; require its original reviewed evidence."""
    from editorial_review import read_review_file, validate_record, ReviewError
    by_url = {canonicalize_url(c['source_url']): c for c in candidates}
    reviews = [read_review_file(p) for p in sorted((root / 'data/editorial-reviews').glob('20*.json'))]
    for old in all_items(base):
        candidate = by_url.get(canonicalize_url(old['source_url']))
        if candidate is None or candidate['candidate_id'] != old['id']:
            raise ValueError('Retained source unavailable or identity changed: ' + old['id'])
        article = dict(id=old['id'], source_url=candidate['source_url'],
            source_published_at=candidate['meta'].get('published'),
            evidence=candidate['meta'].get('article_evidence') or {})
        matched = False
        for review in reviews:
            if review['date'] > base['date']:
                continue
            for record in review['items'].values():
                if record.get('source_url') != candidate['source_url']:
                    continue
                try:
                    validate_record(record, article, review['date'])
                except ReviewError:
                    continue
                matched = True
        if not matched:
            raise ValueError('Retained source no longer matches reviewed evidence: ' + old['id'])
        candidate['reader_copy'] = deepcopy(old)
        candidate['scheduled_review'] = {'status': 'retained-published', 'revalidated_on': base['date']}


def pin_retained(survivors, base, maximum):
    ids = [i['id'] for i in all_items(base)]
    by_id = {c['candidate_id']: c for c in survivors}
    if not set(ids) <= by_id.keys():
        raise ValueError('Append cannot drop a published article after quality checks')
    if len(base['items']) >= maximum:
        raise ValueError('Published edition has no remaining homepage capacity')
    return [by_id[cid] for cid in ids] + [c for c in survivors if c['candidate_id'] not in ids]


def preserve_copy(items, base):
    old = {i['id']: i for i in all_items(base)}
    for item in items:
        if item['id'] in old:
            for key in COPY_FIELDS:
                item.pop(key, None) if key not in old[item['id']] else None
            item.update({k: deepcopy(v) for k, v in old[item['id']].items() if k in COPY_FIELDS})


def append_errors(data, baseline=None):
    manifest = (data.get('metadata') or {}).get('append_edition')
    if manifest is None:
        return []
    expected = manifest.get('items') if isinstance(manifest, dict) else None
    if not isinstance(expected, dict) or not expected:
        return ['append edition requires retained article fingerprints']
    items = all_items(data)
    actual = {i['id']: copy_hash(i) for i in items}
    errors = []
    if len(actual) != len(items) or not set(expected) < actual.keys():
        errors.append('append edition must retain all published IDs and add new unique articles')
    if any(actual.get(cid) != digest for cid, digest in expected.items()):
        errors.append('append edition changed or removed published prose')
    if baseline is not None and expected != {i['id']: copy_hash(i) for i in all_items(baseline)}:
        errors.append('append fingerprints differ from original publish commit')
    return errors
