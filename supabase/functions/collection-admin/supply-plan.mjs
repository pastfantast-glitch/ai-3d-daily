// Read-only planning: no approval, dispatch, or automatic source disable authority.
import {urlKey,sourceMatch} from './supply.mjs';
const days=(a,b)=>Math.floor((Date.parse(a+'T00:00:00Z')-Date.parse(b+'T00:00:00Z'))/86400000);
export const isReviewFile=name=>/^20\d{2}-\d{2}-\d{2}(?:-[1-9]\d*(?:-supplement)?)?\.json$/.test(name);
export function reviewAgenda(queue,reviews,date){
 const batches=new Map();
 for(const r of reviews){const key=String(r.source_run_id);batches.set(key,[...(batches.get(key)||[]),r]);}
 const rows=queue.map(row=>{
  let action='refresh_evidence',reason='等待既有 Collector 重新取得正文與當日證據。';
  const submitted=batches.get(String(row.source_run_id))||[];
  if(row.held){action='held';reason='站主暫緩，保留但不收錄。';}
  else if(['editorial_excluded','index_only','rejected','retry_later'].includes(row.state)){action=row.state;reason=({editorial_excluded:'此版本已排除，保留理由；正文有變更時才重新審稿。',index_only:'來源分類索引，僅供發現文章，不送審稿。',rejected:'品質或相關性未通過，保留原因供查詢。',retry_later:'連續無法讀取，移出活躍佇列，七日後重新檢查。'})[row.state];}
  else if(row.state==='date_ineligible'){action='date_ineligible';reason='超過收錄期限，不能以重新發現日期取代來源日期。';}
  else if(row.state==='awaiting_review'&&row.evidence_date===date&&row.source_run_id){
   if(!submitted.length){action='review_original';reason='先查原始 artifact 有效期與本機 checkpoint，再接續兩輪來源核對。';}
   else if(submitted.length===1&&submitted[0].purpose==='reserve'&&!submitted[0].supplements){action='review_supplement';reason='可接續同 run 唯一一次備稿補交；先查既有 PR，只含未提交文章。';}
   else {action='submission_limit';reason='此 run 已達交接限制；保留佇列，交給後續正常 Collector 更新證據，不重複提交。';}
  }
  return {...row,review_action:action,next_step:reason};
 });
 const order={review_original:0,review_supplement:0,refresh_evidence:1,submission_limit:2,date_ineligible:3,held:4,editorial_excluded:4,index_only:4,rejected:4,retry_later:3};
 rows.sort((a,b)=>order[a.review_action]-order[b.review_action]||(a.first_seen||'').localeCompare(b.first_seen||'')||a.source_url.localeCompare(b.source_url));
 const ready=rows.filter(x=>['review_original','review_supplement'].includes(x.review_action));
 return {rows,ready:ready.length,refresh:rows.filter(x=>x.review_action==='refresh_evidence').length,
  first_blocker:ready.length?null:rows.find(x=>!x.held)?.next_step||null,
  next_step:ready.length?'接續原始證據審稿；已有核准未提交稿時先完成同一 PR 交接。':'目前沒有可直接接續的當日審稿；依各稿原因處理，不重開已完成日報。'};
}
export function reservePlan(rows,{complete,date,dailyMinimum=20}){
 const eligible=complete?rows.filter(x=>x.state==='recheck_required'):null;
 const practical=eligible?.filter(x=>['practice','historical'].includes(x.content_kind))||[];
 const news=eligible?.filter(x=>x.content_kind==='news')||[];
 const aging=eligible?.filter(x=>x.content_kind==='news'&&days(date,x.source_date)>7)||[];
 const target=dailyMinimum*2;
 return {target,base_daily:dailyMinimum,approved_unpublished:complete?rows.filter(x=>x.approved).length:null,
  pending_recheck:eligible?.length??null,practical:complete?practical.length:null,news:complete?news.length:null,
  aging_news:complete?aging.length:null,gap:complete?Math.max(0,target-eligible.length):null,
  verified_for_next_release:null,note:'兩天備稿以 20 篇／天規劃，優先累積工具／教學；新聞另列並優先檢查時效。重新核對通過前，不算下一次可發布篇數。'};
}
export function sourcePerformance(settings,monitor,reviews,reserve,queue,published,date,complete){
 // Resolve each URL against the source list once per request, never once per node.
 const ids=new Map();
 function sourceId(url){
  if(!ids.has(url))ids.set(url,sourceMatch(url,settings.sources)?.id);
  return ids.get(url);
 }
 return settings.sources.map(source=>{
  const observations=new Map();
  for(const h of [...(monitor?.yield_history||[]),...(monitor?[monitor]:[])]){
   const s=h.sources?.[source.id];if(!s||s.status==='not-scheduled'||!Number.isFinite(days(date,h.date))||days(date,h.date)>29||days(date,h.date)<0)continue;
   observations.set(h.source_run_id||h.date,{...s,date:h.date,at:h.observed_at||h.date});
  }
  const rows=[...observations.values()].sort((a,b)=>a.at.localeCompare(b.at)),last=rows.at(-1);
  let failures=0;for(const r of [...rows].reverse()){if(['blocked','unavailable'].includes(r.status))failures++;else break;}
  const belongs=x=>sourceId(x.source_url)===source.id;
  const approvals=new Set(reviews.filter(r=>days(date,r.date)>=0&&days(date,r.date)<=29).flatMap(r=>Object.values(r.items||{}).filter(x=>x.review?.approved&&belongs(x)).map(x=>urlKey(x.source_url))));
  let advice='尚無足夠觀測，保留未知。',status='unknown';
  if(rows.length){status='observed';advice='持續觀察核准產量；各次候選可能重複，不相加。';}
  if(failures>=3){status='repair_source';advice='連續至少三次無法讀取，優先修復入口或評估替代來源；不自動停用。';}
  else if(rows.length>=3&&rows.slice(-3).every(r=>r.evidence_extracted===0)){status='repair_extraction';advice='最近三次沒有可讀正文，先檢查正文擷取與入口。';}
  else if(complete&&rows.length>=3&&!approvals.size){status='review_yield';advice='已有觀測但近 30 日沒有核准稿；先檢查待審與相關性，不等同來源無效。';}
  return {source_id:source.id,name:source.name,observations:rows.length,last_checked:last?.at||null,failures:rows.length?failures:null,
   http_status:last?.status??'unknown',discovered:last?.discovered_links??null,candidates:last?.candidates_found??null,body_readable:last?.body_readable_before_topic??last?.evidence_extracted??null,duplicates:last?.published_links_skipped??null,
   awaiting:complete?queue.filter(x=>belongs(x)&&x.state==='awaiting_review').length:null,approved_30d:complete?approvals.size:null,
   published_today:published===null?null:published.filter(belongs).length,reserve:complete?reserve.filter(x=>belongs(x)&&x.state==='recheck_required').length:null,status,advice};
 });
}
