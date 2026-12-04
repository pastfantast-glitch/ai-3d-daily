import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {categories,projectSettings,unprojectSettings,categoryItems,visibleCategories,validateCategories} from './category-model.mjs';
import {validateSettings} from './supabase/functions/collection-admin/policy.mjs';
import {connectTopic,moveConnection,validateGraphDraft,removeCustomCategory} from './admin-graph-model.mjs';
import {mergeSettings} from './admin-studio-model.mjs';
const raw=JSON.parse(readFileSync(new URL('./scripts/fixtures/collection-admin.json',import.meta.url)));
const daily=JSON.parse(readFileSync(new URL('./data/daily/2026-11-27.json',import.meta.url)));
test('legacy six categories become editable nodes without changing canonical topic bindings',()=>{
 const view=projectSettings(raw),back=unprojectSettings(view);validateSettings(back);
 assert.equal(view.topics.length,6);assert.deepEqual(back.sources,raw.sources);assert.deepEqual(back.topics,raw.topics);
 for(const c of categories(raw))assert.deepEqual(categoryItems(daily.items,c,raw).map(i=>i.id),daily.items.filter(i=>i.category===c.id).map(i=>i.id));
 assert.equal(view.topics.some(t=>t.id==='top5'),false);
});
test('connection edits, undo values and remote merge preserve independent collection data',()=>{
 const view=projectSettings(raw),s=view.sources[0],id=view.topics[0].id;
 const changed=connectTopic(view,s.id,id,false),back=unprojectSettings(changed);
 assert(!back.navigation[0].source_ids.includes(s.id));assert(view.sources[0].topic_ids.includes(id));
 assert.deepEqual(back.sources[0].topic_ids,raw.sources[0].topic_ids);
 const remote=structuredClone(view);remote.topics[1].name='Changed name';
 const merged=mergeSettings(view,changed,remote);assert.equal(merged.conflicts.length,0);assert.equal(merged.settings.topics[1].name,'Changed name');validateGraphDraft(merged.settings);
 let disconnected=view;for(const t of view.topics)disconnected=connectTopic(disconnected,s.id,t.id,false);
 assert.equal(disconnected.sources[0].enabled,false);assert.equal(unprojectSettings(disconnected).sources[0].enabled,false);
 assert.throws(()=>moveConnection(view,s.id,id,'top5'));
});
test('multi-category rules deduplicate IDs, honor exclusions and manual corrections, and hide empty tabs',()=>{
 const settings=unprojectSettings(projectSettings(raw));const item=daily.items[0],c=structuredClone(settings.navigation[0]);
 c.id='custom-tab';c.include_terms=['unmatched fixture'];c.manual_urls=[item.source_url];c.hide_empty=true;
 settings.navigation.push(c);validateSettings(settings);
 assert.equal(categoryItems([item,item],c,settings).length,1);assert(visibleCategories(settings,[item]).some(x=>x.id===c.id));
 c.excluded_urls=[item.source_url];assert.equal(categoryItems([item],c,settings).length,0);assert.throws(()=>validateCategories(settings.navigation,settings.sources));
 c.manual_urls=[];assert(!visibleCategories(settings,[item]).some(x=>x.id===c.id));
 c.excluded_urls=[];c.include_terms=[item.title];c.source_ids=[];assert.equal(categoryItems([item],c,settings).length,0);
});
test('published memberships survive paused sources; malformed and empty live supply cannot activate',()=>{
 const s=unprojectSettings(projectSettings(raw)),c=s.navigation.find(c=>c.id===daily.items[0].category);c.source_ids=[];
 assert.equal(categoryItems([daily.items[0]],c,s).length,1);
 for(const c of s.navigation)c.enabled=false;assert.throws(()=>validateSettings(s));validateSettings(s,{draft:true});
 assert.throws(()=>validateCategories([{...categories(raw)[0],id:'top5'}],raw.sources));
});
test('source-language classification survives translation and manual exclusion can correct it',()=>{
 const settings=unprojectSettings(projectSettings(raw));const c={...settings.navigation[0],id:'cloth-workflow',include_terms:['cloth'],source_ids:[]};
 const item={id:'translated',title:'布料製作',source_url:'https://example.com/article',navigation_category_ids:['cloth-workflow']};
 assert.equal(categoryItems([item],c,settings).length,1);
 c.excluded_urls=[item.source_url];assert.equal(categoryItems([item],c,settings).length,0);
});
import {categoryStatus,newCategoryVisibility,saveControl} from './admin-category-state.mjs';
test('new categories keep an empty homepage entry and report real application state',()=>{
 const active=unprojectSettings(projectSettings(raw)),draft=structuredClone(active);
 const c={...structuredClone(draft.navigation[0]),id:'test',name:'test',...newCategoryVisibility,include_terms:['unmatched fixture'],source_ids:['80-level']};draft.navigation.push(c);
 const context={settings:draft,active,saved:draft,validation:{state:'PASSED'},publicState:{settings:active,date:daily.date,items:daily.items}};
 assert.match(categoryStatus('test',context).application,/待套用/);
 assert.match(categoryStatus('test',context).homepage,/尚未套用/);
 context.active=draft;assert.match(categoryStatus('test',context).homepage,/等待設定部署/);
 context.publicState.settings=draft;
 const shown=categoryStatus('test',context);assert.equal(shown.application,'已套用');assert.match(shown.homepage,/0 篇，保留空分類入口/);
 assert(visibleCategories(draft,daily.items).some(x=>x.id==='test'));
});
test('homepage reasons distinguish empty, hidden, disabled, and unavailable data',()=>{
 const settings=unprojectSettings(projectSettings(raw)),c=settings.navigation[0];c.include_terms=['unmatched fixture'];c.hide_empty=true;
 const context={settings,active:settings,saved:settings,publicState:{settings,date:daily.date,items:daily.items}};
 assert.match(categoryStatus(c.id,context).homepage,/0 篇.*空分類隱藏/);
 c.visible=false;assert.match(categoryStatus(c.id,context).homepage,/未勾選/);
 c.enabled=false;assert.match(categoryStatus(c.id,context).homepage,/已停用/);
 context.publicState={};assert.match(categoryStatus(c.id,context).homepage,/狀態未知/);
});
test('changed drafts do not masquerade as applied homepage configuration',()=>{
 const active=unprojectSettings(projectSettings(raw)),settings=structuredClone(active);settings.navigation[0].name='Draft name';
 const s=categoryStatus(settings.navigation[0].id,{settings,active,saved:active,publicState:{settings:active,date:daily.date,items:daily.items}});
 assert.equal(s.application,'未儲存草稿');assert.match(s.homepage,/草稿尚未生效/);
});
test('save control distinguishes no changes, pending validation, and real work',()=>{
 assert.equal(saveControl({dirty:false,busy:false}).busy,false);
 assert.match(saveControl({dirty:false,busy:false}).reason,/沒有未儲存/);
 assert.match(saveControl({dirty:false,validation:{draft:{}}}).reason,/查看驗證結果並套用/);
 assert.equal(saveControl({dirty:true,busy:false}).disabled,false);
 assert.equal(saveControl({dirty:true,busy:true}).busy,true);
});

