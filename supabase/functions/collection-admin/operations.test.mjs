import test from 'node:test';import assert from 'node:assert/strict';import fs from 'node:fs';
import {receiptIssues,operations,validateControls,recentSource,taipeiDate} from './operations.mjs';
import {reserveInventory,recoveryAdvice,urlKey} from './supply.mjs';
test('inventory includes merged reserve, removes published duplicates and never counts unavailable or unreviewed copy',()=>{
 const settings={topics:[{id:'ai-3d',enabled:true}],sources:[{id:'example',base_url:'https://example.com/',enabled:true,topic_ids:['ai-3d']}]};
 const a={source_url:'https://www.example.com/new',source_published_at:'2026-11-18',title:'Approved',review:{approved:true}};
 const opts={published:new Set(['https://example.com/used']),held:new Set(),date:'2026-11-19',recentSource,settings};
 const reviews=[{date:'2026-11-18',source_run_id:123,items:{a,b:{...a,source_url:'https://example.com/used?utm_source=x'}}}];
 const rows=reserveInventory({items:[{...a,refresh_status:'temporarily-unavailable'},{...a,source_url:'https://example.com/unreviewed'}]},reviews,opts);
 assert.equal(rows.length,2);assert.equal(rows.find(x=>x.title==='Approved'&&x.approved).state,'source_unavailable');assert.equal(rows.find(x=>x.source_url.endsWith('unreviewed')).state,'awaiting_review');
 const ready=reserveInventory(null,reviews,opts);assert.equal(ready.length,1);assert.equal(ready[0].state,'recheck_required');assert.equal(ready[0].source_run_id,123);
 assert.equal(reserveInventory(null,reviews,{...opts,held:new Set([a.source_url])})[0].state,'held');
 assert.equal(urlKey('https://example.com/a?utm_source=x'),'https://example.com/a');
});
test('recovery distinguishes failed Publisher from bounded handoff and never reopens DONE',()=>{
 assert.equal(recoveryAdvice('DONE',[],null).action,'none');assert.equal(recoveryAdvice('PUBLISHING',[],null).action,'wait');
 assert.match(recoveryAdvice('PUBLISH_FAILED',[],null).next_step,/原 Publisher/);assert.equal(recoveryAdvice('HANDOFF_FAILED',[],{attempts:3}).action,'limit_reached');
});
const root=new URL('../../../',import.meta.url),read=p=>JSON.parse(fs.readFileSync(new URL(p,root)));
const date='2026-11-19',done=read(`data/publish/${date}.done.json`),canonical=read(`data/daily/${date}.json`),latest={date,publish_commit_sha:done.publish_commit_sha,site_url:done.site_url,receipt:`data/publish/${date}.done.json`,health:{date,publish_commit_sha:done.publish_commit_sha,state:'HEALTHY',checks:{pages:'pass'}}};
test('strict DONE matches real receipt and refuses date, URL, commit data and latest drift',()=>{assert.deepEqual(receiptIssues(date,done,canonical,latest,canonical),[]);for(const patch of [{daily_url:'https://wrong.invalid/'},{date:'2026-11-18'},{canonical:{ids:[],item_count:0}},{qa:{pages:'fail'}}])assert.ok(receiptIssues(date,{...done,...patch},canonical,latest,canonical).length);assert.ok(receiptIssues(date,done,canonical,{...latest,date:'2026-11-18'},canonical).length);assert.ok(receiptIssues(date,done,canonical,latest,{...canonical,items:[]}).length);});
test('controls cannot approve or write arbitrary data; twelve calendar months enforced',()=>{assert.throws(()=>validateControls({schema_version:1,held_urls:[],approved:true}));assert.throws(()=>validateControls({schema_version:1,held_urls:['https://a.test','https://a.test']}));assert.throws(()=>validateControls({schema_version:1,held_urls:['http://a.test']}));assert.equal(recentSource('2025-11-19',date),true);assert.equal(recentSource('2025-11-18',date),false);assert.equal(recentSource('2026-02-30',date),false);assert.equal(recentSource('2026-11-20',date),false);assert.equal(taipeiDate(new Date('2026-11-18T23:50:00Z')),date);});
function repo(files){return async p=>{if(p==='/git/ref/heads/main')return{object:{sha:'a'.repeat(40)}};const key=p.split('?')[0].replace('/contents/','');if(!(key in files))throw new Error('repository_404');return{sha:'b'.repeat(40),content:Buffer.from(JSON.stringify(files[key])).toString('base64')};};}

