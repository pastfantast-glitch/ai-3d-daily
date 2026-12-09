"""Validate changed review files against official Actions evidence before merge.
Read-only token; bounded ZIP reads, no extraction or execution of artifact data.
"""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile
import requests
from editorial_review import ROOT, ReviewError, read_review_file, validate_packet, validate_run
from url_identity import canonicalize_url

REPO = 'pastfantast-glitch/ai-3d-daily'
MAX_BYTES = 32 * 1024 * 1024


def packet_from_zip(blob):
    if len(blob) > MAX_BYTES:
        raise ReviewError('artifact exceeds size limit')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        entries = [e for e in archive.infolist() if e.filename == 'collector-review.json']
        if len(entries) != 1 or entries[0].file_size > MAX_BYTES:
            raise ReviewError('one bounded collector-review.json required')
        return json.loads(archive.read(entries[0]).decode('utf-8'))


def api(path):
    response = requests.get('https://api.github.com/repos/' + REPO + path,
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                 'Accept': 'application/vnd.github+json'}, timeout=60, allow_redirects=False)
    response.raise_for_status()
    return response


def original_packet(data, exclusion=False):
    run_id = data['source_run_id']
    run = api(f'/actions/runs/{run_id}').json()
    validate_run(data, run, data['date'])
    matches = []
    for page in range(1, 11):
        rows = api(f'/actions/runs/{run_id}/artifacts?per_page=100&page={page}').json()['artifacts']
        matches.extend(a for a in rows if a['name'] == f"collector-review-{data['date']}-{run_id}")
        if len(rows) < 100:
            break
    if len(matches) != 1 or matches[0]['expired']:
        raise ReviewError('original review artifact missing, ambiguous or expired')
    response = api(f"/actions/artifacts/{matches[0]['id']}/zip")
    if response.status_code == 302:
        url = response.headers.get('Location', '')
        from urllib.parse import urlparse
        host = urlparse(url).hostname or ''
        if not url.startswith('https://') or not (host.endswith('.blob.core.windows.net') or host.endswith('.githubusercontent.com')):
            raise ReviewError('unexpected artifact redirect host')
        # Never forward the GitHub token to the signed artifact host.
        with requests.get(url, timeout=60, stream=True) as download:
            download.raise_for_status()
            chunks, size = [], 0
            for chunk in download.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ReviewError('artifact download exceeds size limit')
                chunks.append(chunk)
        blob = b''.join(chunks)
    elif response.status_code == 200:
        blob = response.content
    else:
        raise ReviewError('artifact download failed')
    packet = packet_from_zip(blob)
    if exclusion:
        from editorial_exclusions import validate
        return validate({k:v for k,v in data.items() if k != 'purpose'}, packet, run)
    copies = validate_packet(data, packet, data['date'])
    from tracking_rules import review_scope_errors
    from collection_settings import load_settings
    errors = review_scope_errors(copies, packet, load_settings(ROOT), data['date'])
    if errors:
        raise ReviewError('; '.join(errors))
    return copies


def readiness_errors(copies, date, root=ROOT, purpose="release"):
    published_ids, published_urls = set(), set()
    for receipt in (root / 'data/publish').glob('*.done.json'):
        path = root / 'data/daily' / (receipt.name[:10] + '.json')
        if path.exists():
            for item in __import__('collection_settings').all_items(json.loads(path.read_text('utf-8'))):
                published_ids.add(item['id'])
                published_urls.add(canonicalize_url(item.get('source_url', '')))
    eligible = [c for c in copies if 'ai-3d' in c.get('topic_ids', ['ai-3d']) and c['id'] not in published_ids and canonicalize_url(c['source_url']) not in published_urls]
    cfg = json.loads((ROOT / 'config/discovery-hybrid.json').read_text('utf-8'))
    floor = cfg['low_volume_release']['fallback_floor']
    from collection_settings import load_settings
    from tracking_rules import focused
    if focused(load_settings(root)):
        floor = 1
    errors = []
    if purpose == 'reserve':
        # Reserve PRs never trigger collection/publication or change a persisted session.
        unpublished = [c for c in copies if c['id'] not in published_ids and canonicalize_url(c['source_url']) not in published_urls]
        return [] if unpublished and len(unpublished) == len(copies) else ['reserve review must contain only unpublished articles']
    if len(eligible) < floor:
        errors.append(f'unpublished reviewed articles={len(eligible)} below fallback floor={floor}; keep PR draft')
    if (root / 'data/publish' / f'{date}.done.json').exists():
        errors.append('edition already has a receipt; do not submit another review')
    if (root / 'data/candidates/collection-session' / f'{date}.json').exists():
        errors.append('persisted session already belongs to handoff')
    return errors


