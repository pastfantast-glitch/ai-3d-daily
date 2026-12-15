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
  return {week,month,tier,advice,last:dates.find(d=>days.get(d)),approved};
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
