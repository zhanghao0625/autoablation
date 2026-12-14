'use strict';
const $ = q => document.querySelector(q), $$ = q => [...document.querySelectorAll(q)];
const {plan:p,state:s,summary:stats,journal,report,tree,experimentTypes}=JSON.parse($('#data').textContent);
const jobs=s.jobs, n=jobs.length, allArms=Object.keys(p.variants);
const byArm=new Map();
for(const job of jobs){
 if(!byArm.has(job.variant))byArm.set(job.variant,[]);
 byArm.get(job.variant).push(job);
}
const names=[...byArm.keys()], forArm=v=>byArm.get(v)||[];
const esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const ic=name=>`<svg class="icon" aria-hidden="true"><use href="#i${name}"/></svg>`;
const colors=['#3559f3','#10a487','#f29337','#8e65dc','#d76495','#448fab'];
const color=v=>colors[names.indexOf(v)%colors.length]||'#728199';
const avg=a=>a.reduce((x,y)=>x+y,0)/a.length;
const short=x=>x>=1000?+(x/1000).toFixed(1)+'k':+x.toFixed(2);
const num=x=>Number.isFinite(x)?x.toLocaleString('en-US'):'—';
const fmt=v=>Number.isFinite(v)?String(+v.toPrecision(5)):'—';
const ev=p.evaluation;
const unit=(k,display=ev)=>Object.hasOwn(display.units||{},k)?display.units[k]:'';
const metricTitle=(k,delta=false,display=ev)=>{
 const name=Object.hasOwn(display.labels||{},k)?display.labels[k]:k;
 const suffix=unit(k,display);
 return suffix?`${name} (${delta&&suffix==='%'?'百分点':suffix})`:name;
};
const sum=(a,f)=>a.reduce((t,x)=>t+f(x),0);
const progress=a=>a.length?100*sum(a,j=>j.step)/sum(a,j=>j.total):0;
const bar=(pct,c)=>`<div class="rail"><b style="width:${Math.min(100,Math.max(0,pct))}%;background:${c}"></b></div>`;
function progressCell(rows,variant){
 const pct=progress(rows);
 return `<div class="cell">${bar(pct,color(variant))}<span class="num">${pct.toFixed(1)}%</span></div>`;
}
function stamp(d){
 const date=new Date(d);
 return d&&Number.isFinite(+date)?new Date(+date-date.getTimezoneOffset()*60000).toISOString().slice(0,19).replace('T',' '):'';
}
const hm=d=>stamp(d).slice(11,16);
const humanHost=h=>h==='localhost'?'本机':h||'—';
const active=j=>['training','initializing','validating'].includes(j.stage);
const issue=j=>['unknown','failed','blocked'].includes(j.stage);
const running=jobs.filter(active),hasIssues=jobs.some(issue);
const label={queued:'排队中',training:'训练中',validating:'短训中',initializing:'初始化',evaluating:'评测中',failed:'失败',completed:'已完成',unknown:'待核实',blocked:'已阻塞'};
const tag=(k,msg)=>`<span class="tag ${Object.hasOwn(label,k)?k:'unknown'}">${esc(msg||label[k]||k)}</span>`;
const jobTag=j=>tag(j.stage,j.waiting_for_resources?'等待资源':null);
const section=(title,extra='')=>`<div class="panelTitle"><h2>${title}</h2>${extra}</div>`;
const card=(title,icon,value,subtitle,c)=>`<article class="metric" style="--tint:${c}"><div class="metricLabel">${ic(icon)}${title}</div><div class="value">${value}</div><small>${subtitle}</small></article>`;
const table=(cols,body)=>`<div class="scroll"><table><thead><tr>${cols.map(k=>`<th>${k}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
const facts=items=>`<div class="facts">${items.map(([k,v])=>`<div><small>${esc(k)}</small><b>${esc(v)}</b></div>`).join('')}</div>`;
const noData=t=>`<div class="empty">${esc(t)}</div>`;
const tasklabel=(v,name)=>`<span class="tasklabel"><i class="dot" style="--c:${color(v)}"></i>${esc(name||v)}</span>`;
const waiting=s.waiting_for_resources;
const complete=s.complete&&stats.complete&&!s.validation_error&&!waiting;
const stage=waiting?'queued':s.validation_error||hasIssues||(s.evaluated===n&&!complete)?'unknown':
  complete?'completed':running.length?'training':jobs.some(j=>j.stage==='queued')?'queued':'evaluating';