test('focused dashboard has no quota and keeps provenance across a full pending queue',async()=>{
 const settings=read('scripts/fixtures/focused-collection-admin.json');
 const rows=Array.from({length:1000},(_,i)=>({id:String(i),source_url:`https://80.lv/articles/item-${i}`,source_date:date,source_run_id:100+i,errors:['awaiting-editorial-review']}));
 const r=await operations(repo({'config/collection-admin.json':settings,'data/ops/collection-monitor.json':{date,pending_queue:rows}}),async()=>[],new Date('2026-11-19T00:00:00Z'));
 assert.equal(r.queue.length,1000);assert.equal(r.queue[999].source_run_id,1099);
 assert.equal(r.focused_tracking,true);assert.equal(r.daily_target,null);assert.equal(r.reserve_target,null);assert.equal(r.reserve_days,null);
});

test('same-day reserve batch is loaded alongside immutable release and removed from review queue',async()=>{
 const row={source_url:'https://example.com/reserve',source_published_at:date,title:'Reserve',review:{approved:true}};
 const files={'config/collection-admin.json':{topics:[{id:'ai-3d',enabled:true,target_items:30}],sources:[{id:'example',base_url:'https://example.com/',enabled:true,topic_ids:['ai-3d']}]},
  [`data/editorial-reviews/${date}.json`]:{date,source_run_id:123,items:{a:{...row,source_url:'https://example.com/a'}}},
  [`data/editorial-reviews/${date}-456.json`]:{date,purpose:'reserve',source_run_id:456,items:{b:row}},
  'data/ops/collection-monitor.json':{date,source_run_id:456,articles:[{id:'b',source_url:row.source_url,errors:['awaiting-editorial-review']}]}};
 const base=repo(files),github=async p=>p.startsWith('/contents/data/editorial-reviews?')?[{type:'file',name:date+'.json'},{type:'file',name:date+'-456.json'}]:base(p);
 const r=await operations(github,async()=>[],new Date(date+'T00:00:00Z'));
 assert.equal(r.reserve_count,2);assert.equal(r.queue.length,0);assert.equal(r.review_progress.merged_approved,2);assert.equal(r.review_progress.source_run_id,456);
});
test('failed review inventory is unknown, not zero available reserve',async()=>{
 const base=repo({}),github=async p=>{if(p.startsWith('/contents/data/editorial-reviews?'))throw Error('repository_403');return base(p);};
 const r=await operations(github,async()=>[],new Date('2026-11-19T00:00:00Z'));
 assert.equal(r.reserve_complete,false);assert.equal(r.reserve_count,null);assert.equal(r.reserve_days,null);assert.match(r.issues.join(''),/索引讀取不完整/);
});
test('missing Actions is unknown; skipped is not genuine; active publisher wins',async()=>{const github=repo({});const now=new Date('2026-11-19T00:00:00Z');assert.equal((await operations(github,async()=>{throw Error('rate limit');},now)).state,'UNKNOWN');assert.equal((await operations(github,async()=>[{name:'Autonomous daily Collector',status:'completed',conclusion:'skipped'}],now)).state,'NOT_STARTED');assert.equal((await operations(github,async()=>[{name:'Canonical intelligence publish',status:'in_progress'}],now)).state,'PUBLISHING');});
test('published rows are hidden and holds remain manageable without a current queue',async()=>{const files={'config/editorial-selection.json':{schema_version:1,held_urls:['https://example.com/hold']},'data/candidates/rolling-backlog.json':{items:[{id:'used',source_url:'https://example.com/used'},{id:'old',source_url:'https://example.com/old',source_published_at:'2024-01-01'}]},'data/candidates/published-registry-snapshot.json':{published_sources:[{id:'used',source_url:'https://example.com/used'}]}};const r=await operations(repo(files),async()=>[],new Date('2026-11-19T00:00:00Z'));assert.equal(r.queue[0].state,'held');assert.equal(r.reserve.length,1);assert.equal(r.reserve[0].state,'date_ineligible');assert.equal(r.reserve_count,0);});