def immutable_submission(path, data, prior, read_previous):
    if path in prior:
        raise ReviewError('merged editorial review is immutable')
    previous = [(old, read_previous(old)) for old in prior if old.endswith('.json')]
    same_run = [(old, d) for old, d in previous if d.get('source_run_id') == data['source_run_id']]
    if not data.get('supplements'):
        if same_run:
            raise ReviewError('source Collector run already submitted')
        return
    expected = f'data/editorial-reviews/{data["date"]}-{data["source_run_id"]}-supplement.json'
    if (path != expected or data.get('purpose') != 'reserve' or len(same_run) != 1
            or same_run[0][0] != data['supplements']):
        raise ReviewError('only one reserve supplement to an existing original review is allowed')
    parent = same_run[0][1]
    if (parent.get('supplements') or parent.get('purpose') != 'reserve'
            or any(parent.get(k) != data.get(k) for k in ('date', 'source_head_sha', 'reviewer'))):
        raise ReviewError('supplement parent purpose/provenance mismatch')
    ids, urls = set(), set()
    for _, old in previous:
        ids.update(old.get('items', {}))
        urls.update(canonicalize_url(r.get('source_url', '')) for r in old.get('items', {}).values())
    new_ids, new_urls = set(data['items']), [canonicalize_url(r.get('source_url', '')) for r in data['items'].values()]
    if new_ids & ids or set(new_urls) & urls or len(set(new_urls)) != len(new_urls):
        raise ReviewError('supplement contains already submitted or duplicate article IDs/URLs')


def main():
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text('utf-8'))
    if 'pull_request' not in event:
        print('EDITORIAL SUBMISSION: not a PR; no historical artifacts replayed')
        return
    pr = event['pull_request']
    base, head = pr['base']['sha'], pr['head']['sha']
    if not all(re.fullmatch('[0-9a-f]{40}', s) for s in (base, head)):
        raise ReviewError('invalid PR commit identity')
    files = subprocess.check_output(['git', 'diff', '--name-only', base + '...' + head], encoding='utf-8').splitlines()
    excluded = [f for f in files if f.startswith('data/editorial-exclusions/')]
    if excluded:
        if len(excluded) != 1 or files != excluded:
            raise ReviewError('exclusion PR must contain exactly one immutable exclusion file')
        path = excluded[0]
        prior = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', base, '--', path], encoding='utf-8').strip()
        if prior:
            raise ReviewError('merged exclusions are immutable')
        from editorial_exclusions import validate
        data = validate(json.loads((ROOT/path).read_text('utf-8')))
        if path != f"data/editorial-exclusions/{data['date']}-{data['source_run_id']}.json":
            raise ReviewError('exclusion filename mismatch')
        original_packet(dict(data, purpose='reserve'), exclusion=True)
        print(f'EDITORIAL EXCLUSIONS PASS: {len(data["items"])} evidence-bound decisions; no approval or publication')
        return
    reviews = [f for f in files if f.startswith('data/editorial-reviews/')]
    if not reviews:
        print('EDITORIAL SUBMISSION: no changed review files')
        return
    if len(reviews) != 1 or files != reviews:
        raise ReviewError('review PR must contain exactly one edition review file')
    path = Path(reviews[0])
    date = path.name[:10]
    data = read_review_file(ROOT / path)
    if not data:
        raise ReviewError('review file missing/deleted')
    # A second genuine Collector can add reserve on the same date, but neither
    # the original merged decision nor the same run may be submitted again.
    prior = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', base, '--', 'data/editorial-reviews'], encoding='utf-8').splitlines()
    immutable_submission(reviews[0], data, prior, lambda old: json.loads(
        subprocess.check_output(['git', 'show', base + ':' + old], encoding='utf-8')))
    copies = original_packet(data)
    errors = readiness_errors(copies, date, purpose=data.get('purpose', 'release'))
    if errors:
        raise ReviewError('; '.join(errors))
    print(f'EDITORIAL SUBMISSION PASS: {date} approved={len(copies)}; live source/CI/writer gates remain required at handoff')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, requests.RequestException, zipfile.BadZipFile) as error:
        raise SystemExit('EDITORIAL SUBMISSION FAILED: ' + str(error).split('?')[0]) from None
