// Daily success counts days with evidence, once per source and Taipei date.
const dayMs=86400000;
const dateMs=date=>Date.parse(date+'T00:00:00Z');
export function taipeiDate(now=new Date()){
  return new Date(+now+8*3600000).toISOString().slice(0,10);
}
export function sourceHealth(monitor,id,today=taipeiDate()){
  const days=new Map();
  for(const sample of monitor?.yield_history||[]){
    const row=sample.sources?.[id],age=(dateMs(today)-dateMs(sample.date))/dayMs;
    if(!(age>=0&&age<30)||!['checked','blocked','unavailable'].includes(row?.status))continue;
    days.set(sample.date,days.get(sample.date)||row.evidence_extracted>0);
  }
  const dates=[...days.keys()].sort().reverse();
  function rate(window){
    const observed=dates.filter(day=>dateMs(today)-dateMs(day)<window*dayMs);
    const hits=observed.filter(day=>days.get(day)).length,total=observed.length;
    return {hits,total,label:total?Math.round(100*hits/total)+'%':'—'};
  }
  const week=rate(7),month=rate(30);
  const approved=monitor?.yield_inventory?.[id]?.approved_30d;
  const tier=!monitor?.yield_history?'未知':month.total<3?'試收':!dates.slice(0,3).some(d=>days.get(d))?'異常':
    approved>0&&month.hits*2>=month.total?'穩定':'低產';
  const advice={
    '未知':'尚無供稿觀測資料。',
    '試收':'觀測未滿三天，保留原抓取額度。',
    '異常':'最近三次觀測日均未取得正文。檢查入口、拒絕存取紀錄與正文擷取結果。',
    '低產':'檢查主題符合度與待審原因，保留基本抓取額度。',
    '穩定':'優先分配剩餘額度，檢查預算延後的網址。'
  }[tier];
  const group=tier==='穩定'?'核心':tier==='異常'?'觀察':tier==='未知'?'未知':'一般';
  const lastRow=monitor?.source_coverage?.[id]||monitor?.sources?.[id];
  const reasons={'source-challenge-required':'需要網站驗證','no-readable-article-body':'沒有可讀正文',
    'no-article-links-in-readable-index':'入口未找到文章','http-403':'網站拒絕存取','timeout':'來源逾時',
    'RequestException':'網路請求失敗','deterministic-rolling-probe-not-selected':'本批輪替未排入'};
  const reason=!lastRow?'尚無觀測':lastRow.evidence_extracted>0?'已取得正文':
    reasons[lastRow.reason]||(lastRow.reason==='article-evidence-observed'?'已掃描但沒有可讀正文':lastRow.reason||'尚無正文');
  return {week,month,tier,group,reason,advice,last:dates.find(d=>days.get(d)),approved,
    published:monitor?.yield_inventory?.[id]?.published_7d??'—',light:lastRow?.probe_depth==='light'};
}

export function supplyNotice(data,now=Date.now()){
  const count=data?.reserve_count;
  const band=!Number.isInteger(count)||data.focused_tracking?'未評估':
    count<12?'危險':count<20?'不足':count<40?'偏低':'充足';
  const policy={'未評估':'本批沒有完整庫存數據或使用追蹤模式。','危險':'優先處理待審稿，逐篇核對證據。','不足':'先補實作稿，避免用盡備稿。','偏低':'優先累積工具與製作案例。','充足':'照常收錄並持續補稿。'};
  const result={band,policy:policy[band],urgent:band==='危險',message:'',minutes:null};
  if(!data||data.state==='DONE')return result;
  if(data.state==='HANDOFF_FAILED'&&data.issues?.includes('github-api-rate-limit')&&data.recovery?.action!=='limit_reached'){
    result.urgent=true;
    result.message='GitHub API 已限流。保留本批稿件，額度恢復後由原交接流程重新驗證 CI。';
    return result;
  }
  if(['HANDOFF_FAILED','PUBLISH_FAILED','INVALID_RECEIPT'].includes(data.state)){
    result.urgent=true;
    result.message=data.recovery?.next_step||data.issues?.[0]||'請檢查流程紀錄，保留現有批次。';
    return result;
  }
  const shot=data.collector_snapshot;
  const start=Date.parse(data.reviewStartedAt||shot?.observed_at);
  if(!['AWAITING_REVIEW','CANDIDATES_INSUFFICIENT','COLLECTOR_FAILED'].includes(data.state)
    ||shot?.date!==data.date||!Number.isFinite(start)||start>now||
    !(data.state==='AWAITING_REVIEW'||data.review_progress?.ready_to_resume>0))return result;
  result.minutes=Math.floor((now-start)/60000);
  const late=result.minutes>=60||now>=Date.parse(data.date+'T09:00:00+08:00');
  result.urgent ||= late;
  const n=data.review_progress?.ready_to_resume;
  result.message=(late?'審稿逾時':'等待審稿')+' · 已等 '+result.minutes+' 分鐘'+
    (Number.isInteger(n)?' · 可接續 '+n+' 篇':'')+'。'+
    (data.review_progress?.next_step||'查看已核准稿件與現有 PR，先交接合格子集。');
  return result;
}

