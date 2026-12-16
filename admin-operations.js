import {heldSelection} from './admin-studio-model.mjs';
import {mountIntake} from './admin-intake.js?v=20261127-intake1';
const $=s=>document.querySelector(s),el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
const states={AWAITING_REVIEW:'等待當日審稿（09:00 備援發布）',DONE:'今日已發布',UNKNOWN:'狀態未知',INVALID_RECEIPT:'發布證據不完整',NOT_STARTED:'今日尚未開始',COLLECTING:'收集中',PUBLISHING:'發布中',HANDOFF_FAILED:'交接失敗',PUBLISH_FAILED:'發布失敗',COLLECTOR_FAILED:'收集未完成',AWAITING_HANDOFF:'等待交接',NOT_PUBLISHED:'尚未確認發布'};
const rowStates={editorial_excluded:'已審排除',index_only:'分類索引（非文章）',retry_later:'延後重查',held:'已暫緩',awaiting_review:'待審稿',recommended:'已推薦，等待收集',discovered:'待擷取正文',rejected:'待修正',recheck_required:'等待再次核對',date_ineligible:'日期不符',source_unavailable:'來源暫時無法讀取',source_disabled:'來源或主題未啟用'};
function link(label,url){const a=el('a',label);try{const u=new URL(url);if(u.protocol!=='https:')return el('span',label);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';}catch{return el('span',label);}return a;}
import {keyWarning,reviewStatus,showReviews,supplyNotice} from './admin-graph-health.mjs?v=20261216-supply3';
export function mountOperations(api,notify,onUpdate=()=>{},onArticle=()=>{}){
 const chosen={queue:new Set(),reserve:new Set()};
 let data=null,busy=false,limit={queue:10,reserve:10};
 function showNotice(){
   const banner=$('#supply-alert');
   if(!banner)return;
   const a=data&&supplyNotice(data);
   banner.hidden=!a?.urgent;
   banner.textContent=a?.urgent?[a.message,a.band==='危險'?'備稿僅剩 '+data.reserve_count+' 篇待複核。'+a.policy:''].filter(Boolean).join(' '):'';
   const wait=$('#review-wait');
   if(wait)wait.textContent=a?.message||'';
 }
 setInterval(()=>{if(!document.hidden&&!$('#workspace').hidden)showNotice();},60000);
 function renderList(kind){const box=$('#'+kind+'-list');box.replaceChildren();if(!data){box.append(el('p','尚未取得資料。'));return;}
  const q=$('#'+kind+'-search').value.toLowerCase(),filter=$('#'+kind+'-filter').value;
  const rows=data[kind].filter(x=>(filter==='all'||(filter==='active'&&['awaiting_review','discovered','source_unavailable','recommended'].includes(x.state))||x.state===filter)&&[x.title,x.source_url,...(x.errors||[])].join(' ').toLowerCase().includes(q));
  let batch=$('#'+kind+'-batch');if(!batch){batch=el('div',undefined,'studio-batch');batch.id=kind+'-batch';box.before(batch);}batch.replaceChildren(el('span',`已選 ${chosen[kind].size} 篇`));
  for(const [label,fn]of [['選取篩選結果',()=>{rows.forEach(r=>chosen[kind].add(r.source_url));renderList(kind);}],['清除選取',()=>{chosen[kind].clear();renderList(kind);}],['批次暫緩',()=>holdMany(kind,true)],['批次恢復收錄',()=>holdMany(kind,false)]]){const b=el('button',label);b.disabled=busy||!data.controls_sha;b.onclick=fn;batch.append(b);}
  if(!rows.length)box.append(el('div',q||filter!=='all'?'沒有符合條件的稿件。':kind==='queue'?'目前紀錄中沒有待處理稿件。':'目前沒有已入庫備稿；完成原始證據審稿並合併備稿 PR 後會更新，使用前仍須 Collector 複核。','empty-state'));
  for(const row of rows.slice(0,limit[kind])){const card=el('article',undefined,'editorial-card'),body=el('div');body.append(el('span',rowStates[row.state]||row.state,'pill'),el('h3',row.title||row.id),el('p','來源日期：'+(row.source_date||'未確認'),'muted'),link('查看來源 ↗',row.source_url));if(row.next_step)body.append(el('p',row.next_step,'review-next-step'));if(row.content_kind)body.append(el('p',({news:'新聞：使用前優先確認時效',practice:'工具／教學備稿',historical:'歷史參考備稿（保留來源年份）',unknown:'內容用途待確認'})[row.content_kind]||row.content_kind,'muted'));if(row.first_seen)body.append(el('p',`首次發現 ${row.first_seen} · 最近處理 ${row.last_attempt_on||'尚未擷取'}`,'muted'));if(row.source_run_id)body.append(link('來源證據執行紀錄',`https://github.com/pastfantast-glitch/ai-3d-daily/actions/runs/${row.source_run_id}`));if(row.errors?.length){const details=el('details'),summary=el('summary',row.state==='awaiting_review'?'查看待審原因':'查看處理原因');details.append(summary,el('p',row.errors.join(' · ')));body.append(details);}
   const check=el('input');check.type='checkbox';check.setAttribute('aria-label','選取稿件 '+(row.title||row.id));check.checked=chosen[kind].has(row.source_url);check.onchange=()=>{check.checked?chosen[kind].add(row.source_url):chosen[kind].delete(row.source_url);renderList(kind);};const select=el('label','選取');select.prepend(check);const detail=el('button','查看文章與證據');detail.onclick=()=>onArticle(row);body.append(detail);card.append(select);
   const action=el('button',row.held?'恢復收錄':'暫緩收錄');action.disabled=busy||!data.controls_sha;action.onclick=async()=>{if(busy)return;busy=true;renderLists();try{const held=new Set(data.controls.held_urls);row.held?held.delete(row.source_url):held.add(row.source_url);await api('selection',{sha:data.controls_sha,controls:{schema_version:1,held_urls:[...held].sort()}});notify(row.held?'已恢復；下一次收集仍須重新驗證。':'已暫緩；稿件保留，下一次收集將略過。');await refresh();}catch(e){notify(e.message,true);}finally{busy=false;renderLists();}};card.append(body,action);box.append(card);}
  $('#'+kind+'-more').hidden=rows.length<=limit[kind];
 }
 async function holdMany(kind,held){if(busy||!data?.controls_sha||!chosen[kind].size)return;busy=true;renderLists();try{const controls=heldSelection(data.controls,data[kind],[...chosen[kind]],held);await api('selection',{sha:data.controls_sha,controls});chosen[kind].clear();await refresh();notify(held?'已批次暫緩；稿件保留。':'已恢復收錄；使用前仍須通過審稿與來源核對。');}catch(e){notify(e.message,true);}finally{busy=false;renderLists();}}
 function renderLists(){renderList('queue');renderList('reserve');}
 function render(){const status=$('#operations-status');status.replaceChildren(el('span',data.date+' · 台北時間','eyebrow'),el('h2',states[data.state]||data.state),el('p','最新已發布：'+(data.latest_date||'尚未確認')));if(data.daily_url)status.append(link('開啟本期日報 ↗',data.daily_url));for(const issue of data.issues)status.append(el('p',issue,'error'));status.append(el('small','查核時間：'+new Date(data.checked_at).toLocaleString('zh-TW',{timeZone:'Asia/Taipei'})));
  const notice=supplyNotice(data);
  const wait=el('p',notice.message);wait.id='review-wait';status.append(wait);
  const warning=keyWarning(data.credential_expires_on);
  if(warning)status.append(el('p',warning,'error'));
  const grid=$('#supply-metrics');grid.replaceChildren();for(const [label,key] of [['正文可讀','body_readable'],['記錄核准','review_approved'],['品質與去重通過','quality_pass_unpublished'],['實際發布','published']]){const c=el('div',undefined,'panel');c.append(el('span',label),el('strong',data.counts?.[key]??'—'));grid.append(c);}const r=el('div',undefined,'panel');r.append(el('span','備稿待複核 · '+notice.band),el('strong',data.reserve_count??'—'),el('small',data.focused_tracking?'依合格內容發布，不設定每日篇數目標；備稿使用前須重新核對追蹤範圍與來源。':`約 ${data.reserve_days??'—'} 天（以 ${data.reserve_plan?.base_daily||20} 篇／天規劃；目標 ${data.reserve_target||40} 篇，非發布承諾）`));grid.append(r);
  if(data.reserve_plan){const p=data.reserve_plan;const c=el('div',undefined,'panel');c.append(el('span','距備稿目標'),el('strong',p.gap??'—'),el('small',`工具／教學／歷史 ${p.practical??'—'} · 新聞 ${p.news??'—'} · 來源超過七日的新聞 ${p.aging_news??'—'}`));grid.append(c);}
  r.append(el('small',notice.policy));
  const detail=$('#operations-detail');detail.replaceChildren(el('h3','流程紀錄'),el('p','未取得的數量顯示「—」。備稿估算不代表已完成當日來源核對。','muted'));
  const reviews=el('section');
  detail.append(reviews);
  showReviews(reviews,data.reviewStatus);
  if(data.publication_snapshot){detail.append(el('h4','發布當時的統計快照'),el('p',`${data.publication_snapshot.date||'尚無當日發布'} · 當時備稿 ${data.publication_snapshot.counts?.approved_reserve??'—'} 篇；目前待複核 ${data.reserve_count??'—'} 篇，查核時間 ${new Date(data.checked_at).toLocaleString('zh-TW',{timeZone:'Asia/Taipei'})}。`,'muted'));}if(data.reserve_plan)detail.append(el('p',data.reserve_plan.note,'muted'));if(data.review_progress?.next_step)detail.append(el('h4','待審接續'),el('p',`可接續核對 ${data.review_progress.ready_to_resume??'—'} 篇 · 需更新證據 ${data.review_progress.requires_refresh??'—'} 篇`),el('p',data.review_progress.next_step),el('p',`最近收集紀錄：${data.review_progress.last_collector_at||'未知'}；未讀取本機進度，不能宣稱排程正在審稿。`,'muted'));if(data.review_progress?.first_blocker)detail.append(el('p',data.review_progress.first_blocker,'error'));if(data.recovery)detail.append(el('h4','下一步'),el('p',data.state==='HANDOFF_FAILED'?notice.message:data.recovery.next_step));if(data.review_progress)detail.append(el('h4','審稿交接'),el('p',`已合併核准 ${data.review_progress.merged_approved} 篇 · 待審 ${data.review_progress.awaiting} 篇`),el('p',data.review_progress.note,'muted'));if(data.source_run_url)detail.append(link('查看來源 Collector ↗',data.source_run_url));for(const run of data.runs){const p=el('p');p.append(link(`${run.name} · ${run.conclusion||run.status} ↗`,run.url));detail.append(p);}detail.append(link('開啟 GitHub Actions ↗','https://github.com/pastfantast-glitch/ai-3d-daily/actions'));
  if(data.source_performance?.length){detail.append(el('h3','來源產量與改善建議'));for(const row of data.source_performance){const c=el('article',undefined,'editorial-card');c.append(el('h4',row.name),el('p',`最近觀測：${row.last_checked||'未知'} · 發現 ${row.discovered??'—'} · 可讀 ${row.body_readable??'—'} · 已發布重複 ${row.duplicates??'—'}`),el('p',`目前待審 ${row.awaiting??'—'} · 30 日唯一核准 ${row.approved_30d??'—'} · 今日發布 ${row.published_today??'—'} · 目前備稿 ${row.reserve??'—'}`),el('p',row.advice));detail.append(c);}}
  if(data.source_supply?.length){detail.append(el('h3','來源供稿成效 · '+data.date));for(const row of data.source_supply)detail.append(el('p',`${row.name}：正文 ${row.evidence_extracted??'—'} → 核准 ${row.review_approved??'—'} → 去重品質 ${row.quality_pass_unpublished??'—'} → 發布 ${row.published??'—'} · 備稿 ${row.reserve??'—'}`));}if(data.monitor_date){detail.append(el('h3','來源連通性 · '+data.monitor_date));for(const [name,row]of Object.entries(data.sources)){detail.append(el('p',`${name}：${row.status||'未知'} · 找到 ${row.candidates_found??'—'} 篇${row.reason?' · '+row.reason:''}`));}}
  detail.append(el('p',`後臺寫入金鑰到期日：${data.credential_expires_on||'未確認'}。${data.credential_status_note||'到期前需更新伺服器設定；未設定期限不能視為永不到期。'}`,'muted'));
  if(data.coverage?.length){detail.append(el('h3','資訊池收集覆蓋'));detail.append(el('p','這是設定入口與抓取預算內的觀測，不代表已遍歷全站。缺少紀錄顯示未知；延後網址保留供後續處理。'));for(const s of data.coverage){const box=el('details'),summary=el('summary',`${s.name} · ${s.enabled?'啟用':'停用'} · ${s.status||'未知'} · ${s.checked_on||'尚未檢查'}`);box.append(summary,el('p',`設定入口 ${s.endpoints.length} · 發現連結 ${s.discovered_links??'—'} · 正文擷取 ${s.article_pages_checked??'—'} · 預算延後 ${s.deferred_links??'—'} · 待翻頁 ${s.pagination_remaining??'—'}`));for(const e of s.endpoint_results||[])box.append(el('p',`${e.url}：${e.status||'未知'} ${e.error||''}`));if(s.reason)box.append(el('p',s.reason));detail.append(box);}}if(data.archive_overflow)detail.append(el('p',`歸檔另有 ${data.archive_overflow} 筆超出保留上限。`,'error'));if(data.queue_overflow)detail.append(el('p',`佇列容量不足，另有 ${data.queue_overflow} 筆未保留；覆蓋不完整。`,'error'));$('#queue-note').textContent=`紀錄日期：${data.queue_date||'尚未取得'} · ${data.queue.length} 筆（含歸檔）；已審排除 ${data.review_progress?.excluded??'—'} 篇。`+(data.queue_complete?'':'目前使用決策紀錄，可能沒有完整標題或正文退件細節；下次 Collector 完成後更新。');$('#reserve-note').textContent=`已入庫 ${data.reserve.length} 篇；其中 ${data.reserve_count??'未知'} 篇符合日期及啟用設定，使用前須重新核對。`;renderLists();
 }
 async function refresh(){const b=$('#refresh-operations');b.disabled=true;try{data=await api('operations');
    const current=data;
    reviewStatus().catch(e=>({error:'審稿狀態未知 · '+e.message})).then(result=>{
      if(data!==current)return;
      current.reviewStatus=result;
      const panel=$('#operations-detail section');
      if(panel){panel.replaceChildren();showReviews(panel,result);}
      onUpdate(current);
    });
    for(const kind of ['queue','reserve'])for(const url of chosen[kind])if(!data[kind].some(r=>r.source_url===url))chosen[kind].delete(url);render();}catch(e){data=null;$('#operations-status').replaceChildren(el('h2','狀態未知'),el('p',e.message));$('#supply-metrics').replaceChildren();$('#operations-detail').replaceChildren();for(const k of ['queue','reserve']){$('#'+k+'-note').textContent='資料取得失敗，無法確認庫存。';$('#'+k+'-more').hidden=true;}renderLists();notify(e.message,true);}finally{b.disabled=false;onUpdate(data);showNotice();}}
 $('#refresh-operations').onclick=refresh;
 mountIntake(api,notify,refresh);
 for(const k of ['queue','reserve']){for(const suffix of ['search','filter'])$('#'+k+'-'+suffix).addEventListener(suffix==='search'?'input':'change',()=>{limit[k]=10;renderList(k);});$('#'+k+'-more').onclick=()=>{limit[k]+=10;renderList(k);};}return{refresh};
}
