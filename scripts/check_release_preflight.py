"""Replay preparation and rendering in a disposable copy; never publish or fetch.

The latest canonical date supplies a real fixture, including its session and
decision ledger. The isolated fixture omits DONE and today's HTML to exercise a first publication.
No credentials, Git metadata, ignored evidence, or new source content is copied.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def focused_fixture(root, date):
    """Isolated one-article fixture; never evidence of a real collection run."""
    from collection_settings import effective_hybrid
    from discovery_hybrid import load_hybrid_config, registered_source_probe_plan
    path=root/f'data/daily/{date}.json'
    data=json.loads(path.read_text('utf-8'))
    settings=json.loads((ROOT/'scripts/fixtures/focused-collection-admin.json').read_text('utf-8'))
    enabled={c['id'] for c in settings['navigation'] if c.get('enabled')}
    item=next((i for i in data['items'] if enabled.intersection(i.get('navigation_category_ids', []))), None)
    if item is None:
        # Older broad editions predate explicit tool routes.
        item=next(i for i in data['items'] if 'blender.org/' in i['source_url'])
        item['navigation_category_ids']=['track-blender']
    data['items']=[item]; data['topic_items']=[]
    data['metadata'].pop('append_edition', None)  # Synthetic subset is not an append.
    data['metadata']['collection_settings']=settings
    probe=data['metadata']['discovery_coverage']['registered_source_probe']
    plan=registered_source_probe_plan(date,effective_hybrid(load_hybrid_config(),settings))
    probe['initial_selected']=plan['selected'];probe['refill_selected']=[]
    probe['sources']={k:v for k,v in probe['sources'].items() if k in plan['selected']}
    # Test attempts are synthetic; retained prose and its approvals are unmodified.
    for row in probe['sources'].values():
        if row['status']=='not-scheduled':
            row.update(status='checked',method='latest-index')
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n','utf-8')
    for manifest_path in (root/'assets/visual/manifest.json',root/f'assets/visual/{date}/manifest.json'):
        manifest=json.loads(manifest_path.read_text('utf-8'))
        manifest['entries']=[x for x in manifest['entries'] if x['id']==item['id']]
        manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n','utf-8')
    ledger_path=root/f'data/candidates/decision-ledger/{date}.json'
    ledger=json.loads(ledger_path.read_text('utf-8'))
    for row in ledger['items']:
        if row['decision']=='selected' and row['candidate_id']!=item['id']:
            row.update(decision='backlog',reason_code='isolated-test-not-selected')
    ledger_path.write_text(json.dumps(ledger,ensure_ascii=False,indent=2)+'\n','utf-8')


def fixture_date(root):
    # Receipts can lag an already rendered candidate after a deployment failure.
    # All homepage contracts select the latest canonical date: replay that same
    # date, never replace today's homepage with yesterday's receipt fixture.
    dates = sorted(p.stem for p in (root / 'data/daily').glob('20??-??-??.json'))
    if not dates:
        raise ValueError('No canonical fixture available for release preflight')
    return dates[-1]


def main():
    date = fixture_date(ROOT)
    names = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT).decode('utf-8').split('\0')
    with tempfile.TemporaryDirectory(prefix='ai3d-release-preflight-') as td:
        root = Path(td)
        for name in names:
            if not name:
                continue
            source = ROOT / name
            if source.is_file() and not source.is_symlink():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        # Test fixture only. The actual worktree receipt and canonical are untouched.
        (root / f'data/publish/{date}.done.json').unlink(missing_ok=True)
        (root / date / 'index.html').unlink(missing_ok=True)
        if '--focused-single' in sys.argv:
            focused_fixture(root,date)
        sequence = [('prepare_release_candidate.py', date), ('check_ready_contract.py', date),
            # Prepare restores public HTML. Rebuild the new day's seed just as
            # the publisher does, before navigating or rendering the archive.
            ('normalize_release_seed.py', date), ('check_release_input.py', date),
            ('render_daily_navigation.py',), ('render_home_archive_links.py',),
            ('render_information_architecture.py', date), ('build_intelligence.py', date),
            ('inject_visual_previews.py', date), ('render_topic_pages.py', date),
            ('apply_cache_bust.py', date), ('check_intelligence_contract.py',),
            ('check_visual_contract.py', date), ('check_home_contract.py',),
            ('check_daily_contract.py',), ('check_information_architecture.py', date),
            ('check_pages_tier_contract.py',), ('check_historical_regression.py', '--days', '4')]
        for script, *args in sequence:
            if script == 'inject_visual_previews.py' and (
                    (not (ROOT / f'data/publish/{date}.done.json').exists()
                     and not (root / 'assets/visual' / date / 'manifest.json').exists())
                    or '--offline-cards' in sys.argv):
                # A persisted Collector session precedes visual extraction. Exercise
                # the real fallback renderer in the disposable copy only.
                print('ISOLATED RELEASE: offline source cards (no network)', flush=True)
                subprocess.run([sys.executable, '-c',
                    "import sys; sys.path.insert(0, 'scripts'); "
                    "import extract_visual_assets as visual; from unittest.mock import patch; "
                    "patch.object(visual, 'request_with_retry', side_effect=OSError('offline preflight')).start(); "
                    "patch.object(visual, 'verified_visual_cache', return_value={}).start(); visual.main()",
                    date], cwd=root, check=True)
            print('ISOLATED RELEASE:', script, *args, flush=True)
            subprocess.run([sys.executable, str(root / 'scripts' / script), *args], cwd=root, check=True)
    print(f'ISOLATED RELEASE PASS: {date}; prepare/render/history gates, visual checks; no Discovery, network extraction, deployment or DONE written to repository.')


if __name__ == '__main__':
    main()
