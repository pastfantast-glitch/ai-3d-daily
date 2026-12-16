import copy
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from collection_queue import merge_queue, pending_seeds, index_url, reconcile
from editorial_exclusions import validate, matching_exclusion
from editorial_review import ReviewError
from review_window import review_window, fresh_first


class SupplyReliabilityTests(unittest.TestCase):
    def test_reviewed_supply_only_and_flexible_features(self):
        from review_window import allocation, feature_order, release_key
        from review_window import fresh_first
        day = '2026-12-16'
        def item(i,title,kind='practice',boost=0):
            return dict(source_id=str(i),source_url=str(i),ranking_score=100-i+boost,
                        base_ranking_score=100-i,category='general',meta=dict(published=day),
                        reader_copy=dict(title=title,content_kind=kind,analysis_level='BRIEF'))
        rows = [item(1,'UE 5.9 正式版','news'),item(2,'Unreal Engine 5.9','news'),
                item(3,'模擬技術'),item(4,'新工具'),item(5,'製作流程'),item(6,'我的偏好','practice',1)]
        self.assertEqual([x['source_id'] for x in feature_order(rows,day)], list('134562'))
        self.assertIsNone(release_key('UE 5.9 Preview'))
        self.assertNotEqual(release_key('UE 5.9.1'),release_key('UE 5.9'))
        rows[1]['reader_copy']['analysis_level']='FULL'
        self.assertEqual(feature_order(rows,day)[0],rows[1])
        for n,news,expected in [(34,0,20),(65,10,25),(70,10,30),(50,24,24),(32,31,30)]:
            batch=fresh_first([item(i,'稿件','news' if i<news else 'practice') for i in reversed(range(n))],day)
            self.assertEqual(allocation(batch,day,20,30),(expected,n,news))
            self.assertTrue(all(i['reader_copy']['content_kind']=='news' for i in batch[:min(news,30)]))

    def test_observation_rotation_and_rate_limit_recovery(self):
        from source_yield import observation_days
        from handoff_diagnostics import save_failure
        history=[dict(date=f'2026-12-0{k}',sources={'x':dict(status='blocked')}) for k in (1,2,3)]
        self.assertEqual(sum(observation_days({'yield_history':history},'x',f'2026-12-0{k}') for k in (4,5,6)),2)
        with tempfile.TemporaryDirectory() as tmp:
            from handoff_diagnostics import recovery_error
            from unittest.mock import patch
            root, day = Path(tmp), '2026-12-16'
            def save(output):
                return save_failure(root,day,'pre-request','current-main-ci-failed',output,1)
            save('HTTP Error 403: Forbidden')
            self.assertTrue(recovery_error(root,day))
            signal = 'MAIN_CI_RATE_LIMITED=1\nMAIN_CI_RETRY_AFTER=600'
            with patch('handoff_diagnostics.time.time',return_value=1000):
                save(signal)
                self.assertIn('cooldown',recovery_error(root,day))
            with patch('handoff_diagnostics.time.time',return_value=1601):
                self.assertIsNone(recovery_error(root,day))
                save(signal)
                self.assertIn('limit reached',recovery_error(root,day))

    def test_source_budgets_keep_rotation_queue_and_total_bound(self):
        from source_yield import budgets, source_health
        ids = ['a','b','c','d']
        rows = {sid:dict(status='checked',evidence_extracted=int(sid in ('a','b'))) for sid in ids}
        rows['d']['status']='not-scheduled'
        history = [dict(date=f'2026-12-0{d}',sources=rows) for d in [1,1,2,3]]
        m = dict(yield_history=history,yield_inventory={'a':{'approved_30d':1}})
        self.assertEqual([source_health(m,s,'2026-12-03') for s in ids],['stable','low','abnormal','trial'])
        self.assertEqual(source_health(m,'c','2026-12-02'),'trial')
        self.assertEqual(source_health(m,'a','2027-01-04'),'trial')
        sizes=budgets(m,'2026-12-03',ids,{'c':list(range(37))},40,50)
        self.assertEqual(sizes,{'a':48,'b':35,'c':37,'d':40})
        self.assertEqual(sum(sizes.values()),160)
        self.assertEqual(budgets(m,'2026-12-03',ids,{},40,50)['a'],50)

    def test_unreadable_source_returns_diagnostic_without_aborting_collector(self):
        from unittest.mock import patch
        import requests
        from run_daily_collector import source_probe
        source={'id':'fixture','domain':'example.org'}
        runtime={'http':{'timeout_seconds':1},'discovery':{'max_links_per_endpoint':2,'max_pages_per_source':1,'refill_pages_per_source':0}}
        for status,error,expected in [(403,'http-403','blocked'),(0,'timeout','unavailable'),(200,'','unavailable')]:
            with self.subTest(status=status), patch('run_daily_collector.fetch',return_value={'url':'https://example.org/news','status':status,'error':error}):
                candidates,record=source_probe(source,['https://example.org/news'],runtime,requests.Session(),'2026-12-09',set())
            self.assertEqual(candidates,[])
            self.assertEqual(record['status'],expected)
            self.assertEqual(record['reason'],error or 'http-200')
            self.assertEqual(record['candidates_found'],0)

    def test_changed_body_reopens_but_unchanged_exclusion_does_not(self):
        url='https://80.lv/articles/one'
        decisions={(url,'a'*64):dict(source_run_id=123,date='2026-12-09',reason='unsupported claims')}
        row=dict(source_url=url,state='awaiting_review',source_evidence_sha256='a'*64,source_run_id=124)
        self.assertEqual(reconcile(row,decisions,'2026-12-09')['state'],'editorial_excluded')
        row['source_evidence_sha256']='b'*64
        self.assertEqual(reconcile(row,decisions,'2026-12-09')['state'],'awaiting_review')
        self.assertIsNone(matching_exclusion({(url,''):dict(source_run_id=123)},url,'',124))

    def test_indexes_and_archive_do_not_displace_active_candidates(self):
        rows=[dict(source_url=f'https://80.lv/articles/old-{i}',state='rejected',errors=['topic']) for i in range(1000)]
        rows.append(dict(source_url='https://80.lv/articles/category?slug=games',state='discovered',errors=['deferred']))
        current=dict(date='2026-12-09',source_run_id=1,source_head_sha='a'*40,sources={},articles=[dict(source_url='https://80.lv/articles/new',errors=['awaiting-editorial-review'])])
        with tempfile.TemporaryDirectory() as tmp:
            result=merge_queue(current,dict(date='2026-12-08',pending_queue=rows),Path(tmp))
        self.assertEqual(len(result['pending_queue']),1)
        self.assertEqual(result['pending_queue'][0]['source_url'],'https://80.lv/articles/new')
        self.assertEqual(result['archive_overflow'],1)
        self.assertTrue(result['queue_complete'])
        self.assertTrue(index_url('https://80.lv/articles/category?slug=foo'))
        self.assertFalse(index_url('https://80.lv/articles/category-design-in-blender'))

    def test_repeated_unavailable_has_bounded_retry_delay(self):
        url='https://80.lv/articles/a'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data/ops').mkdir(parents=True)
            row=dict(source_url=url,state='source_unavailable',errors=['http-403'],failed_attempts=3,last_attempt_on='2026-12-09')
            (root/'data/ops/collection-monitor.json').write_text(json.dumps({'pending_queue':[row]}))
            settings={'sources':[{'id':'s','base_url':'https://80.lv','enabled':True}]}
            self.assertEqual(pending_seeds(root,'2026-12-10',settings,set()),{})
            self.assertEqual(pending_seeds(root,'2026-12-16',settings,set()),{'s':[(url,'')]})

    def test_exclusions_reject_extra_body_and_wrong_evidence(self):
        data=dict(schema_version=1,date='2026-12-09',source_run_id=1,source_head_sha='a'*40,reviewer='chatgpt-scheduled-task',items={'one':dict(source_url='https://example.org/a',source_published_at=None,source_evidence_sha256='',reason='body missing')})
        validate(data)
        extra=copy.deepcopy(data);extra['items']['one']['body']='raw body'
        with self.assertRaises(ReviewError):validate(extra)
        packet=dict(date=data['date'],source_run_id=1,source_head_sha='b'*40,articles=[])
        with self.assertRaises(ReviewError):validate(data,packet)

    def test_publisher_containers_and_empty_overlay_links(self):
        from run_daily_collector import extract_links, article_like_url
        from article_evidence import extract_article_evidence
        html='<nav><a href="/blog/ignore">Ignore navigation</a></nav><a href="/blog/new-tool"></a>'
        self.assertEqual(extract_links(html,'https://unity.com/blog','unity.com',10),[('https://unity.com/blog/new-tool','new tool')])
        self.assertFalse(article_like_url('https://unity.com/products/unity-engine'))
        self.assertFalse(article_like_url('https://80.lv/articles/category?slug=games'))
        first='The first supported production workflow explains concrete steps and technical constraints. '*3
        second='A second paragraph explains the implementation and its documented limitations in detail. '*3
        for url,html in [
            ('https://unity.com/blog/new-tool',f'<div class="portable-text-base"><p>{first}</p><p>{second}</p></div>'),
            ('https://www.sidefx.com/community/new-tool/',f'<div class="is-wrapper"><p>{first}</p><p>{second}</p></div>'),
            ('https://www.unrealengine.com/news/new-tool',f'<div class="article-container"><span class="cosmos-rich-text">{first}</span><span class="cosmos-rich-text">{second}</span></div>')]:
            evidence=extract_article_evidence(html+'<footer><p>UNSUPPORTED FOOTER</p></footer>',url)
            self.assertEqual(evidence['status'],'extracted',url)
            self.assertEqual(len(evidence['blocks']),2)
            self.assertNotIn('UNSUPPORTED',str(evidence))

    def test_editorial_deadline_falls_back_without_approving_anything(self):
        fresh=dict(meta={'published':'2026-12-08'})
        runtime={'editorial_window':{'enabled':True,'release_after_local':'09:00'}}
        early=datetime(2026,12,8,23,0,tzinfo=timezone.utc)
        late=datetime(2026,12,9,1,0,tzinfo=timezone.utc)
        errors=[(fresh,['awaiting-editorial-review'])]
        self.assertTrue(review_window('2026-12-09',errors,runtime,early)['defer'])
        self.assertFalse(review_window('2026-12-09',errors,runtime,late)['defer'])
        self.assertFalse(review_window('2026-12-09',errors,runtime,early,enabled=False)['defer'])
        self.assertFalse(review_window('2026-12-09',[(fresh,['evidence-insufficient'])],runtime,early)['defer'])
        self.assertFalse(review_window('2026-12-08',errors,runtime,early)['defer'])
        old=dict(meta={'published':'2026-10-01'},reader_copy={'content_kind':'practice'})
        fresh['reader_copy']={'content_kind':'news'}
        self.assertEqual(fresh_first([old,fresh],'2026-12-09'),[fresh,old])


if __name__=='__main__':unittest.main()