export function keyWarning(expiry,today=taipeiDate()){
  const left=(dateMs(expiry)-dateMs(today))/dayMs;
  if(!Number.isFinite(left))return '尚未確認後臺寫入金鑰期限';
  if(left>14)return '';
  const level=left<=3?'緊急':left<=7?'本週':'提醒';
  const time=left<0?'已過期':left===0?'今天到期':'剩 '+left+' 天';
  return level+' · 後臺寫入金鑰'+time+'，請檢查並更新（'+expiry+'）';
}

const repo='pastfantast-glitch/ai-3d-daily';
async function read(path){
  const res=await fetch('https://api.github.com/repos/'+repo+path,{
    credentials:'omit',signal:AbortSignal.timeout(9000),cache:'no-store'
  });
  if(!res.ok)throw Error('GitHub HTTP '+res.status);
  return res.json();
}
export async function reviewStatus(get=read,now=Date.now()){
  const pulls=await get('/pulls?state=open&base=main&per_page=100');
  const pending=pulls.filter(p=>/^(?:(?:codex|review)\/)?editorial-/i.test(p.head.ref)||/\[editorial-(review|reserve)\]|editorial exclusion/i.test(p.title));
  const items=await Promise.all(pending.slice(0,5).map(async p=>{
    const item={number:p.number,title:p.title,url:'https://github.com/'+repo+'/pull/'+p.number,
      draft:p.draft,check:'檢查狀態未知',evidence:'證據期限未知',age:Math.floor((now-Date.parse(p.created_at))/dayMs)};
    if(p.head.repo?.full_name!==repo||!/^[0-9a-f]{40}$/.test(p.head.sha))return item;
    const match=p.head.ref.match(/(20\d\d)-?(\d\d)-?(\d\d)-(\d{8,})\b/);
    const [checks,artifacts]=await Promise.allSettled([
      get('/commits/'+p.head.sha+'/check-runs?per_page=100'),
      match?get('/actions/runs/'+match[4]+'/artifacts?per_page=100'):null
    ]);
    const runs=checks.value?.check_runs;
    if(Array.isArray(runs)){
      const bad=runs.find(r=>['failure','timed_out','cancelled','action_required'].includes(r.conclusion));
      const green=['candidate','contract','regression'].every(name=>runs.some(r=>r.name===name&&r.conclusion==='success'));
      item.check=bad?'阻塞 · '+bad.name:green?(p.draft?'檢查通過':'檢查通過 · 待合併'):'檢查未齊';
    }
    const art=artifacts.value?.artifacts?.find(a=>a.name==='collector-review-'+match.slice(1).join('-'));
    if(match&&!art&&Array.isArray(artifacts.value?.artifacts)&&artifacts.value.artifacts.length<100){
      item.evidence='原始證據檔已無法取得';
      item.urgent=true;
    }
    if(art&&Number.isFinite(Date.parse(art.expires_at))){
      const hours=Math.ceil((Date.parse(art.expires_at)-now)/3600000);
      item.evidence=art.expired||hours<=0?'證據已過期':'證據剩 '+hours+' 小時 · '+new Date(art.expires_at).toLocaleString('zh-TW',{timeZone:'Asia/Taipei'})+' 到期';
      item.urgent=art.expired||hours<=48;
    }
    return item;
  }));
  return {items,partial:pulls.length===100||pending.length>items.length};
}

export function showReviews(parent,status){
  const add=(tag,text)=>{const node=document.createElement(tag);node.textContent=text;parent.append(node);return node;};
  add('h4','未合併審稿與證據期限');
  if(!status?.items){add('p',status?.error||'正在查詢 GitHub…');return;}
  if(status.partial)add('p','只列出部分審稿，請到 GitHub 查看完整清單。');
  else if(!status.items.length)add('p','目前沒有待合併的審稿 PR。');
  for(const row of status.items){
    const a=add('a',(row.draft?'草稿 · ':'')+'#'+row.number+' '+row.title);a.href=row.url;a.target='_blank';a.rel='noopener noreferrer';
    const line=add('p',row.check+' · 已開啟 '+row.age+' 天 · '+row.evidence);
    if(row.urgent||row.check.startsWith('阻塞')||row.age>=1)line.className='error';
  }
}
