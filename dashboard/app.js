
'use strict';
const $ = q => document.querySelector(q), $$ = q => [...document.querySelectorAll(q)];
const {plan:p,state:s,summary:stats,journal,report,tree}=JSON.parse($('#data').textContent);
const jobs=s.jobs, n=jobs.length, allArms=Object.keys(p.variants);
const names=[...new Set(jobs.map(j=>j.variant))], forArm=v=>jobs.filter(j=>j.variant===v);
const esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const ic=name=>`<svg class="icon" aria-hidden="true"><use href="#i${name}"/></svg>`;
const colors=['#3559f3','#10a487','#f29337','#8e65dc','#d76495','#448fab'];
const color=v=>colors[names.indexOf(v)%colors.length]||'#728199';
const avg=a=>a.reduce((x,y)=>x+y,0)/a.length;
const short=x=>x>=1000?+(x/1000).toFixed(1)+'k':+x.toFixed(2);
const num=x=>Number.isFinite(x)?x.toLocaleString('en-US'):'—';
const fmt=(v,k)=>!Number.isFinite(v)?'—':v.toFixed(['mae','rmse'].includes(k)?4:2);
const sum=(a,f)=>a.reduce((t,x)=>t+f(x),0);
const progress=a=>a.length?100*sum(a,j=>j.step)/sum(a,j=>j.total):0;
const bar=(pct,c)=>`<div class="rail"><b style="width:${Math.min(100,Math.max(0,pct))}%;background:${c}"></b></div>`;
const stamp=d=>d?new Date(Date.parse(d)+28800000).toISOString().slice(0,19).replace('T',' '):'';
const hm=d=>stamp(d).slice(11,16);
const humanHost=h=>esc((h||'—').replace(/^baiduyun(\d+)$/,'百度云 $1').replace('localhost','本机'));
const active=j=>['training','initializing','validating'].includes(j.stage);
const issue=j=>['unknown','failed','blocked'].includes(j.stage);
const count=f=>jobs.filter(f).length;
const label={queued:'排队中',training:'训练中',validating:'短训中',initializing:'初始化',evaluating:'评测中',failed:'失败',completed:'已完成',unknown:'待核实',blocked:'已阻塞'};
const tag=(k,msg)=>`<span class="tag ${Object.hasOwn(label,k)?k:'unknown'}">${esc(msg||label[k]||k)}</span>`;
const section=(title,extra='')=>`<div class="panelTitle"><h2>${title}</h2>${extra}</div>`;
const card=(title,icon,value,subtitle,c)=>`<article class="metric" style="--tint:${c}"><div class="metricLabel">${ic(icon)}${title}</div><div class="value">${value}</div><small>${subtitle}</small></article>`;
const link=(i,title)=>`<button class="link" data-page="${i}">${title}${ic('ChevronRight')}</button>`;
const table=(cols,body)=>`<div class="scroll"><table><thead><tr>${cols.map(k=>`<th>${k}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
const facts=items=>`<div class="facts">${items.map(([k,v])=>`<div><small>${esc(k)}</small><b>${esc(v)}</b></div>`).join('')}</div>`;
const noData=t=>`<div class="empty">${esc(t)}</div>`;
const tasklabel=(v,name)=>`<span class="tasklabel"><i class="dot" style="--c:${color(v)}"></i>${esc(name||v)}</span>`;
const stage=s.validation_error||count(issue)||(s.evaluated===n&&!s.complete)?'unknown':s.complete?'completed':count(active)?'training':count(j=>j.stage==='queued')?'queued':'evaluating';
const isRobot=p.adapter==='partymimic';
const tabs=[['LayoutDashboard','实验总览',overview],['ListChecks','任务明细',tasks],['ChartNoAxesCombined','评测对比',results]];
const vName={progress_weight:'进度权重',extra_smoothing_ms:'新增平滑窗口 (ms)',sine:'正弦项',quadratic:'二次项'};
const metrics={sim_rew:'模拟奖励',wm_loss:'世界模型损失',pi_loss:'策略损失',mse:'训练均方误差',rmse:'验证 RMSE',mae:'验证 MAE',success_pct:'5 s 恢复率 (%)',success3_pct:'3 s 恢复率 (%)',all_pct:'跟踪通过率 (%)',ground_pct:'地面通过率 (%)',hit120_pct:'120 Nm 触顶率 (%)',all_local_mm:'MPJPE (mm)',stable_s_p50:'站稳中位数 (s)',over2_pct:'后段速度超过两倍 (%)',knee_ratio_p50:'膝速比',net_lt_1cm_200ms_pct:'200 ms 净位移不足 1 cm (%)'};
const title=p.title||`${p.project} · ${p.round}`;
document.title=`${title} — AutoAblation`;
$('nav').innerHTML=tabs.map(([icon,text],i)=>`<button data-page="${i}">${ic(icon)}${text}</button>`).join('');
$('.download > summary').innerHTML=ic('Download')+'导出'+ic('ChevronDown');
$('.menu').innerHTML=[['Table2','任务进度 CSV'],['FileJson','实验快照 JSON'],['FileText','分析报告 MD']].map(([i,t],idx)=>`<button data-save="${idx}">${ic(i)}${t}</button>`).join('');
const round=p.round.match(/^round(\d+)$/i);
$('#heading').innerHTML=`<div><div class="headrow"><h1>${esc(title)}</h1>${tag(stage,stage==='training'?'运行中':null)}</div>
<div class="caption"><span class="kicker">${esc(round?'ROUND '+round[1]:p.round)}</span><span>基线 ${esc(p.baseline)}</span><i></i><span>${names.length} 组方案 × ${p.train_seeds.length} 个种子</span><i></i><span>${num(p.training.iterations)} 步</span></div></div>
<div class="stamp">数据快照 · 北京时间<strong>${stamp(s.generated_at)}</strong></div>`;
function metricsRow(){
 const pct=progress(jobs), gpu=new Set(jobs.filter(active).flatMap(j=>j.gpus.map(g=>j.host+':'+g)));
 const eta=s.eta, hosts=[...new Set(jobs.filter(active).map(j=>j.host))];
 const taskInfo=`<span>训练完成 ${s.trained}/${n}</span><span>评测齐全 ${s.evaluated}/${n}</span>`;
 return `<div class="metrics">
 ${card('总训练进度','CircleGauge',pct.toFixed(1)+'<span> %</span>',bar(pct,colors[0]),colors[0])}
 ${card('在训任务','Activity',count(active)+` <span>/ ${n}</span>`,taskInfo,colors[1])}
 ${p.resources?.gpus_per_run?card('训练分配 GPU','Cpu',gpu.size+' <span>张</span>',hosts.map(h=>`<span>${humanHost(h)} · ${[...gpu].filter(k=>k.startsWith(h+':')).length} 张</span>`).join('')||'无在训任务',colors[3]):card('实验方案','Layers',names.length+' <span>组</span>',`每组 ${p.train_seeds.length} 个训练种子`,colors[3])}
 ${card('下次唤醒','CalendarClock',s.complete?'已结束':hm(s.next_check)||'<span>未确认</span>',s.complete?'本轮评测已核验':s.next_check?'<span id="timer"></span>':eta?'建议 '+hm(eta.suggested_check)+' 复查':'未安排检查',colors[2])}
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
 <td>${tasklabel(j.variant,j.id)}</td><td>${tag(j.stage)}</td><td>${humanHost(j.host)}</td><td>${esc(j.gpus.join(', ')||'—')}</td>
 <td><div class="cell">${bar(progress([j]),color(j.variant))}<span class="num">${progress([j]).toFixed(1)}%</span></div></td>
 <td>${num(j.step)} / ${num(j.total)}</td><td>${esc(j.attempt||'—')}</td><td>${j.outputs.length} / ${p.evaluation.required_outputs?.length||0}</td>
 <td>${ic('ChevronRight')}</td></tr>`).join(''));
}
const objectiveLabels={
 over2_pct:['后段速度超两倍占比','减少突增'],
 knee_ratio_p50:['膝关节速度比','避免突然伸膝'],
 net_lt_1cm_200ms_pct:['近停顿占比','减少停顿'],
 success_pct:['5 s 恢复率',Number.isFinite(p.evaluation.recovery_target_5s_pct)?`目标 ≥ ${p.evaluation.recovery_target_5s_pct}%`:'提高'],
 hit120_pct:['120 Nm 触顶率','降低'],
 all_pct:['原动作跟踪通过率','保持精度'],
 success3_pct:['3 s 恢复率','交叉检查'],
 ground_pct:['地面动作通过率','保持精度'],
 all_local_mm:['跟踪误差 MPJPE','避免增大'],
 stable_s_p50:['站稳时间中位数','仅记录'],
 rmse:['验证 RMSE','降低'],mae:['验证 MAE','降低']
};
const objectiveKeys=[...new Set(['primary','checks','descriptive'].flatMap(k=>p.evaluation[k]||[]))];
if(isRobot)objectiveKeys.sort((a,b)=>Object.keys(objectiveLabels).indexOf(a)-Object.keys(objectiveLabels).indexOf(b));
const candidates=names.filter(v=>v!==p.baseline);
let chosen=candidates[0];
function goalCard(){
 const selector=candidates.length&&stats.complete?`<select id="goalArm" aria-label="选择对比方案">${candidates.map(v=>`<option value="${esc(v)}" ${chosen===v?'selected':''}>对比 ${esc(v)}</option>`).join('')}</select>`:'';
 return `<section class="panel goals" aria-labelledby="goalTitle">
  <div class="goalHead"><h2 id="goalTitle">${ic('Target')}研究目标</h2><p>${esc(p.objective)}</p>
   <div class="inline">${selector}${link(2,'评测对比')}</div>
  </div><div id="goalMetrics">${goalMetrics()}</div></section>`;
}
function goalMetrics(){
 const base=p.baseline;
 const pairs=(s.continuity||[]).filter(r=>r.seed==='pooled');
 const matched=pairs.find(r=>r.variant===base && r.pair===chosen);
 const historical=pairs.find(r=>r.variant===base&&!allArms.includes(r.pair));
 const reference=matched||historical;
 const current=matched&&pairs.find(r=>r.variant===chosen&&r.pair===chosen&&r.valid===matched.valid);
 const rows=objectiveKeys.map(k=>{
   const isPair=isRobot&&p.evaluation.primary.includes(k);
   const first=isPair?reference?.[k]:aggregate(base,k)?.mean;
   const second=isPair?(stats.paired?.[chosen]?current?.[k]:null):stats.groups?.[chosen]?.[k]?.mean;
   const [label,aim]=objectiveLabels[k]||[k,p.evaluation.descriptive?.includes(k)?'仅记录':p.evaluation.primary.includes(k)?'主指标':'检查项'];
   const unit=k.endsWith('_pct')?'%':k.endsWith('_mm')?' mm':k==='stable_s_p50'?' s':'';
   const show=x=>Number.isFinite(x)?fmt(x,k)+unit:'—';
   return `<div class="goalItem" data-key="${esc(k)}"><span>${esc(label)}${isPair?' *':''}</span>
    <strong>${esc(aim)}</strong><small>${esc(base)}　<b>${show(first)}</b></small>
    ${stats.complete?`<small class="newValue">${esc(chosen)}　<b>${show(second)}</b></small>`:''}</div>`;
 }).join('');
 const evidence=reference?`* ${matched?'本轮配对':`历史参考 ${esc(base)} 与 ${esc(reference.pair)} 配对`}，${num(reference.valid)} 条有效轨迹。近停顿指 200 ms 内净高度变化不足 1 cm。`:'';
 return `<div class="goalGrid">${rows}</div><div class="goalNotes">${!s.complete?'本轮待核验。':''}${evidence}常规指标取 ${p.train_seeds.length} 个种子的均值。</div>`;
}
function overview(){
 const samples=jobs.find(j=>j.curve?.length)?.curve[0]||{};
 const opts=[...new Set(['sim_rew','wm_loss','pi_loss','mse',...Object.keys(samples)])].filter(k=>k!=='step'&&k in samples);
 return (s.validation_error?`<div class="notice">${esc(s.validation_error)}</div>`:"")+goalCard()+metricsRow()+`<section class="panel">${section('训练曲线',opts.length?`<select id="metric" aria-label="选择训练指标">${opts.map(k=>`<option value="${esc(k)}">${esc(metrics[k]||k)}</option>`).join('')}</select>`:'')}
 ${opts.length?`<div class="legend">${names.map(v=>`<button aria-pressed="true" data-line="${esc(v)}">${tasklabel(v)}</button>`).join('')}</div>
 <div id="chart" class="plot"></div><div class="plotfoot"><span>各方案已启动种子的均值 · 线性插值</span><span>训练步数</span></div>`:noData('等待可用的训练曲线')}</section>`;
}


