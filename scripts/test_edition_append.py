import copy
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch
from edition_append import append_errors, copy_hash, load_base, pin_retained, preserve_copy, recheck_retained
from test_editorial_review import article, record, envelope, candidate, DATE


class AppendTests(unittest.TestCase):
    def fixture(self):
        old = {'id': 'old', 'source_url': 'https://example.com/a', 'title': '原文', 'summary': '摘要', 'full_analysis': []}
        base = {'items': [old], 'topic_items': []}
        data = {'items': [copy.deepcopy(old), {'id': 'new'}], 'metadata': {'append_edition': {'items': {'old': copy_hash(old)}}}}
        return base, data

    def test_superset_preserves_copy_but_allows_new_ranking(self):
        base, data = self.fixture()
        data['items'][0].update(rank_global=4, homepage_tier='next10', navigation_category_ids=['3d-production'])
        self.assertEqual(append_errors(data, base), [])

    def test_removed_changed_duplicate_and_no_addition_fail(self):
        base, data = self.fixture()
        for change in ('remove', 'change', 'duplicate', 'no-new'):
            bad = copy.deepcopy(data)
            if change == 'remove': bad['items'].pop(0)
            if change == 'change': bad['items'][0]['summary'] = '改稿'
            if change == 'duplicate': bad['items'].append(bad['items'][0])
            if change == 'no-new': bad['items'].pop()
            self.assertTrue(append_errors(bad, base), change)

    def test_forged_baseline_and_missing_commit_fail(self):
        base, data = self.fixture()
        base['items'][0]['title'] = '不符原版'
        self.assertTrue(append_errors(data, base))
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError): load_base(Path(td), DATE)

    def test_pinning_survives_high_scoring_new_candidates(self):
        base, data = self.fixture()
        rows = [{'candidate_id': 'new'}, {'candidate_id': 'old'}]
        self.assertEqual(pin_retained(rows, base, 30)[0]['candidate_id'], 'old')
        with self.assertRaises(ValueError): pin_retained(rows[:1], base, 30)
        with self.assertRaises(ValueError): pin_retained(rows, base, 1)
        data['items'][0]['summary'] = '不同'
        preserve_copy(data['items'], base)
        self.assertEqual(append_errors(data, base), [])

    def test_retained_body_must_match_existing_approval(self):
        a = article(); c = candidate(a); c['candidate_id'] = a['id']
        old = {**a, **record(a)}
        base = {'date': DATE, 'items': [old]}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); folder = root / 'data/editorial-reviews'; folder.mkdir(parents=True)
            (folder / f'{DATE}.json').write_text(json.dumps(envelope(a)), encoding='utf-8')
            recheck_retained([c], base, root)
            self.assertEqual(c['reader_copy']['title'], old['title'])
            c['meta']['article_evidence']['sha256'] = '0' * 64
            with self.assertRaises(ValueError): recheck_retained([c], base, root)


if __name__ == '__main__': unittest.main()
