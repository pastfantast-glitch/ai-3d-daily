"""Regression coverage for a published candidate whose receipt is still pending."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from check_release_preflight import fixture_date
import wait_for_pages_deployment as pages

SHA = 'a' * 40
NAME = 'pages build and deployment'


class ReleaseVerificationTests(unittest.TestCase):
    def test_receipt_lag_does_not_replay_old_homepage(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'data/daily').mkdir(parents=True)
            (root / 'data/publish').mkdir()
            for date in ['2026-12-02', '2026-12-03']:
                (root / f'data/daily/{date}.json').write_text(json.dumps({'date': date}))
            receipt = root / 'data/publish/latest-success.json'
            receipt.write_text('{"date":"2026-12-02"}')
            self.assertEqual(fixture_date(root), '2026-12-03')
            self.assertEqual(json.loads(receipt.read_text())['date'], '2026-12-02')
            (root / 'data/daily/2026-12-03.json').unlink()
            self.assertEqual(fixture_date(root), '2026-12-02')

    def run_row(self, **kw):
        return dict(id=7, head_sha=SHA, name=NAME, status='completed', conclusion='success', **kw)

    def test_dynamic_run_visible_only_without_filter(self):
        row = self.run_row()
        with patch.object(pages, 'github_json', side_effect=[{'workflow_runs': []}, {'workflow_runs': [row]}]) as get:
            self.assertEqual(pages.latest_pages_run('owner/repo', SHA, NAME, 20), row)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(get.call_args.args[1], '/actions/runs?per_page=100')

    def test_wrong_sha_and_other_workflow_never_accepted(self):
        rows = [{**self.run_row(), 'head_sha': 'b' * 40}, {**self.run_row(), 'name': 'Other workflow'}]
        with patch.object(pages, 'github_json', side_effect=[{'workflow_runs': []}, {'workflow_runs': rows}]):
            self.assertIsNone(pages.latest_pages_run('owner/repo', SHA, NAME, 20))

    def test_newer_failed_attempt_is_not_hidden_by_success(self):
        rows = [self.run_row(), {**self.run_row(), 'run_attempt': 2, 'conclusion': 'failure'}]
        with patch.object(pages, 'github_json', return_value={'workflow_runs': rows}) as get:
            result = pages.latest_pages_run('owner/repo', SHA, NAME, 20)
            self.assertEqual(result['conclusion'], 'failure')
            self.assertEqual(get.call_count, 1)

    def test_malformed_api_fails_closed(self):
        with patch.object(pages, 'github_json', return_value={}):
            with self.assertRaises(ValueError):
                pages.latest_pages_run('owner/repo', SHA, NAME, 20)


if __name__ == '__main__':
    unittest.main()
