"""Immutable, evidence-bound negative decisions; never an approval or source body."""
import json
import re
from pathlib import Path
from editorial_review import ReviewError, validate_run, evidence_hash
from url_identity import canonicalize_url
from collection_settings import public_url


def validate(data, packet=None, run=None):
    fields = {'schema_version', 'date', 'source_run_id', 'source_head_sha', 'reviewer', 'items'}
    if (set(data) != fields or data['schema_version'] != 1
            or data['reviewer'] != 'chatgpt-scheduled-task'
            or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', data['date'])
            or type(data['source_run_id']) is not int or data['source_run_id'] < 1
            or not re.fullmatch('[a-f0-9]{40}', data['source_head_sha'])
            or not isinstance(data['items'], dict) or not 0 < len(data['items']) <= 40):
        raise ReviewError('invalid exclusion envelope')
    urls = set()
    for cid, row in data['items'].items():
        if (not isinstance(cid, str) or not cid or set(row) != {'source_url', 'source_published_at', 'source_evidence_sha256', 'reason'}
                or not public_url(row['source_url'])
                or not isinstance(row['reason'], str) or not 3 <= len(row['reason'].strip()) <= 1000
                or not re.fullmatch('[a-f0-9]{64}|', row['source_evidence_sha256'])):
            raise ReviewError('invalid exclusion record')
        key = canonicalize_url(row['source_url'])
        if key in urls:
            raise ReviewError('duplicate exclusion URL')
        urls.add(key)
    if packet is not None:
        if any(packet.get(k) != data[k] for k in ('date', 'source_run_id', 'source_head_sha')):
            raise ReviewError('exclusion packet provenance mismatch')
        articles = {a['id']: a for a in packet['articles']}
        for cid, row in data['items'].items():
            a = articles.get(cid)
            e = (a or {}).get('evidence') or {}
            if (not a or row['source_url'] != a['source_url']
                    or row['source_published_at'] != a.get('source_published_at')
                    or row['source_evidence_sha256'] != e.get('sha256', '')
                    or (e.get('sha256') and evidence_hash(e) != e['sha256'])):
                raise ReviewError('exclusion identity/evidence mismatch')
    if run is not None:
        validate_run(dict(data, purpose='reserve'), run, data['date'])
    return data


def load_exclusions(root):
    rows = {}
    for path in sorted((Path(root)/'data/editorial-exclusions').glob('*.json')):
        data = validate(json.loads(path.read_text('utf-8')))
        if path.name != f"{data['date']}-{data['source_run_id']}.json":
            raise ReviewError('exclusion filename mismatch')
        for cid, row in data['items'].items():
            rows[(canonicalize_url(row['source_url']), row['source_evidence_sha256'])] = dict(
                row, id=cid, date=data['date'], source_run_id=data['source_run_id'], source_head_sha=data['source_head_sha'])
    return rows


def matching_exclusion(rows, url, sha, run_id=None):
    row = rows.get((canonicalize_url(url), sha or ''))
    # Missing body hash is valid only for the original observation, never a URL ban.
    return row if row and (sha or run_id == row['source_run_id']) else None


def export_exclusions(session):
    from editorial_progress import load
    state, packet, run = load(session)
    data = {k: state[k] for k in ('schema_version', 'date', 'source_run_id', 'source_head_sha', 'reviewer')}
    articles = {a['id']: a for a in packet['articles']}
    data['items'] = {cid: {'source_url': articles[cid]['source_url'],
        'source_published_at': articles[cid].get('source_published_at'),
        'source_evidence_sha256': (articles[cid].get('evidence') or {}).get('sha256', ''),
        'reason': row['reason']} for cid, row in state['items'].items() if row['state'] == 'excluded'}
    return validate(data, packet, run)
