// Only the current round has training jobs in this snapshot.
const effectLabels={better:'改善',worse:'退化',mixed:'有取舍',neutral:'待判断',pending:'待评测'};
const roundTitle=id=>/^round\d+$/i.test(id)?'第 '+Number(id.slice(5))+' 轮':id;
let treeSize;
function watchTree(){
 drawTree();
 treeSize=new ResizeObserver(drawTree);
 treeSize.observe($('#experimentTree'));
}
// Variant IDs can recur. Only navigate to the recorded source round.
function armPosition(roundId,variant){
 const i=tree.rounds.findIndex(r=>r.round===roundId);
 const j=tree.rounds[i]?.arms.findIndex(a=>a.id===variant);
 return j>=0?`${i}-${j}`:null;
}
function baselineCaption(){
 const label=`当前基线 <b>${esc(currentBaseline)}</b>`;
 return baselinePos?`<button class="current-baseline" data-page="1" data-pick-arm="${baselinePos}" title="在实验树中查看当前基线">${label}${ic('ArrowUpRight')}</button>`:
    `<span class="current-baseline">${label}</span>`;
}
function roundBaselines(r){
 if(!r)return [];
 if(r.round===p.round)return [p.baseline];
 if(r.parent)return [r.parent.variant];
 // Legacy rounds may use different controls per arm, or have no recorded control.
 if(!r.arms.every(a=>typeof a.baseline==='string'&&a.baseline.trim()))return [];
 return [...new Set(r.arms.map(a=>a.baseline))];
}
function baselineHistory(r,i){
 const prev=tree.rounds[i-1], before=roundBaselines(prev), now=roundBaselines(r);
 if(!now.length)return '';
 const differentSource=prev?.parent&&r.parent&&prev.parent.round!==r.parent.round&&prev.parent.variant===r.parent.variant;
 const changed=before.length>0&&(differentSource||before.length!==now.length||now.some(v=>!before.includes(v)));
 const names=(round,ids)=>esc((differentSource?roundTitle(round.parent.round)+' ':'')+ids.join('、'));
 const value=names(r,now);
 const target=r.parent?`<button class="from-arm" data-parent="${i}" title="查看基线方案">${value}</button>`:`<b>${value}</b>`;
 const change=changed?`<span class="former-baseline">${names(prev,before)}</span><span class="baseline-next">→${target}</span>`:target;
 return `<span class="round-baseline"><b>基线</b> ${change}</span>`;
}
function armChange(a){
 const level=a.parameter_group;
 if(level)return `${level.module} = ${param(level.value)}`;
 if(a.change)return a.change;
 return Object.entries(a.config||{}).map(([k,v])=>`${k} ${param(v)}`).join(' · ');
}
function typeLabel(kind,expanded=false){
 if(!kind)return '';
 const {label,purpose}=experimentTypes[kind];
 const name=kind[0].toUpperCase()+kind.slice(1);
 if(expanded)return `<p class="arm-purpose"><b>${esc(label)} ${esc(name)}</b>　${esc(purpose)}</p>`;
 return `<span class="experiment-type" title="${esc(name)} · ${esc(purpose)}">${esc(label)}</span>`;
}
function armCard(r,a,i,j){
 const rows=r.round===p.round?forArm(a.id):[], pending=a.effect==='pending';
 const pct=progress(rows);
 const stateLabel=rows.some(issue)?'待核实':rows.some(active)?'训练中':rows.some(j=>j.waiting_for_resources)?'等待资源':
  rows.some(j=>j.stage==='queued')?'排队中':
  rows.some(j=>j.stage==='evaluating')?'评测中':'待核验';
 const effect=Object.hasOwn(effectLabels,a.effect)?a.effect:'neutral';
 const selected=baselinePos===`${i}-${j}`;
 const verdict=a.id===a.baseline?(selected?'':'本轮对照'):pending&&rows.length?stateLabel:effectLabels[effect];
 const leading=a.deltas&&Object.keys(a.deltas)[0];
 const result=a.result||(leading?deltaText(r,leading,a.deltas[leading]):a.evidence);
 const status=pending&&rows.length?
    `<span class="arm-meter">${bar(pct,'var(--blue)')}<b>${pct.toFixed(1)}%</b></span>`:
    `<span class="arm-result">${esc(result)}</span>`;
 return `<button class="tree-arm" data-arm-id="${esc(a.id)}" data-pos="${i}-${j}" data-effect="${effect}" aria-expanded="false">
 <span class="arm-top"><b>${esc(a.id)}</b>${selected?'<span class="baseline-flag">当前基线</span>':''}
 <span class="arm-refs">${typeLabel(a.experiment_type)}${esc((a.hypothesis_ids||[]).join(' · '))}</span>${verdict?`<span class="verdict">${verdict}</span>`:''}</span>
 <span class="tree-need">${esc(a.need)}</span><span class="arm-change">${esc(armChange(a))}</span>
 ${status}</button>`;
}
// Legacy rounds without display metadata show the raw key, never a later unit.
const deltaTitle=(r,k)=>metricTitle(k,true,r.round===p.round?ev:r.metric_display||{});
function deltaText(r,k,d){
 return `${deltaTitle(r,k)} ${d>0?'+':''}${fmt(d)}`;
}
function progressNotes(r){
 const note=r.progress_note||'';
 const plain=note?`<div class="progress-note">${esc(note)}</div>`:'';
 if(r.round!==p.round)return plain;

 // The latest journal entry is also stored in progress_note for archived rounds.
 const entries=(journal||'').trim().split(/(?=^## \d{4}-\d\d-\d\dT)/m).filter(Boolean);
 const renderEntry=entry=>esc(entry.trim()).replace(/^## (\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d))\s*/,
   (line,date)=>Number.isFinite(Date.parse(date))?`<time datetime="${date}">${stamp(date)}</time>`:line);
 let latest=plain;
 if(entries.length&&entries.at(-1).replace(/^## \d{4}-\d\d-\d\dT[^\n]*/,'').trim()===note){
   latest=`<div class="progress-note">${renderEntry(entries.pop())}</div>`;
 }
 if(!entries.length&&complete)return latest;
 const history=entries.map(entry=>`<div class="progress-note">${renderEntry(entry)}</div>`).join('');
 const eta=s.eta;
 const schedule=complete?'':`<div class="progress-schedule">下次唤醒　${stamp(s.next_check)||'未确认'}
   ${eta?`<div>预计完成　${stamp(eta.finish)}</div>
   <div>训练剩余约 ${esc(eta.training_minutes)} 分钟，评测约 ${esc(eta.evaluation_minutes)} 分钟，预留 ${esc(eta.margin_minutes)} 分钟。建议 ${stamp(eta.suggested_check)} 复查。</div>`:''}</div>`;
 const label=[history&&'此前记录',schedule&&'后续安排'].filter(Boolean).join('与');
 return `${latest}<details class="progress-history"><summary>${label}${ic('ChevronDown')}</summary>${history}${schedule}</details>`;
}
function evidenceLinks(r){
 return (r.evidence_from||[]).map(ref=>{
   const pos=armPosition(ref.round,ref.variant);
   return `<button class="link" data-pick-arm="${pos}" title="查看研究依据">${esc(roundTitle(ref.round))} · ${esc(ref.variant)}${ic('ArrowUpRight')}</button>`;
 }).join('');
}
function roundContext(r){
 const goals=(r.user_goals||[]).map(g=>{
   const pending=g.status==='pending';
   const date=g.recorded_at?`<time datetime="${esc(g.recorded_at)}">${stamp(g.recorded_at).slice(5,16)}</time>`:'';
   return `<div class="tree-goal" data-status="${pending?'pending':'active'}">${date}${esc(g.text)}
     ${pending?'<span class="goal-pending">待验证</span>':''}</div>`;
 }).join('');
 const hypotheses=Object.entries(r.hypotheses||{}).map(([id,text])=>{
   const linked=r.arms.filter(a=>a.hypothesis_ids?.includes(id)).map(a=>a.id);
   const hint=linked.length?'关联方案 '+linked.join('、'):'暂无关联方案';
   return `<button data-hypothesis="${esc(id)}" title="${esc(hint)}" aria-pressed="false" ${linked.length?'':'disabled'}>
     <b>${esc(id)}</b><span>${esc(text)}</span></button>`;
 }).join('');
 if(!goals&&!hypotheses)return '';
 return `<div class="round-context">
   ${goals?`<div class="context-row user-goals"><b>新增目标</b><div>${goals}</div></div>`:''}
   ${hypotheses?`<div class="context-row research-hypotheses"><b>研究假设</b><div class="hypothesis-list">${hypotheses}</div></div>`:''}
 </div>`;
}
function reportMetrics(){
 if(!complete){
   if(s.evaluated!==n||waiting)return '';
   const errors=(stats.errors||[]).filter(error=>error!==s.validation_error&&error!==s.identity_warning);
   return errors.length?`<ul class="report-errors">${errors.map(error=>`<li>${esc(error)}</li>`).join('')}</ul>`:'';
 }
 const primary=ev.primary.map(key=>[key,'主指标']);
 const checks=(ev.checks||[]).map(key=>[key,'约束指标']);
 const variants=[p.baseline,...candidates];
 const headers=['指标',...variants.map(v=>esc(v)+(v===p.baseline?' · 基线':''))];
 const rows=[...primary,...checks].map(([key,category])=>`<tr>
   <th scope="row">${esc(metricTitle(key))}<small>${category}</small></th>
   ${variants.map(v=>`<td>${cell(aggregate(v,key))}</td>`).join('')}</tr>`).join('');
 return `<div class="report-metrics">
   <div class="report-table-head"><span>每组 ${p.train_seeds.length} 个训练种子 · 均值${p.train_seeds.length>1?' ± 样本标准差':''}</span>
     <button class="link" data-page="2">完整评测与配对差${ic('ChevronRight')}</button>
   </div>
   ${table(headers,rows)}
 </div>`;
}
function roundConclusion(r){
 const current=r.round===p.round;
 const status=(r.progress_summary||'').split('　').filter(Boolean);
 if(current&&(waiting||s.validation_error)&&!hasIssues)status.splice(-1,1,waiting?'等待资源':'核验异常');
 // A verified round may have results before a researcher writes the summary.
 let finding='';
 if(current&&complete&&s.verified&&!r.progress_note){
   const groups=new Map();
   for(const a of r.arms){
     if(a.id===p.baseline||!a.evidence||a.effect==='pending')continue;
     if(!groups.has(a.evidence))groups.set(a.evidence,[]);
     groups.get(a.evidence).push(a.id);
   }
   if(groups.size)finding=`与 ${esc(p.baseline)} 相比，${[...groups].map(([evidence,ids])=>
      `${esc(ids.join('、'))} ${esc(evidence)}`).join('。')}。`;
 }
 const choice=current&&!complete?null:r.decision;
 if(!r.progress_note&&!finding&&!choice)finding=current&&!complete?'暂未得出结论':'暂无结论记录';
 const review=choice?.confirmation;
 const decision=choice?(choice.before===choice.after?`保留基线 ${esc(choice.before)}`:
   `基线 ${esc(choice.before)} → ${esc(choice.after)}`):'';
 return `<div class="context-row round-conclusion"${current?' id="round-report" role="region" tabindex="-1" aria-labelledby="round-report-title"':''}>
   <b${current?' id="round-report-title"':''}>实验结论</b><div>
   ${decision?`<strong class="decision">${decision}</strong>`:''}
   ${current&&complete&&!choice?`<strong>当前基线 ${esc(currentBaseline)}</strong>`:''}
   ${choice?.reason?`<div class="decision-reason">${esc(choice.reason)}</div>`:''}
   ${review?.candidate?`<div class="confirmation">复评 ${esc(review.candidate)} · 种子 ${esc((review.seeds||[]).join('、'))} · ${esc(review.evidence)}</div>`:''}
   ${finding?`<div class="finding">${finding}</div>`:''}
   ${status.length?`<strong>${status.map(part=>`<span>${esc(part)}</span>`).join('')}</strong>`:''}
   ${progressNotes(r)}
   ${current?reportMetrics():''}
 </div></div>`;
}
function highlightHypothesis(button){
 const el=button.closest('.tree-round');
 const id=button.getAttribute('aria-pressed')==='true'?null:button.dataset.hypothesis;
 const round=tree.rounds[+el.querySelector('[data-round-toggle]').dataset.roundToggle];
 for(const b of el.querySelectorAll('[data-hypothesis]'))b.setAttribute('aria-pressed',String(b.dataset.hypothesis===id));
 el.querySelectorAll('.tree-arm').forEach((card,j)=>{
   card.classList.toggle('is-linked',!!id&&!!round.arms[j].hypothesis_ids?.includes(id));
 });
 drawTree();
}
function tasks(){
 const parts=tree.rounds.map((r,i)=>{
  const now=r.round===p.round, refs=evidenceLinks(r);
  return `<section class="tree-round${now?' present':''}" data-round="${esc(r.round)}">
    <div class="branch-head"><h3><button data-round-toggle="${i}" aria-expanded="false" title="查看本轮实验矩阵">
    <span class="round-id">${esc(roundTitle(r.round))}${ic('ChevronDown')}</span><span class="tree-need">${esc(r.need)}</span>
    </button></h3>${baselineHistory(r,i)}
    ${r.started_at?`<time datetime="${esc(r.started_at)}">${stamp(r.started_at).slice(5,16)}</time>`:''}</div>
    ${refs?`<div class="evidence-links">研究依据 ${refs}</div>`:''}
    ${roundContext(r)}
    <div class="arm-grid" style="--arms:${Math.min(r.arms.length,4)}">${r.arms.map((a,j)=>armCard(r,a,i,j)).join('')}</div>
    ${roundConclusion(r)}
  </section>`;
 });
 return `<section class="panel" aria-label="实验树"><div id="experimentTree">
 <svg class="tree-lines" aria-hidden="true"></svg>
 <div class="task-root"><span class="root-icon">${ic('Target')}</span><b>任务目标</b><strong>${esc(tree.goal)}</strong></div>
 ${parts.join('')}</div></section>`;
}
function parentCard(i){
 const parent=tree.rounds[i].parent;
 if(!parent)return null;
 return $(`[data-pos="${armPosition(parent.round,parent.variant)}"]`);
}
function drawTree(){
 const root=$('#experimentTree');
 if(!root)return;
 const origin=root.getBoundingClientRect();
 function pos(el){
  const b=el.getBoundingClientRect();
  return {x:b.left-origin.left,y:b.top-origin.top,cx:b.left-origin.left+b.width/2,
    cy:b.top-origin.top+b.height/2,end:b.bottom-origin.top};
 }
 const paths=[], goal=pos($('.root-icon')), lanes=new Map();
 const line=(d,style='')=>paths.push(`<path class="${style}" d="${d}"/>`);
 const rounds=$$('.tree-round');
 rounds.forEach((el,i)=>{
   const head=pos(el.querySelector('.round-id')), source=parentCard(i);
   const key=source||root;
   if(!lanes.has(key))lanes.set(key,[]);
   lanes.get(key).push(head);
   // Lay out each visible row separately as the number of columns changes.
   const groups=new Map();
   for(const button of el.querySelectorAll('.tree-arm')){
     const card=pos(button);
     if(!groups.has(card.y))groups.set(card.y,[]);
     groups.get(card.y).push({...card,linked:button.classList.contains('is-linked')});
   }
   const spine=head.x-9, blocks=el.querySelectorAll('.round-context .context-row');
   const single=!blocks.length&&groups.size===1&&pos(el.querySelector('.branch-head')).end-head.end<5;
   if(!single)line(`M${head.x} ${head.cy+5} H${spine} V${[...groups.keys()].at(-1)-10}`);
   for(const block of blocks){
     const node=pos(block);
     line(`M${spine} ${node.cy} H${node.x}`);
   }
   for(const [y,row] of groups){
     const xEnd=row.at(-1).cx;
     if(single)line(`M${head.cx} ${head.end} V${y-10} H${xEnd}`);
     else line(`M${spine} ${y-10} H${xEnd}`);
     for(const c of row)line(`M${c.cx} ${y-10} V${y}`,c.linked?'linked-line':'');
   }
 });
 // A shared stem links sibling rounds to the same actual parent, even when
 // their start times are far apart. No arrows between consecutive rounds.
 const sources=[...lanes.keys()].filter(k=>k!==root);
 for(const [source,heads] of lanes){
   const fromGoal=source===root;
   const lane=Math.min(13,(heads[0].x-goal.cx-13)/Math.max(1,sources.length));
   const x=fromGoal?goal.cx:goal.cx+lane*(1+sources.indexOf(source));
   const last=heads.at(-1);
   if(fromGoal)line(`M${x} ${pos($('.task-root')).end} V${last.cy-8} q0 8 8 8 H${last.x}`,'trunk');
   else{
     const c=pos(source), grid=pos(source.closest('.arm-grid'));
     const y=grid.end+12;
     // If the source is not on the last grid row, route out via its left gutter.
     const start=c.end>=grid.end-1?`M${c.cx} ${c.end} V${y-6} q0 6 -6 6`:
       `M${c.cx} ${c.end} v5 H${grid.x-5} V${y}`;
     line(`${start} H${x+8} q-8 0 -8 8 V${last.cy-8} q0 8 8 8 H${last.x}`,'trunk');
     paths.push(`<circle cx="${c.cx}" cy="${c.end}" r="3.5"/>`);
   }
   for(const h of heads.slice(0,-1)){
     line(`M${x} ${h.cy} H${h.x}`,'trunk');
     paths.push(`<circle cx="${x}" cy="${h.cy}" r="3"/>`);
   }
 }
 root.querySelector('svg.tree-lines').innerHTML=paths.join('');
}
function roundMatrix(r,i){
 const current=r.round===p.round;
 const entries=current?allArms.map(id=>r.arms.find(a=>a.id===id)||{id,config:p.variants[id],baseline:p.baseline}):r.arms;
 const keys=entries.some(a=>a.change||a.parameter_group)?[]:[...new Set(entries.flatMap(a=>Object.keys(a.config||{})))].filter(k=>k!=='source');
 const headers=['方案','实验类型','对照',...(keys.length?keys.map(esc):['改动']),current?'方案进度':'结果'];
 const rows=entries.map(a=>{
   const j=r.arms.findIndex(other=>other.id===a.id);
   const type=typeLabel(a.experiment_type)||'—';
   const target=j>=0?i+'-'+j:r.parent?.variant===a.id?parentCard(i).dataset.pos:null;
   const name=target?`<button class="link" data-pick-arm="${target}">${esc(a.id)}${ic('ChevronRight')}</button>`:esc(a.id);
   const baseline=a.id===a.baseline?'基线':esc(a.baseline||'—');
   const values=keys.length?keys.map(k=>Object.hasOwn(a.config||{},k)?param(a.config[k]):'—'):[armChange(a)||'—'];
   const result=!current?esc(a.result||effectLabels[a.effect]||'—'):p.variants[a.id].source==='reuse'?'复用':
     progressCell(forArm(a.id),a.id);
   return `<tr><td>${name}</td><td>${type}</td><td>${baseline}</td>${values.map(v=>`<td>${esc(v)}</td>`).join('')}<td>${result}</td></tr>`;
 });
 return `<div class="round-matrix">${table(headers,rows.join(''))}</div>`;
}
function seedJobs(a){
 const filters=[['','全部状态'],['training','训练中'],['queued','排队中'],['evaluating','评测中'],['completed','已完成'],['issue','异常'],['retries','曾补跑']];
 return `<div class="seed-controls"><b>种子任务</b>
 <select id="jobFilter" aria-label="筛选任务状态">${filters.map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select>
 <label class="search">${ic('Search')}<input type="search" aria-label="搜索任务" id="search" placeholder="任务 / 服务器"></label></div>
 <div id="jobs" data-variant="${esc(a.id)}">${jobTable(forArm(a.id))}</div>`;
}
function filterJobs(){
 const panel=$('#jobs'), filter=$('#jobFilter').value, search=$('#search').value.toLowerCase().trim();
 const match={training:active,issue,retries:j=>j.attempt>1}[filter]|| (j=>!filter||j.stage===filter);
 panel.innerHTML=jobTable(forArm(panel.dataset.variant).filter(j=>match(j)&&
  [j.id,j.host,humanHost(j.host)].join(' ').toLowerCase().includes(search)));
}
function evidenceTable(r,a){
 const paired=Object.entries(a.paired_stats||{});
 if(paired.length)return table(['指标','配对差','方向校正收益','标准误','改善种子'],paired.map(([k,row])=>
   `<tr><td>${esc(deltaTitle(r,k))}</td><td>${fmt(a.deltas?.[k])}</td><td>${fmt(row.gain)}</td><td>${fmt(row.se)}</td><td>${num(row.wins)} / ${num(row.n)}</td></tr>`).join(''));
 const deltas=Object.entries(a.deltas||{});
 return deltas.length?`<div class="tree-deltas">${deltas.map(([k,d])=>`<span>${esc(deltaText(r,k,d))}</span>`).join('')}</div>`:'';
}
function armDetail(r,a){
 const errors=Object.entries(a.run_errors||{}).map(([id,msg])=>`<p class="notice">${esc(id)} · ${esc(msg)}</p>`).join('');
 const config=armChange(a);
 const hypotheses=(a.hypothesis_ids||[]).map(id=>
   `<p class="arm-hypothesis"><b>${esc(id)}</b> ${esc(r.hypotheses[id])}</p>`).join('');
 return `${typeLabel(a.experiment_type,true)}
 <p><b>${esc(a.need)}</b>${config?'　'+esc(config):''}</p>
 ${hypotheses}
 <p class="tree-evidence">${esc(a.evidence||a.result||'暂未记录判定依据')}</p>
 ${evidenceTable(r,a)}${r.round===p.round?seedJobs(a):errors}
 ${r.source?`<p class="muted">${esc(r.source)}</p>`:''}`;
}
function closeBranch(restoreFocus=false){
 const btn=$('#experimentTree [aria-expanded=true]');
 if(!btn)return;
 $('#branchDetail').remove();
 btn.setAttribute('aria-expanded','false');
 btn.removeAttribute('aria-controls');
 if(restoreFocus)btn.focus();
 drawTree();
}
function goToArm(btn){
 btn.focus({preventScroll:true});
 openBranch(btn,true);
}
function openBranch(btn,force=false){
 const isRound=btn.hasAttribute('data-round-toggle');
 const [i,j]=isRound?[Number(btn.dataset.roundToggle)]:btn.dataset.pos.split('-').map(Number);
 const r=tree.rounds[i], open=btn.getAttribute('aria-expanded')==='true';
 closeBranch();
 if(open&&!force)return;
 btn.setAttribute('aria-expanded','true');
 btn.setAttribute('aria-controls','branchDetail');
 const a=r.arms[j];
 const title=isRound?`${esc(roundTitle(r.round))} · 实验矩阵`:
    esc(a.id)+(a.baseline&&a.baseline!==a.id?' · 对照 '+esc(a.baseline):'');
 const content=isRound?[r.reason,r.repeat_reason].filter(Boolean).map(t=>`<p>${esc(t)}</p>`).join('')+roundMatrix(r,i):armDetail(r,a);
 btn.closest('.tree-round').querySelector('.round-conclusion').insertAdjacentHTML('beforebegin',`<section id="branchDetail" aria-labelledby="detailTitle">
 <div class="panelTitle"><h3 id="detailTitle">${title}</h3><button data-collapse aria-label="收起明细">${ic('X')}</button></div>
 ${content}</section>`);
 drawTree();
 const panel=$('#branchDetail'), box=panel.getBoundingClientRect();
 if(box.bottom>innerHeight||box.top<0)panel.scrollIntoView({block:box.height>innerHeight?'start':'nearest'});
}
