'use strict';
function measurementView(data){
 const {objective,baseline,seeds,metrics,groups,labels,units,verified,note,supplement}=data;
 const categories=new Map();
 for(const [key,title] of [['primary','主指标'],['checks','约束指标'],['descriptive','仅记录']]){
  for(const metric of groups[key])if(!categories.has(metric))categories.set(metric,title);
 }
 const metricRows=names=>names.map(key=>{
  const {by_seed,mean,sd}=metrics[key];
  const name=esc(Object.hasOwn(labels,key)?labels[key]:key);
  const unit=esc(Object.hasOwn(units,key)?units[key]:key.endsWith('_pct')?'%':'');
  const caption=`${name}${unit?` (${unit})`:''}`;
  return `<tr><th scope="row">${caption}</th><td>${categories.get(key)||'补充指标'}</td>
  ${seeds.map(seed=>`<td>${fmt(by_seed[seed])}</td>`).join('')}
  <td>${fmt(mean)}</td><td>${fmt(sd)}</td></tr>`;
 }).join('');
 const columns=['指标','用途',...seeds.map(seed=>'种子 '+seed),'均值','样本标准差'];
 const selected=[...categories.keys()];
 const measured=selected.filter(key=>Object.hasOwn(metrics,key));
 const missing=selected.filter(key=>!Object.hasOwn(metrics,key));
 const extra=Object.keys(metrics).filter(key=>!categories.has(key));
 return `
  <section class="panel goals measurement-section" id="overview">
   <div class="goalHead"><h2>${ic('Target')}研究目标</h2><p>${esc(objective)}</p></div>
  </section>
  <section class="panel measurement-section" id="measurements">
   ${section('基线测量 · '+esc(baseline),`<span class="muted">${verified?'按训练种子汇总':'按已有记录重新汇总 · 运行收据未复核'}</span>`)}
   ${note?`<p class="measurement-note">${esc(note)}</p>`:''}
   ${table(columns,metricRows(measured.length?measured:extra))}
   ${measured.length&&extra.length?`<details class="measurement-extra">
     <summary class="link">其他实测指标${ic('ChevronDown')}</summary>
     ${table(columns,metricRows(extra))}
   </details>`:''}
   ${missing.length?`<details class="measurement-extra">
     <summary class="link">测量记录无同名指标（${missing.length} 项）${ic('ChevronDown')}</summary>
     <p>${missing.map(key=>esc(Object.hasOwn(labels,key)?labels[key]:key)).join('、')}</p>
   </details>`:''}
  </section>
  ${supplement?`<section class="panel measurement-section" id="watch">
    ${section('补充材料')}
    <a class="link" href="${esc(supplement)}">查看详细报告${ic('ArrowUpRight')}</a>
  </section>`:''}`;
}

function openMeasurementOnly(data){
 const {project,baseline,seeds,iterations,verified,supplement}=data;
 const tabs=[['overview','LayoutDashboard','实验总览'],['measurements','ChartNoAxesCombined','基线指标']];
 if(supplement)tabs.push(['watch','FileText','补充材料']);
 $('nav').innerHTML=tabs.map(([id,icon,title])=>`<button type="button" data-section="${id}">${ic(icon)}${title}</button>`).join('');
 $('.download').hidden=true;
 document.title=`${project} · 基线测量 — AutoAblation`;
 $('#heading').innerHTML=`<div>
  <div class="headrow"><h1>${esc(project)} · 基线测量</h1><span class="tag ${verified?'completed':''}">${verified?'已核验':'已有测量记录'}</span></div>
  <div class="caption"><span class="current-baseline">当前基线 <b>${esc(baseline)}</b></span>
   <span>${seeds.length} 个训练种子</span>${Number.isFinite(iterations)?`<i></i><span>${num(iterations)} 步</span>`:''}</div>
 </div>`;
 $('#view').innerHTML=measurementView(data);
 function goToSection(id,scroll){
  if(!tabs.some(([key])=>key===id))id='overview';
  for(const button of $$('[data-section]')){
    const active=button.dataset.section===id;
    button.classList.toggle('active',active);
    button.setAttribute('aria-current',active?'location':'false');
  }
  if(scroll)document.getElementById(id).scrollIntoView();
 }
 $('nav').addEventListener('click',event=>{
  const id=event.target.closest('[data-section]')?.dataset.section;
  if(!id)return;
  if(location.hash===`#${id}`)goToSection(id,true);
  else location.hash=id;
 });
 window.addEventListener('hashchange',()=>goToSection(location.hash.slice(1),true));
 goToSection(location.hash.slice(1),Boolean(location.hash));
}

if(!dashboardData.plan)openMeasurementOnly(dashboardData);