import {isReviewFile,reviewAgenda,reservePlan,sourcePerformance} from './supply-plan.mjs';
test('supplement filenames and resumed review limits stay aligned with Python contract',()=>{
 assert.equal(isReviewFile('2026-12-04-123-supplement.json'),true);assert.equal(isReviewFile('2026-12-04-supplement.json'),false);
 const q=[{source_url:'https://example.com/a',state:'awaiting_review',evidence_date:date,source_run_id:123}];
 assert.equal(reviewAgenda(q,[],date).ready,1);
 const batch={source_run_id:123,purpose:'reserve'};assert.equal(reviewAgenda(q,[batch],date).rows[0].review_action,'review_supplement');
 assert.equal(reviewAgenda(q,[batch,{...batch,supplements:'parent'}],date).rows[0].review_action,'submission_limit');
 assert.equal(reviewAgenda(q,[{...batch,purpose:'release'}],date).ready,0);
 assert.equal(reviewAgenda(q,[],'2026-11-20').rows[0].review_action,'refresh_evidence');
});
test('reserve planning separates approved inventory, reusable practice and unverified future publication',()=>{
 const rows=[{state:'recheck_required',approved:true,content_kind:'practice'},{state:'recheck_required',approved:true,content_kind:'news',source_date:'2026-11-01'},{state:'held',approved:true}];
 const p=reservePlan(rows,{complete:true,date});assert.equal(p.target,40);assert.equal(p.pending_recheck,2);assert.equal(p.gap,38);assert.equal(p.practical,1);assert.equal(p.aging_news,1);assert.equal(p.verified_for_next_release,null);
 assert.equal(reservePlan(rows,{complete:false,date}).gap,null);
});
test('source advice distinguishes repeated inaccessible sources from unreviewed yield',()=>{
 const settings={sources:[{id:'x',name:'Example',base_url:'https://example.com/'}]},history=Array.from({length:3},(_,i)=>({date,source_run_id:i+1,sources:{x:{status:'blocked',candidates_found:0,evidence_extracted:0}}}));
 const rows=sourcePerformance(settings,{yield_history:history},[],[],[],null,date,true);assert.equal(rows[0].status,'repair_source');assert.equal(rows[0].published_today,null);assert.equal(rows[0].failures,3);
 assert.equal(sourcePerformance(settings,null,[],[],[],null,date,false)[0].approved_30d,null);
});
test('merged supplement changes live inventory without rewriting published snapshot',async()=>{
 const row={source_url:'https://example.com/supplement',source_published_at:date,content_kind:'practice',review:{approved:true}};
 const files={'config/collection-admin.json':{topics:[{id:'ai-3d',enabled:true}],sources:[{id:'example',base_url:'https://example.com/',enabled:true,topic_ids:['ai-3d']}]},[`data/editorial-reviews/${date}-456-supplement.json`]:{date,purpose:'reserve',source_run_id:456,items:{x:row}},[`data/daily/${date}.json`]:{date,metadata:{content_supply:{approved_reserve:0}}}};
 const base=repo(files),gh=async p=>p.startsWith('/contents/data/editorial-reviews?')?[{type:'file',name:date+'-456-supplement.json'}]:base(p);
 const result=await operations(gh,async()=>[],new Date(date+'T00:00:00Z'));assert.equal(result.reserve_count,1);assert.equal(result.publication_snapshot.counts.approved_reserve,0);assert.equal(result.reserve_plan.target,40);
});

import {credentialHealth} from './credential-health.mjs';
test('credential expiry comes from GitHub and missing metadata remains unknown',()=>{
 const now=new Date('2026-12-09T00:00:00Z');
 assert.equal(credentialHealth('2026-12-18 00:00:00 UTC',now).credential_status,'expiring');
 assert.equal(credentialHealth('2027-01-09 00:00:00 UTC',now).credential_status,'valid');
 assert.equal(credentialHealth(null,now).credential_expires_on,null);
 assert.equal(credentialHealth('bad date',now).credential_status,'unknown');
});
test('same evidence exclusion is not offered as another review; changed hash is reviewable',async()=>{
 const date='2026-11-19',url='https://80.lv/articles/one';
 const packet={date,source_run_id:456,pending_queue:[{id:'one',source_url:url,source_evidence_sha256:'a'.repeat(64),state:'awaiting_review',errors:['awaiting-editorial-review'],evidence_date:date,source_run_id:456}]};
 const files={'data/ops/collection-monitor.json':packet,[`data/editorial-exclusions/${date}-456.json`]:{date,source_run_id:456,items:{one:{source_url:url,source_evidence_sha256:'a'.repeat(64),reason:'evidence does not support claim'}}}};
 const base=repo(files),gh=async p=>p.startsWith('/contents/data/editorial-exclusions?')?[{type:'file',name:date+'-456.json'}]:base(p);
 let result=await operations(gh,async()=>[],new Date(date+'T00:00:00Z'));
 assert.equal(result.queue[0].state,'editorial_excluded');assert.equal(result.review_progress.ready_to_resume,0);
 packet.pending_queue[0].source_evidence_sha256='b'.repeat(64);
 result=await operations(gh,async()=>[],new Date(date+'T00:00:00Z'));
 assert.equal(result.queue[0].state,'awaiting_review');assert.equal(result.review_progress.ready_to_resume,1);
 packet.pending_queue=[];
 result=await operations(gh,async()=>[],new Date(date+'T00:00:00Z'));
 assert.equal(result.queue.length,1);assert.equal(result.review_progress.excluded,1);assert.equal(result.review_progress.ready_to_resume,0);
});

import {decodeContents,decode} from './settings-flow.mjs';
test('large UTF-8 inventory is decoded without per-byte boxed arrays',()=>{
 const s='內容測試🌍'.repeat(90000);
 assert.equal(decode({encoding:'none',rawText:JSON.stringify({s})}).s,s);
 assert.throws(()=>decode({encoding:'none',rawText:'{'}));
 assert.equal(decodeContents(Buffer.from(s).toString('base64').replace(/.{76}/g,'$&\n')),s);
});