const tabs=[['LayoutDashboard','实验总览',overview],['ListChecks','任务明细',tasks],['ChartNoAxesCombined','评测对比',results]];
const title=p.title||`${p.project} · ${p.round}`;
document.title=`${title} — AutoAblation`;
$('nav').innerHTML=tabs.map(([icon,text],i)=>`<button data-page="${i}">${ic(icon)}${text}</button>`).join('');
$('.download > summary').innerHTML=ic('Download')+'导出'+ic('ChevronDown');
const downloads=[
 ['Table2','任务进度 CSV','jobs.csv',jobsCsv],
 ['FileJson','实验快照 JSON','snapshot.json',()=>JSON.stringify(s,null,2)],
 ['FileText','分析报告 MD','report.md',()=>report]
];
$('.menu').innerHTML=downloads.map(([icon,text],idx)=>`<button data-save="${idx}">${ic(icon)}${text}</button>`).join('');
const round=p.round.match(/^round(\d+)$/i);
const currentDecision=complete?s.decision:null;
const currentBaseline=currentDecision?.after||p.baseline;
const baselinePos=armPosition(currentDecision?.origin_round||tree.rounds.at(-1).parent?.round||p.round,currentBaseline);
$('#heading').innerHTML=`<div><div class="headrow"><h1>${esc(title)}</h1>${tag(stage,waiting?'等待资源':stage==='training'?'运行中':null)}</div>
<div class="caption"><span class="kicker">${esc(round?'ROUND '+round[1]:p.round)}</span>${baselineCaption()}<i></i><span>${names.length} 组方案 × ${p.train_seeds.length} 个种子</span><i></i><span>${num(p.training.iterations)} 步</span></div></div>
<div class="stamp">数据快照 · 本地时间<strong>${stamp(s.generated_at)}</strong></div>`;
function metricsRow(){
 const pct=progress(jobs), gpu=new Set(running.flatMap(j=>j.gpus.map(g=>j.host+':'+g)));
 const eta=s.eta, hosts=[...new Set(running.map(j=>j.host))];
 const taskInfo=`<span>训练完成 ${s.trained}/${n}</span><span>评测齐全 ${s.evaluated}/${n}</span>`;
 return `<div class="metrics">
 ${card('总训练进度','CircleGauge',pct.toFixed(1)+'<span> %</span>',bar(pct,colors[0]),colors[0])}
 ${card('在训任务','Activity',running.length+` <span>/ ${n}</span>`,taskInfo,colors[1])}
 ${p.resources?.gpus_per_run?card('训练分配 GPU','Cpu',gpu.size+' <span>张</span>',hosts.map(h=>`<span>${esc(humanHost(h))} · ${[...gpu].filter(k=>k.startsWith(h+':')).length} 张</span>`).join('')||'无在训任务',colors[3]):card('实验方案','Layers',names.length+' <span>组</span>',`每组 ${p.train_seeds.length} 个训练种子`,colors[3])}
 ${card('下次唤醒','CalendarClock',complete?'已结束':hm(s.next_check)||'<span>未确认</span>',complete?'本轮评测已核验':s.next_check?'<span id="timer"></span>':eta?'建议 '+hm(eta.suggested_check)+' 复查':'未安排检查',colors[2])}
 </div>`;
}
function tick(){
 if(!$('#timer'))return;
 const seconds=Math.ceil((Date.parse(s.next_check)-Date.now())/1000);
 $('#timer').textContent=seconds>0?'剩余 '+[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(x=>String(x).padStart(2,'0')).join(':'):'已到计划时间，等待更新';
}
function jobTable(rows){
 if(!rows.length)return noData('未找到符合条件的任务');
 return table(['任务','状态','服务器','GPU','训练进度','训练步数','尝试','评测产物',''],rows.map(j=>`<tr class="open" tabindex="0" data-job="${esc(j.id)}">
 <td>${tasklabel(j.variant,j.id)}</td><td>${jobTag(j)}</td><td>${esc(humanHost(j.host))}</td><td>${esc(j.gpus.join(', ')||'—')}</td>
 <td>${progressCell([j],j.variant)}</td>
 <td>${num(j.step)} / ${num(j.total)}</td><td>${esc(j.attempt||'—')}</td><td>${j.outputs.length} / ${p.evaluation.required_outputs?.length||0}</td>
 <td>${ic('ChevronRight')}</td></tr>`).join(''));
}
const candidates=allArms.filter(v=>v!==p.baseline);
let chosen=candidates.includes(currentBaseline)?currentBaseline:candidates[0];
function goalCard(){
 const selector=candidates.length&&complete?`<select id="goalArm" aria-label="选择对比方案">${candidates.map(v=>`<option value="${esc(v)}" ${chosen===v?'selected':''}>对比 ${esc(v)}</option>`).join('')}</select>`:'';
 return `<section class="panel goals" aria-labelledby="goalTitle">
  <div class="goalHead"><h2 id="goalTitle">${ic('Target')}研究目标</h2><p>${esc(p.objective)}</p>
   <div class="inline">${selector}<button class="link" data-round-report>本轮汇报${ic('ChevronRight')}</button></div>
  </div><div id="goalMetrics">${goalMetrics()}</div></section>`;
}
function policy(k){
 const rule=ev.policy?.[k]||{};
 const items=[['floor','下限'],['ceiling','上限'],['min_gain','最小改善'],['tolerance','允许退化']];
 return items.filter(([field])=>Number.isFinite(rule[field])).map(([field,label])=>{
   const suffix=unit(k)==='%'?(field==='floor'||field==='ceiling'?'%':' 个百分点'):'';
   return `<small>${label} ${fmt(rule[field])}${suffix}</small>`;
 }).join('');
}
function goalMetrics(){
 const base=p.baseline;
 const rows=stats.metrics.map(k=>{
   const group=ev.primary.includes(k)?'主指标':ev.checks?.includes(k)?'约束指标':'仅记录';
   const direction={min:'降低',max:'提高',one:'接近 1'}[tree.spec?.directions?.[k]];
   const show=v=>fmt(aggregate(v,k)?.mean);
   return `<div class="goalItem" data-key="${esc(k)}"><span>${esc(metricTitle(k))}</span>
    <strong>${group}${direction?' · '+direction:''}</strong>${policy(k)}<small>${esc(base)}　<b>${show(base)}</b></small>
    ${complete&&chosen?`<small class="newValue">${esc(chosen)}　<b>${show(chosen)}</b></small>`:''}</div>`;
 }).join('');
 return `<div class="goalGrid">${rows}</div>`;
}
function overview(){
 const fields=new Set();
 for(const job of jobs)for(const point of job.curve||[])
   for(const [key,value] of Object.entries(point))if(key!=='step'&&Number.isFinite(value))fields.add(key);
 const opts=[...fields];
 return goalCard()+metricsRow()+`<section class="panel">${section('训练曲线',opts.length?`<select id="metric" aria-label="选择训练指标">${opts.map(k=>`<option value="${esc(k)}">${esc(metricTitle(k))}</option>`).join('')}</select>`:'')}
 ${opts.length?`<div class="legend">${names.map(v=>`<button aria-pressed="true" data-line="${esc(v)}">${tasklabel(v)}</button>`).join('')}</div>
 <div id="chart" class="plot"></div><div class="plotfoot"><span>各方案已启动种子的均值 · 线性插值</span><span>训练步数</span></div>`:noData('等待可用的训练曲线')}</section>`;
}

// Both the seed average and hover values use interpolation within the measured range.
function interpolate(points,x){
 const i=points.findIndex(([step])=>step>=x), [right,b]=points[i];
 if(right===x)return b;
 const [left,a]=points[i-1];
 return a+(b-a)*(x-left)/(right-left);
}
function curveFor(v,key){
 const series=forArm(v).map(j=>(j.curve||[]).filter(t=>Number.isFinite(t[key])).map(t=>[t.step,t[key]])).filter(a=>a.length);
 if(!series.length)return [];
 const left=Math.max(...series.map(a=>a[0][0])),right=Math.min(...series.map(a=>a.at(-1)[0]));
 const xs=[...new Set(series.flatMap(a=>a.map(([x])=>x)))].filter(x=>x>=left&&x<=right).sort((a,b)=>a-b);
 return xs.map(x=>[x,avg(series.map(a=>interpolate(a,x)))]);
}
function plot(){
 const box=$('#chart');
 if(!box)return;
 const key=$('#metric').value, series=$$('.legend button:not(.off)').map(b=>b.dataset.line).map(v=>[v,curveFor(v,key)]).filter(([,a])=>a.length);
 if(!series.length){
  box.onpointerleave=box.onpointermove=null;
  box.innerHTML=noData('请选择有数据的方案');
  return;
 }
 const w=box.clientWidth,h=box.clientHeight,x0=46,y0=15,w0=w-x0-14,h0=h-y0-30;
 if(w0<1)return;
 const all=series.flatMap(([,a])=>a),ys=all.map(z=>z[1]);
 const low=Math.min(...ys),high=Math.max(...ys);
 const rough=(high-low||Math.abs(high)||1)/4,mag=10**Math.floor(Math.log10(rough));
 const delta=mag*[1,1.5,2,2.5,3,4,5,6,8,10].find(x=>x*mag>=rough);
 const lo=Math.floor(low/delta)*delta,hi=Math.ceil(high/delta)*delta+(low===high?delta:0);
 const last=Math.max(1,...all.map(z=>z[0])),xticks=w<500?4:5;
 const dx=Math.ceil(last/xticks/(last>=8000?1000:1))*(last>=8000?1000:1);
 const x=a=>x0+a/(xticks*dx)*w0, y=a=>y0+(hi-a)/(hi-lo)*h0;
 let html=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(metricTitle(key))}随训练步数变化">`;
 for(let i=0;i<=Math.round((hi-lo)/delta);i++){
  const val=lo+i*delta;
  html+=`<line x1="${x0}" y1="${y(val)}" x2="${x0+w0}" y2="${y(val)}" stroke="#dfe6ef" stroke-dasharray="${i?'4 4':'0'}"/>
  <text x="${x0-10}" y="${y(val)+4}" text-anchor="end">${fmt(val)}</text>`;
 }
 for(let i=0;i<=xticks;i++)html+=`<text x="${x(dx*i)}" y="${h-8}" text-anchor="middle">${short(dx*i)}</text>`;
 for(const [v,a] of series){
  const [u,z]=a.at(-1);
  html+=`<polyline points="${a.map(([i,j])=>[x(i).toFixed(2),y(j).toFixed(2)].join(',')).join(' ')}" fill="none" stroke="${color(v)}" stroke-width="2.35" stroke-linejoin="round" stroke-linecap="round"/>
    <circle cx="${x(u)}" cy="${y(z)}" r="4" fill="${color(v)}" stroke="white" stroke-width="1.6"/>`;
 }
 box.innerHTML=html+`<g id="cross"></g></svg><div class="tip" hidden></div>`;
 const tip=$('.tip');
 const hide=()=>{tip.hidden=true;$('#cross').innerHTML=''};
 box.onpointerleave=hide;
 box.onpointermove=e=>{
  const xx=e.clientX-box.getBoundingClientRect().left;
  const t=Math.round((xx-x0)/w0*xticks*dx);
  let points='',rows='';
  for(const [v,a] of series){
   if(t<a[0][0]||t>a.at(-1)[0])continue;
   const z=interpolate(a,t);
   rows+=`<br><i class="dot" style="color:${color(v)}"></i>${esc(v)}　${fmt(z)}`;
   points+=`<circle cx="${xx}" cy="${y(z)}" r="4" fill="${color(v)}" stroke="white" stroke-width="1.5"/>`;
  }
  if(!rows){hide();return}
  $('#cross').innerHTML=`<line x1="${xx}" x2="${xx}" y1="${y0}" y2="${h0+y0}" stroke="#a3adc1" stroke-dasharray="4 3"/>${points}`;
  tip.innerHTML=`${num(t)} 步 · 插值${rows}`;
  tip.hidden=false;tip.style.top='10px';tip.style.left=(xx>w/2?Math.max(0,xx-tip.offsetWidth-12):xx+12)+'px';
 };
}
const param=v=>Array.isArray(v)?(v.length?v.join(' / '):'无'):typeof v==='boolean'?(v?'开启':'关闭'):typeof v==='object'?JSON.stringify(v):v;
function modal(j){
 const arm=tree.rounds.at(-1).arms.find(a=>a.id===j.variant);
 $('#dialogcontent').innerHTML=`<div class="panelTitle"><h2>${esc(j.id)}　${jobTag(j)}</h2><button data-close aria-label="关闭">${ic('X')}</button></div>
 ${facts([['服务器',humanHost(j.host)],['GPU 编号',j.gpus.join(', ')||'—'],['训练步数',num(j.step)+' / '+num(j.total)],['种子',j.seed],
 ...(j.experiment_type?[['实验类型',experimentTypes[j.experiment_type].label]]:[]),
 ['改动',armChange(arm)||'—'],
 ['训练尝试',j.attempt||'尚未启动'],['最近更新时间',stamp(j.updated_at)||'—'],
 ['训练速度',j.seconds_per_step?(1/j.seconds_per_step).toFixed(2)+' 步/秒':'—'],['评测产物',j.outputs.join('、')||'暂无']])}
 ${j.error?`<p class="notice">${esc(j.error)}</p>`:''}
 ${(j.retries||[]).map(x=>`<p class="notice">${stamp(x.time)}　${esc(x.error)} · 退出码 ${esc(x.code)}</p>`).join('')}
 <p class="muted">以上为采集时的记录</p>`;
 $('#details').showModal();
}
const aggregate=(v,k)=>complete?stats.groups[v]?.[k]:null;
function cell(stat){
 return stat?fmt(stat.mean)+(stat.sd==null?'':' ± '+fmt(stat.sd)):'—';
}
function ranks(){
 const k=$('#comparison').value;
 const data=allArms.map(v=>[v,aggregate(v,k)]).filter(([,d])=>d);
 const values=data.map(([,d])=>d.mean);
 const min=Math.min(0,...values),span=Math.max(0,...values)-min||1;
 const zero=-100*min/span;
 $('#ranks').innerHTML=data.length?data.map(([v,d])=>{
   const width=100*Math.abs(d.mean)/span, start=d.mean<0?zero-width:zero;
   return `<div class="rank"><b>${esc(v)}</b><div class="rail"><b style="margin-left:${start}%;width:${width}%;background:${color(v)}"></b></div><span>${cell(d)}</span></div>`;
 }).join(''):noData('等待核验全部评测结果');
}
function results(){
 const headers=stats.metrics.map(k=>esc(metricTitle(k)));
 const summaryTable=table(['方案',...headers],allArms.map(v=>`<tr class="${v===p.baseline?'historical':''}"><td><b>${esc(v)}</b>${v===p.baseline?' · 基线':''}</td>${stats.metrics.map(k=>`<td>${cell(aggregate(v,k))}</td>`).join('')}</tr>`).join(''));
 const pairs=(complete?stats.contrasts:[]).map(row=>`<tr><td>${esc(row.label)}</td>${stats.metrics.map(k=>`<td>${cell(row.metrics[k])}</td>`).join('')}</tr>`);
 return `<section class="panel">${section('评测对比',`<select id="comparison" aria-label="比较指标">${stats.metrics.map((k,i)=>`<option value="${esc(k)}">${headers[i]}</option>`).join('')}</select>`)}
 <p class="muted">每组 ${p.train_seeds.length} 个训练种子 · 均值${p.train_seeds.length>1?' ± 样本标准差':''}</p>
 <div class="ranks" id="ranks"></div></section>
 <section class="panel">${section('各方案指标')}${summaryTable}</section>
 ${pairs.length?`<section class="panel">${section('同种子配对差')}${table(['比较',...stats.metrics.map(k=>esc(metricTitle(k,true)))],pairs.join(''))}</section>`:''}`;
}
function jobsCsv(){
 const cols=['id','variant','seed','stage','step','total','host','gpus','attempt','error','experiment_type'];
 const quote=x=>'"'+String(x??'').replace(/^[=+\-@\t\r]/,"'$&").replaceAll('"','""')+'"';
 return '\uFEFF'+[cols,...jobs.map(j=>cols.map(k=>j[k]))].map(row=>row.map(quote).join(',')).join('\r\n');
}
function download(idx){
 const [,,ext,body]=downloads[idx];
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([body()],{type:'application/octet-stream'}));
 a.download=`${p.project}-${p.round}-${ext}`;
 document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
 $('.download').open=false;
}
function page(idx){
 treeSize?.disconnect();
 $$('nav button').forEach((btn,i)=>{btn.classList.toggle('active',idx===i);btn.setAttribute('aria-current',idx===i?'page':'false')});
 const message=[s.identity_warning,s.validation_error,waiting&&'资源可用后，请使用原计划和原输出目录接续实验。'].filter(Boolean).join(' ');
 const notice=message?`<div class="notice">${esc(message)}</div>`:'';
 $('#view').innerHTML=notice+tabs[idx][2]();
 if(idx===0){plot();tick()}
 if(idx===1)watchTree();
 if(idx===2)ranks();
 window.scrollTo(0,0);
}
document.addEventListener('click',e=>{
 if(!e.target.closest('.download'))$('.download').open=false;
 const t=e.target.closest('button, tr.open');
 if(!t)return;
 const d=t.dataset;
 if(d.page!=null)page(+d.page);
 if(d.roundReport!=null){
   page(1);
   $('#round-report').focus();
 }
 if(d.hypothesis!=null)highlightHypothesis(t);
 if(d.pos||d.roundToggle!=null)openBranch(t);
 if(d.parent!=null)goToArm(parentCard(+d.parent));
 if(d.pickArm)goToArm($(`[data-pos="${d.pickArm}"]`));
 if(d.collapse!=null)closeBranch(true);
 if(d.job)modal(jobs.find(j=>j.id===d.job));
 if(d.close!=null)$('#details').close();
 if(d.line!=null){
   t.classList.toggle('off');t.setAttribute('aria-pressed',!t.classList.contains('off'));plot();
 }
 if(d.save!=null)download(+d.save);
});
document.addEventListener('keydown',e=>{
 if(e.key==='Enter'&&e.target.matches('tr.open'))e.target.click();
 if(e.key==='Escape')$('.download').open=false;
});
document.addEventListener('change',e=>{
 if(e.target.id==='goalArm'){chosen=e.target.value;$('#goalMetrics').innerHTML=goalMetrics()}
 if(e.target.id==='metric')plot();
 if(e.target.id==='comparison')ranks();
 if(e.target.id==='jobFilter')filterJobs();
});
document.addEventListener('input',e=>{if(e.target.id==='search')filterJobs()});
window.addEventListener('resize',plot);
page(0);
if(!complete&&s.next_check)setInterval(tick,1000);
