// Present reviewed content without inventing compatibility or changing published copy.
export const contentLabels={news:'業界新聞',practice:'工具／教學與製作案例',historical:'歷史參考',reference:'其他參考',unknown:'日期待核對'};
export function contentPurpose(item,editionDate){
 const source=item.source_published_at||'',time=Date.parse(source+'T00:00:00Z');
 const valid=/^\d{4}-\d{2}-\d{2}$/.test(source)&&Number.isFinite(time)&&new Date(time).toISOString().slice(0,10)===source;
 const age=valid?(Date.parse(editionDate+'T00:00:00Z')-time)/86400000:NaN;
 const kind=!Number.isFinite(age)||age<0?'unknown':age>180||item.content_kind==='historical'?'historical':
  ['news','practice'].includes(item.content_kind)?item.content_kind:'reference';
 const text=[item.title,item.summary,...(item.full_analysis||[]).map(b=>b.text)].join(' ');
 const tools=['Blender','Unreal Engine','Houdini','Maya','Cinema 4D','Substance','Unity','ZBrush','RizomUV','V-Ray','OctaneRender'].filter(tool=>new RegExp('\\b'+tool.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'\\b','i').test(text));
 return {kind,source,age,label:contentLabels[kind],tools,timing:kind==='news'?(age<=7?'近七日來源報導':'較早新聞，請留意來源日期與版本'):kind==='historical'?`${source.slice(0,4)} 年歷史參考`:null};
}
export function annotatePurpose(card,item,editionDate){
 const p=contentPurpose(item,editionDate);let box=card.querySelector('.reader-purpose');
 if(!box){box=document.createElement('div');box.className='reader-purpose';const title=card.querySelector('h2,h3,h4');if(title)title.after(box);else card.prepend(box);}
 box.replaceChildren();const badge=document.createElement('span');badge.className='pill';badge.textContent=p.label;box.append(badge);
 for(const text of [p.timing,p.tools.length?'文中提及：'+p.tools.join('、'):null].filter(Boolean)){const small=document.createElement('small');small.textContent=text;box.append(small);}
 return p;
}

// Only combine matching dated release headlines from distinct publishers.
export function releaseEvent(item,kind){
  if(kind!=='news'||!item.source_published_at)return null;
  const title=(item.title||'').trim();
  const match=title.match(/^(unreal engine|ue|blender|godot|unity|houdini|maya|substance 3d painter)\s*(\d+\.\d+(?:\.\d+)?)(?![\d.a-z])/i);
  if(!match||/alpha|beta|preview|dev\s*\d|\brc\d*\b|測試|預覽|教學|實作|案例|指南|候選/i.test(title))return null;
  let host;
  try{host=new URL(item.source_url).hostname.replace(/^www\./,'');}catch{return null;}
  if(!host)return null;
  const product=match[1].toLowerCase();
  return {key:[product==='ue'?'unreal engine':product,match[2],item.source_published_at].join('|'),host};
}
