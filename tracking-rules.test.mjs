import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {validateTracking,readTracking} from './tracking-rules.mjs';
import {projectSettings,unprojectSettings,validateCategories,matchesCategory} from './category-model.mjs';
import {validateSettings} from './supabase/functions/collection-admin/policy.mjs';
const config=JSON.parse(fs.readFileSync('scripts/fixtures/focused-collection-admin.json','utf8'));
test('real focused settings survive graph projection and server validation',()=>{
 const actual=validateSettings(unprojectSettings(projectSettings(config)));
 assert.deepEqual(actual.sources,config.sources);
 for(const c of config.navigation){const result=actual.navigation.find(x=>x.id===c.id);assert.deepEqual({...result,source_ids:[...result.source_ids].sort()},{...c,source_ids:[...c.source_ids].sort()});}
 assert.equal(config.sources.filter(s=>s.enabled).length,5);
 assert.equal(config.navigation.filter(c=>c.enabled).length,3);
});
test('form saves grouped AND rules without executing arbitrary expressions',()=>{
 const f=new FormData();for(const [k,v]of Object.entries({tracking_mode:'tool',tracking_subjects:'Blender\nBLENDER',tracking_events:'update\ntutorial',tracking_lookback_days:'30'}))f.set(k,v);
 assert.deepEqual(readTracking(f),{mode:'tool',subjects:['Blender','BLENDER'],events:['update','tutorial'],lookback_days:30});
 f.set('tracking_mode','news');assert.throws(()=>readTracking(f));
});
test('invalid or empty tracking rules fail closed',()=>{
 const r={mode:'tool',subjects:['Blender'],events:['update'],lookback_days:30};
 for(const patch of [{subjects:[]},{events:[]},{lookback_days:367},{lookback_days:true},{mode:'execute'}, {command:'run'}])assert.throws(()=>validateTracking({...r,...patch}));
 assert.doesNotThrow(()=>validateTracking({...r,mode:'news',subjects:[],lookback_days:1}));
});
test('tracking routes do not relabel existing archives',()=>{
 const c=config.navigation.find(c=>c.id==='daily-news');const item={title:'Blender released',source_url:'https://80.lv/articles/test',source_id:'80-level'};
 assert.equal(matchesCategory(item,c,config),false);
 assert.equal(matchesCategory({...item,navigation_category_ids:['daily-news']},c,config),true);
 const broken=structuredClone(config);broken.navigation.find(c=>c.id==='daily-news').tracking.events=[];
 assert.throws(()=>validateCategories(broken.navigation,broken.sources));
});
