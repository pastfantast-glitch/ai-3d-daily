// Same data contract as scripts/tracking_rules.py; no executable graph nodes.
export function validateTracking(r){
 const need=(ok,message)=>{if(!ok)throw Error(message);};
 need(r&&Object.keys(r).sort().join()==='events,lookback_days,mode,subjects','追蹤規則欄位不正確');
 need(['news','tool'].includes(r.mode),'請選每日新聞或工具追蹤');
 for(const key of ['subjects','events'])need(Array.isArray(r[key])&&r[key].length<=30&&r[key].every(v=>typeof v==='string'&&v.trim()&&v.length<=80&&!/[\x00-\x1f]/.test(v)),'追蹤關鍵字最多 30 組');
 need(r.events.length>0&&(r.mode!=='tool'||r.subjects.length>0),'請填事件關鍵字；工具追蹤也需要工具名稱');
 need(Number.isInteger(r.lookback_days)&&r.lookback_days>=0&&r.lookback_days<=(r.mode==='news'?1:366),'新聞限當日或昨日至今；工具最多 366 日並受 12 個月上限限制');
 return r;
}
export function trackingLabel(c){const r=c.tracking;return !r?'一般分類':r.mode==='news'?'每日新聞 · '+(r.lookback_days?'昨日至今':'當日'):'工具追蹤 · '+r.subjects.join('／');}
export function trackingFields(rule){
 const box=document.createElement('fieldset'),legend=document.createElement('legend');legend.textContent='追蹤規則';box.append(legend);
 const mode=document.createElement('select');mode.name='tracking_mode';mode.setAttribute('aria-label','追蹤模式');
 for(const [value,label]of [['','一般分類'],['news','每日新聞'],['tool','指定工具']]){const o=document.createElement('option');o.value=value;o.textContent=label;mode.append(o);}mode.value=rule?.mode||'';box.append(mode);
 const controls=[];
 for(const [key,label,value]of [['subjects','工具名稱／別名（符合任一名稱）',rule?.subjects?.join('\n')||''],['events','事件／教學關鍵字（還須符合任一事件）',rule?.events?.join('\n')||''],['lookback_days','來源日期回溯天數',rule?.lookback_days??1]]){
  const l=document.createElement('label'),i=document.createElement(key==='lookback_days'?'input':'textarea');l.textContent=label;i.name='tracking_'+key;i.value=value;if(key==='lookback_days'){i.type='number';i.min='0';}l.append(i);box.append(l);controls.push(i);
 }
 const help=document.createElement('p');help.className='help';help.textContent='新聞預設昨日至今（台北收集日期），只收已審核的新消息。工具名稱與事件須同時符合；每行一個詞。工具仍受過去 12 個月限制。合格 1 篇即可發布，零篇不建立空日報；上限 30 篇，不補舊新聞湊數。';box.append(help);
 const update=()=>{for(const i of controls)i.disabled=!mode.value;controls[2].max=mode.value==='news'?'1':'366';};mode.onchange=update;update();return box;
}
export function readTracking(form){const mode=String(form.get('tracking_mode')||'');if(!mode)return undefined;const terms=k=>String(form.get('tracking_'+k)||'').split(/\r?\n/).map(v=>v.trim()).filter(Boolean);return validateTracking({mode,subjects:terms('subjects'),events:terms('events'),lookback_days:Number(form.get('tracking_lookback_days'))});}