test('deleting a custom category removes its links but preserves articles and collection snapshots',()=>{
 const original=projectSettings(raw),view=structuredClone(original),beforeDaily=JSON.stringify(daily);
 view.topics.push({...structuredClone(view.topics[0]),id:'delete-me',name:'Delete me',include_terms:['fixture']});
 view.sources[0].topic_ids.push('delete-me');view.sources[1].topic_ids=['delete-me'];
 const before=JSON.stringify(view),next=removeCustomCategory(view,'delete-me'),back=unprojectSettings(next);
 assert.equal(JSON.stringify(view),before);assert(!next.topics.some(t=>t.id==='delete-me'));
 assert(next.sources.every(s=>!s.topic_ids.includes('delete-me')));
 assert.equal(next.sources[0].enabled,view.sources[0].enabled);assert.equal(next.sources[1].enabled,false);
 assert.deepEqual(next._collection,view._collection);assert.deepEqual(back.topics,raw.topics);
 assert.equal(JSON.stringify(daily),beforeDaily);assert.equal(back.sources.length,raw.sources.length);
 assert(!back.navigation.some(t=>t.id==='delete-me'));validateSettings(back);
 for(const id of [...original.topics.map(t=>t.id),'ai-3d','top5','missing'])assert.throws(()=>removeCustomCategory(original,id));
});
test('category deletion can be undone as a whole and refuses remote edits to deleted category',()=>{
 const base=projectSettings(raw);base.topics.push({...structuredClone(base.topics[0]),id:'delete-me',include_terms:['fixture']});base.sources[0].topic_ids.push('delete-me');
 const removed=removeCustomCategory(base,'delete-me'),remote=structuredClone(base);remote.topics.at(-1).name='Remote edit';
 assert(mergeSettings(base,removed,remote).conflicts.includes('topics/delete-me'));
 assert.equal(mergeSettings(base,removed,base).settings.topics.some(t=>t.id==='delete-me'),false);
});

test('graph source ordering does not falsely report tracking settings awaiting deployment',()=>{
 const live=JSON.parse(readFileSync(new URL('./scripts/fixtures/focused-collection-admin.json',import.meta.url)));
 const view=unprojectSettings(projectSettings(live));
 for(const c of view.navigation){
  c.source_ids.reverse();if(c.tracking){c.tracking.events.reverse();c.tracking.subjects.reverse();}
 }
 const id='daily-news',context={settings:view,active:view,saved:view,publicState:{settings:live,date:'2026-12-02',items:[]}};
 assert.equal(categoryStatus(id,context).application,'已套用');
 assert.doesNotMatch(categoryStatus(id,context).homepage,/舊設定|等待部署/);
 context.publicState.settings=structuredClone(live);
 context.publicState.settings.navigation.find(c=>c.id===id).tracking.lookback_days=0;
 assert.match(categoryStatus(id,context).homepage,/等待部署/);
});

import {contentPurpose} from './reader-content.mjs';
test('older news never becomes a tutorial and software mentions do not invent compatibility',()=>{
 const p=contentPurpose({title:'Blender 更新',content_kind:'news',source_published_at:'2026-11-01'},'2026-12-04');assert.equal(p.kind,'news');assert.match(p.timing,/較早新聞/);assert.deepEqual(p.tools,['Blender']);
 assert.equal(contentPurpose({title:'更新',source_published_at:'2026-12-04'},'2026-12-04').kind,'reference');
 assert.equal(contentPurpose({content_kind:'practice',source_published_at:'2026-03-01'},'2026-12-04').kind,'historical');
 assert.equal(contentPurpose({source_published_at:'2026-02-30'},'2026-12-04').kind,'unknown');
});