// Use only the shared measured range of the contributing seeds. No extrapolation.
function curveFor(v,key){
 const series=forArm(v).map(j=>j.curve?.filter(t=>Number.isFinite(t[key]))).filter(a=>a?.length);
 if(!series.length)return [];
 const left=Math.max(...series.map(a=>a[0].step)),right=Math.min(...series.map(a=>a.at(-1).step));
 const xs=[...new Set(series.flatMap(a=>a.map(t=>t.step)))].sort((a,b)=>a-b).filter(x=>x>=left&&x<=right);
 return xs.map(x=>[x,avg(series.map(a=>{
  let i=a.findIndex(t=>t.step>=x),u=a[i],l=a[i-1];
  return u.step===x?u[key]:l[key]+(x-l.step)/(u.step-l.step)*(u[key]-l[key]);
 }))]);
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
 let html=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(metrics[key]||key)}随训练步数变化">`;
 for(let i=0;i<=Math.round((hi-lo)/delta);i++){
  const val=lo+i*delta;
  html+=`<line x1="${x0}" y1="${y(val)}" x2="${x0+w0}" y2="${y(val)}" stroke="#dfe6ef" stroke-dasharray="${i?'4 4':'0'}"/>
  <text x="${x0-10}" y="${y(val)+4}" text-anchor="end">${+val.toFixed(5)}</text>`;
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
   const i=a.findIndex(z=>z[0]>=t), [r,h]=a[i], [l,b]=a[i-1]||a[i];
   const z=r===t?h:b+(h-b)*(t-l)/(r-l);
   rows+=`<br><i class="dot" style="color:${color(v)}"></i>${esc(v)}　${z.toFixed(4)}`;
   points+=`<circle cx="${xx}" cy="${y(z)}" r="4" fill="${color(v)}" stroke="white" stroke-width="1.5"/>`;
  }
  if(!rows){hide();return}
  $('#cross').innerHTML=`<line x1="${xx}" x2="${xx}" y1="${y0}" y2="${h0+y0}" stroke="#a3adc1" stroke-dasharray="4 3"/>${points}`;
  tip.innerHTML=`${num(t)} 步 · 插值${rows}`;
  tip.hidden=false;tip.style.top='10px';tip.style.left=(xx>w/2?Math.max(0,xx-tip.offsetWidth-12):xx+12)+'px';
 };
}
const factors=Object.keys(p.variants[p.baseline]).filter(k=>k!=='source');
const param=(v,k)=>Array.isArray(v)?(v.length?v.join(' / '):'无'):typeof v==='boolean'?(v?'开启':'关闭'):k==='progress_weight'?v*100+'%':typeof v==='object'?JSON.stringify(v):v;
function modal(j){
 $('#dialogcontent').innerHTML=`<div class="panelTitle"><h2>${esc(j.id)}　${tag(j.stage)}</h2><button data-close aria-label="关闭">${ic('X')}</button></div>
 ${facts([['服务器',humanHost(j.host)],['GPU 编号',j.gpus.join(', ')||'—'],['训练步数',num(j.step)+' / '+num(j.total)],['种子',j.seed],
 ...factors.map(k=>[vName[k]||k,param(p.variants[j.variant][k],k)]),
 ['训练尝试',j.attempt||'尚未启动'],['最近更新时间',stamp(j.updated_at)||'—'],
 ['训练速度',j.seconds_per_step?(1/j.seconds_per_step).toFixed(2)+' 步/秒':'—'],['评测产物',j.outputs.join('、')||'暂无']])}
 ${j.error?`<p class="notice">${esc(j.error)}</p>`:''}
 ${(j.retries||[]).map(x=>`<p class="notice">${stamp(x.time)}　${esc(x.error)} · 退出码 ${esc(x.code)}</p>`).join('')}
 <p class="muted">以上为采集时的记录</p>`;
 $('#details').showModal();
}
function statLine(rows,key){
 const values=rows.map(x=>x[key]).filter(Number.isFinite);
 if(!values.length)return null;
 const mean=avg(values);
 const sd=values.length>1?Math.sqrt(sum(values,x=>(x-mean)**2)/(values.length-1)):null;
 return {mean,sd,n:values.length};
}
function cell(stat,key){
 return stat?fmt(stat.mean,key)+(stat.sd==null?'':' ± '+fmt(stat.sd,key)):'—';
}
const resultKeys=isRobot?['success_pct','success3_pct','all_pct','ground_pct','all_local_mm','hit120_pct','stable_s_p50']:stats.metrics;
const resultData=[...(s.history||[])];
for(const r of (s.rows||[])){
 if(!resultData.some(h=>h.variant===r.variant&&h.seed===r.seed))resultData.push(r);
}
const resultArms=[...new Set([...resultData.map(r=>r.variant),...allArms])];
function aggregate(v,k){
 const rows=resultData.filter(r=>r.variant===v);
 const stat=statLine(rows,k);
 return stat?.n===p.train_seeds.length&&new Set(rows.map(r=>r.seed)).size===stat.n?stat:null;
}
function ranks(){
 const k=$('#comparison').value;
 const data=resultArms.map(v=>[v,aggregate(v,k)]).filter(([,d])=>d);
 const maximum=k.endsWith('_pct')?100:Math.max(1e-15,...data.map(([,d])=>Math.abs(d.mean)));
 $('#ranks').innerHTML=data.length?data.map(([v,d])=>`<div class="rank"><b>${esc(v)}</b>${bar(Math.abs(d.mean)/maximum*100,v===p.baseline?colors[0]:color(v))}<span>${cell(d,k)}</span></div>`).join(''):noData('暂无完整评测组');
}
function results(){
 const pairs=(s.continuity||[]).filter(r=>r.seed==='pooled');
 const summaryTable=table(['方案','数据',...resultKeys.map(k=>esc(metrics[k]||k))],resultArms.map(v=>`<tr class="${v===p.baseline?'historical':''}"><td><b>${esc(v)}</b></td><td>${v===p.baseline?'基线':!allArms.includes(v)?'历史':aggregate(v,resultKeys[0])?'本轮':'待评测'}</td>${resultKeys.map(k=>`<td>${cell(aggregate(v,k),k)}</td>`).join('')}</tr>`).join(''));
 return `<section class="panel">${section('评测对比',`<select id="comparison" aria-label="比较指标">${resultKeys.map(k=>`<option value="${esc(k)}">${esc(metrics[k]||k)}</option>`).join('')}</select>`)}
 <p class="tagline">每组 ${p.train_seeds.length} 个训练种子 · 均值 ± 样本标准差。${!s.complete?'本轮结果尚未核验齐全，暂不推荐新方案。':'详细统计见导出的分析报告。'}</p>
 <div class="ranks" id="ranks"></div></section>
 <section class="panel">${section('各方案指标')}<p class="tagline">缺失值标为 —。百分比指标以 % 为单位。</p><br>${summaryTable}</section>
 ${pairs.length?`<section class="panel">${section('起身连续性 · 配对轨迹')}<p class="tagline">对每组独立筛选共同成功且有效的上穿轨迹，三个种子合并。膝速比取后段与前段角速度 RMS 的比值中位数。</p><br>
 ${table(['对照','方案','有效轨迹','后段速度超过两倍','膝速比','200 ms 净位移不足 1 cm'],pairs.map(r=>`<tr><td>${esc(p.baseline)} ↔ ${esc(r.pair)}</td><td>${esc(r.variant)}</td><td>${num(r.valid)}</td><td>${fmt(r.over2_pct)}%</td><td>${fmt(r.knee_ratio_p50)}</td><td>${fmt(r.net_lt_1cm_200ms_pct)}%</td></tr>`).join(''))}</section>`:''}
 ${stats.complete?`<section class="panel">${section('同种子配对差')}<p class="tagline">先逐个种子求差，再计算均值与样本标准差。百分比指标差值以百分点为单位。</p><br>${table(['比较',...stats.metrics.map(k=>esc((metrics[k]||k).replace('(%)','')))],stats.contrasts.map(r=>`<tr><td>${esc(r.label)}</td>${stats.metrics.map(k=>`<td>${cell(r.metrics[k],k)}</td>`).join('')}</tr>`).join(''))}</section>`:''}`;
}
function download(idx){
 const cols=['id','variant','seed','stage','step','total','host','gpus','attempt','error'];
 const quote=x=>'"'+String(x??'').replace(/^[=+\-@\t\r]/,"'$&").replaceAll('"','""')+'"';
 const csv=[cols,...jobs.map(j=>cols.map(k=>j[k]))].map(row=>row.map(quote).join(',')).join('\r\n');
 const [ext,body]=[['jobs.csv','\uFEFF'+csv],['snapshot.json',JSON.stringify(s,null,2)],['report.md',report]][idx];
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([body],{type:'application/octet-stream'}));
 a.download=`${p.project}-${p.round}-${ext}`;
 document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
 $('.download').open=false;
}
function page(idx){
 treeSize?.disconnect();
 $$('nav button').forEach((btn,i)=>{btn.classList.toggle('active',idx===i);btn.setAttribute('aria-current',idx===i?'page':'false')});
 $('#view').innerHTML=tabs[idx][2]();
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
if(s.next_check)setInterval(tick,1000);
