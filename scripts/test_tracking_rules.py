import copy
import json
from pathlib import Path
import unittest
from tracking_rules import matches, focused, validate_rule, reviewed_routes, release_errors, review_scope_errors
from collection_settings import load_settings, validate_settings, topic_matches, effective_hybrid
from discovery_hybrid import registered_source_probe_plan, load_hybrid_config
from intelligence_v2 import validate_v2_dataset, load_config

ROOT=Path(__file__).resolve().parents[1]
DATE='2026-12-02'

class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.s=json.loads((ROOT/'scripts/fixtures/focused-collection-admin.json').read_text('utf-8'))
        self.news=next(c for c in self.s['navigation'] if c['id']=='daily-news')
        self.tool=next(c for c in self.s['navigation'] if c['id']=='track-blender')
    def test_five_scoped_sources_are_checked_daily(self):
        self.assertTrue(focused(self.s));validate_settings(self.s)
        h=effective_hybrid(load_hybrid_config(),self.s)
        for d in ('2026-12-02','2026-12-03','2026-12-04'):
            self.assertEqual(set(registered_source_probe_plan(d,h)['selected']),{'80-level','cg-channel','cgworld-jp','3dnchu','blender-official'})
    def test_tool_and_event_are_both_required(self):
        r=self.tool['tracking']
        for title,want in [('Blender update',True),('Blender tutorial',True),('Unity update',False),('Blender gallery',False),('Blender updates',True),('Blender released',True)]:
            self.assertEqual(matches({'title':title,'published':DATE},r,DATE),want,title)
    def test_news_calendar_boundary_and_missing_date(self):
        for day,want in [('2026-12-02',True),('2026-12-01',True),('2026-11-30',False),('2026-12-03',False),('',False)]:
            self.assertEqual(matches({'title':'Tool released','published':day},self.news['tracking'],DATE),want)
    def test_source_relevance_exclusion_and_calendar_year_still_apply(self):
        source=next(s for s in self.s['sources'] if s['id']=='80-level')
        meta={'title':'Blender tutorial','published':DATE}
        self.assertEqual(topic_matches(meta,source,self.s,True,DATE),['ai-3d'])
        for change in [{'published':'2025-12-01'},{'title':'Blender black friday update'}]:
            self.assertEqual(topic_matches({**meta,**change},source,self.s,True,DATE),[])
        self.assertEqual(topic_matches(meta,source,self.s,False,DATE),[])
        self.assertEqual(topic_matches(meta,{'id':'godot-official','topic_ids':['ai-3d']},self.s,True,DATE),[])
    def test_review_decides_news_not_keyword(self):
        c={'meta':{'title':'Tool released','published':DATE},'source_id':'80-level','reader_copy':{'content_kind':'practice'}}
        self.assertEqual(reviewed_routes(c,self.s,DATE),[])
        c['reader_copy']['content_kind']='news'
        self.assertEqual(reviewed_routes(c,self.s,DATE),['daily-news'])
    def test_small_edition_valid_and_empty_invalid_legacy_unchanged(self):
        original=json.loads((ROOT/'data/daily/2026-12-02.json').read_text('utf-8'))
        d=copy.deepcopy(original);d['items']=d['items'][:1];d['topic_items']=[]
        d['metadata']['collection_settings']=self.s
        errors=validate_v2_dataset(d,load_config())
        self.assertFalse(any('daily release minimum' in e for e in errors),errors)
        d['items']=[]
        self.assertTrue(any('daily release minimum' in e for e in validate_v2_dataset(d,load_config())))
        self.assertEqual(original,json.loads((ROOT/'data/daily/2026-12-02.json').read_text('utf-8')))
    def test_handoff_rejects_old_news_and_false_news(self):
        d={'date':DATE,'metadata':{'collection_settings':self.s},'items':[{'id':'a','content_kind':'practice','source_published_at':DATE,'navigation_category_ids':['daily-news']}]}
        self.assertTrue(any('reviewed news' in e for e in release_errors(d)))
        d['items'][0].update(content_kind='news',source_published_at='2026-11-30')
        self.assertTrue(any('outside window' in e for e in release_errors(d)))
        d['items'][0]['source_published_at']='2026-12-01';self.assertEqual(release_errors(d),[])
    def test_bad_rule_and_unknown_fields_rejected(self):
        r=self.tool['tracking']
        for change in [{'events':[]},{'subjects':[]},{'lookback_days':True},{'lookback_days':367},{'mode':'execute'},{'code':'run'}]:
            with self.assertRaises(ValueError):validate_rule({**r,**change})

    def test_pr_and_collector_use_original_source_routing(self):
        packet={'articles':[{'id':'a','source_url':'https://80.lv/articles/tool','source_title':'Blender released','source_published_at':DATE}]}
        copies=[{'id':'a','content_kind':'news'}]
        self.assertEqual(review_scope_errors(copies,packet,self.s,DATE),[])
        packet['articles'][0]['source_title']='Unity tutorial'
        self.assertTrue(review_scope_errors(copies,packet,self.s,DATE))
        packet['articles'][0].update(source_title='Tool released',source_published_at='2026-11-30')
        self.assertTrue(review_scope_errors(copies,packet,self.s,DATE))

    def test_fresh_indexes_precede_old_pending_queue_without_dropping_it(self):
        from run_daily_collector import prioritize_source_links
        indexed=[('https://example.com/new','New')]
        queue=[('https://example.com/old','Old')]
        self.assertEqual(prioritize_source_links(indexed,queue,True),indexed+queue)
        self.assertEqual(prioritize_source_links(indexed,queue,False),queue+indexed)

if __name__=='__main__':unittest.main()
