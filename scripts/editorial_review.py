"""Consume ChatGPT-scheduled editorial decisions without a model API or another writer."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from source_quality import source_window_errors

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ('faithful_to_source', 'dates_and_versions_correct', 'traditional_chinese_clear',
          'source_specific', 'inferences_labeled', 'evidence_sufficient')


class ReviewError(ValueError):
    pass


def evidence_hash(evidence):
    return hashlib.sha256('\n'.join(b['text'] for b in evidence['blocks']).encode('utf-8')).hexdigest()


def valid_refs(refs, ids):
    return isinstance(refs, list) and bool(refs) and all(isinstance(x, str) and x in ids for x in refs)


def read_review(date, root=ROOT):
    path = root / 'data' / 'editorial-reviews' / f'{date}.json'
    return read_review_file(path, date)


def read_review_file(path, date=None):
    """Immutable daily release or a separate reserve batch bound to its run."""
    path = Path(path)
    match = re.fullmatch(r'(20\d{2}-\d{2}-\d{2})(?:-([1-9][0-9]*)(-supplement)?)?\.json', path.name)
    if not match or (date is not None and date != match[1]):
        raise ReviewError('invalid editorial review filename/date')
    date = match[1]
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text('utf-8'))
        valid = (data.get('schema_version') == 1 and data.get('date') == date
                 and data.get('reviewer') == 'chatgpt-scheduled-task'
                 and data.get('purpose', 'release') in ('release', 'reserve')
                 and type(data.get('source_run_id')) is int and data['source_run_id'] > 0
                 and re.fullmatch(r'[0-9a-f]{40}', data.get('source_head_sha', ''))
                 and isinstance(data.get('items'), dict) and 0 < len(data['items']) <= 40)
        if not valid:
            raise ReviewError('editorial review schema/date/provenance invalid')
        if match[2] and (data.get('purpose') != 'reserve' or data['source_run_id'] != int(match[2])):
            raise ReviewError('supplemental file must be reserve bound to filename run')
        if bool(match[3]) != bool(data.get('supplements')):
            raise ReviewError('supplement filename and parent review must agree')
        if match[3] and data['supplements'] not in (
                f'data/editorial-reviews/{date}.json',
                f'data/editorial-reviews/{date}-{data["source_run_id"]}.json'):
            raise ReviewError('supplement must name the original review of the same date')
        return data
    except ReviewError:
        raise
    except (ValueError, TypeError, AttributeError) as error:
        raise ReviewError('editorial review unreadable or invalid') from error


def validate_record(record, article, date):
    age_errors = source_window_errors(article, date)
    if age_errors:
        raise ReviewError('; '.join(age_errors))
    evidence = article.get('evidence') or {}
    try:
        ids = {b['id'] for b in evidence['blocks']}
        if (evidence.get('status') != 'extracted' or evidence.get('truncated') is not False
                or not ids or evidence_hash(evidence) != evidence.get('sha256')):
            raise ReviewError('complete, unmodified extracted evidence required')
        if (record.get('source_url') != article['source_url']
                or record.get('source_published_at') != article.get('source_published_at')
                or record.get('source_evidence_sha256') != evidence['sha256']
                or record.get('reviewed_on') != date):
            raise ReviewError('review source identity/date/evidence mismatch')
        decision = record.get('review') or {}
        checks = decision.get('checks') or {}
        if (decision.get('approved') is not True or decision.get('method') != 'second-pass-source-check'
                or decision.get('issues') != [] or decision.get('unsupported_claims') != []
                or set(checks) != set(CHECKS) or not all(value is True for value in checks.values())
                or not valid_refs(decision.get('evidence_refs'), ids)):
            raise ReviewError('second-pass source review did not approve all checks')
        if (not all(isinstance(record.get(k), str) and record[k].strip() for k in ('title', 'summary'))
                or not valid_refs(record.get('evidence_refs'), ids)):
            raise ReviewError('draft text or source references missing')
        analysis = record.get('full_analysis')
        if (not isinstance(analysis, list) or len(analysis) != 3
                or any(not isinstance(b, dict)
                       or not all(isinstance(b.get(k), str) and b[k].strip() for k in ('label', 'text'))
                       or not valid_refs(b.get('evidence_refs'), ids) for b in analysis)):
            raise ReviewError('three source-supported analysis angles required')
    except (KeyError, TypeError, AttributeError) as error:
        raise ReviewError('invalid editorial record/evidence structure') from error
    level = record.get('analysis_level', 'BRIEF')
    kind = record.get('content_kind')
    if level not in ('BRIEF', 'FULL') or kind not in (None, 'news', 'practice', 'historical'):
        raise ReviewError('invalid reviewed analysis level or content kind')
    return {'analysis_level': level, **({'content_kind': kind} if kind else {}), 'id': article['id'], 'source_url': article['source_url'],
            'source_published_at': article.get('source_published_at'),
            'title': record['title'], 'summary': record['summary'],
            'full_analysis': [{k: b[k] for k in ('label', 'text', 'angle') if k in b} for b in analysis]}


def candidate_copy(candidate, date, root=ROOT):
    data = read_review(date, root)
    # A legacy ID can collide or change when discovery order changes. Match the
    # exact source URL first; validate_record still binds date and evidence hash.
    matches = [record for record in (data or {}).get('items', {}).values()
               if record.get('source_url') == candidate['source_url']]
    if len(matches) > 1:
        candidate['scheduled_review'] = {'status': 'rejected', 'reason': 'ambiguous review source URL'}
        return None, ['ambiguous review source URL']
    record = matches[0] if matches else None
    if record is None:
        from editorial_reserve import approved_reserve
        entry = approved_reserve(root, date).get(candidate['source_url'])
        if entry is None:
            return None, []
        data, record = entry
    reviewed_on = data['date']
    article = {'id': candidate['candidate_id'], 'source_url': candidate['source_url'],
               'source_published_at': candidate['meta'].get('published'),
               'evidence': candidate['meta'].get('article_evidence') or {}}
    try:
        age_errors = source_window_errors(article, date)
        if age_errors:
            raise ReviewError('; '.join(age_errors))
        reader = validate_record(record, article, reviewed_on)
        candidate['scheduled_review'] = {'status': 'approved', 'source_run_id': data['source_run_id'],
            'source_evidence_sha256': article['evidence']['sha256'], 'reviewed_on': reviewed_on,
            'source_head_sha': data['source_head_sha'], 'revalidated_on': date,
            'method': 'second-pass-source-check'}
        return reader, []
    except ReviewError as error:
        candidate['scheduled_review'] = {'status': 'rejected', 'reason': str(error)}
        return None, [str(error)]


def validate_packet(data, packet, date):
    if packet.get('date') != date:
        raise ReviewError('packet edition mismatch')
    if packet.get('source_run_id') is not None and packet['source_run_id'] != data['source_run_id']:
        raise ReviewError('packet run mismatch')
    if packet.get('source_head_sha') is not None and packet['source_head_sha'] != data['source_head_sha']:
        raise ReviewError('packet commit mismatch')
    articles = {a['id']: a for a in packet['articles']}
    copies = []
    for cid, record in data['items'].items():
        if cid not in articles:
            raise ReviewError('reviewed ID absent from Collector artifact')
        copy = validate_record(record, articles[cid], date)
        copy['topic_ids'] = articles[cid].get('topic_ids', ['ai-3d'])
        copies.append(copy)
    from reader_quality import reader_errors
    errors = reader_errors(copies, date)
    if errors:
        raise ReviewError('; '.join(errors))
    return copies


def validate_run(data, run, date):
    try:
        local = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00')).astimezone(ZoneInfo('Asia/Taipei'))
        valid = (run['id'] == data['source_run_id'] and run['head_sha'] == data['source_head_sha']
                 and run['head_branch'] == 'main' and local.date().isoformat() == date
                 and run['name'] == 'Autonomous daily Collector'
                 and run['status'] == 'completed'
                 and run['conclusion'] in (('success', 'failure') if data.get('purpose') == 'reserve' else ('failure',)))
        if not valid:
            raise ReviewError('review must reference a genuine completed main Collector for this edition (release requires failure)')
    except (KeyError, TypeError, ValueError) as error:
        raise ReviewError('review source run invalid') from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('date')
    parser.add_argument('--packet', type=Path)
    parser.add_argument('--run-json', type=Path)
    parser.add_argument('--run-id-only', action='store_true')
    parser.add_argument('--review-file', type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', args.date):
        parser.error('date must be YYYY-MM-DD')
    try:
        data = read_review_file(args.review_file, args.date) if args.review_file else read_review(args.date)
        if data is None:
            raise ReviewError('editorial review file missing')
        if args.run_id_only:
            print(data['source_run_id'])
            return
        if not args.packet or not args.run_json:
            parser.error('--packet and --run-json required for source validation')
        validate_run(data, json.loads(args.run_json.read_text()), args.date)
        packet = json.loads(args.packet.read_text(encoding='utf-8'))
        copies = validate_packet(data, packet, args.date)
        from tracking_rules import review_scope_errors
        from collection_settings import load_settings
        errors = review_scope_errors(copies, packet, load_settings(ROOT), args.date)
        if errors:
            raise ReviewError('; '.join(errors))
        print(f'EDITORIAL REVIEW PASS: {args.date} records={len(copies)} source_run={data["source_run_id"]}')
    except (OSError, ValueError) as error:
        raise SystemExit(f'EDITORIAL REVIEW FAILED: {error}') from None


if __name__ == '__main__':
    main()
