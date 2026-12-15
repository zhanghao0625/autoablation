// Optional, self-contained Playwright test. No training, stored runs, or network.
const {chromium}=require('playwright');
const {execFileSync}=require('node:child_process');
const {pathToFileURL}=require('node:url');
const {tmpdir}=require('node:os');
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');

function fixture(complete){
 const baseline='control',seeds=[0,1];
 const metrics=['quality','cost','timing'];
 const plan={
   project:'demo',round:'round03',objective:'Reduce cost <without> losing quality',baseline,
   train_seeds:seeds,training:{iterations:100},
   variants:{control:{source:'train',scale:0},low:{source:'train',scale:0.2},high:{source:'train',scale:0.4}},
   evaluation:{primary:['quality'],checks:['cost'],descriptive:['timing'],
      policy:{quality:{min_gain:0.5},cost:{ceiling:5,tolerance:0}},
      labels:{quality:'Score <A>',cost:'Resource use'},units:{quality:'%',timing:'s'}}
 };
 const jobs=[],groups={},arms=[];
 for(const [i,id] of Object.keys(plan.variants).entries()){
   for(const seed of seeds)jobs.push({
     variant:id,id:id+'-s'+seed,seed,step:complete?100:30,total:100,stage:complete?'completed':'training',
     host:'host-'+seed,gpus:[],outputs:[],attempt:1,
     curve:[{step:0,loss:i},{step:30,loss:i+2,aux:-0.5},{step:100,loss:i+3,aux:0.3}]
   });
   groups[id]={quality:{mean:50+i,sd:2},cost:{mean:i-1,sd:0.1},timing:{mean:0.000001,sd:0}};
   arms.push({id,baseline,config:{scale:plan.variants[id].scale},need:'Measure '+id,
     effect:complete?['neutral','better','mixed'][i]:'pending',evidence:'Paired data',
     ...(complete&&i?{paired_stats:{quality:{gain:i,se:0.5,wins:2,n:2}},deltas:{quality:i}}:{}),
     hypothesis_ids:i?['A']:[],...(i?{experiment_type:'sensitivity',
       parameter_group:{module:'scale',value:plan.variants[id].scale}}:{})});
 }
 // The second control seed starts later and logs at different steps.
 jobs[1].curve=[{step:15,loss:1},{step:45,loss:3},{step:100,loss:3}];
 const decision=complete?{before:baseline,after:'low',origin_round:plan.round,reason:'Passed limits',
    confirmation:{seeds:[3,4],candidate:'low',evidence:'Held-out gain'}}:null;
 const tree={goal:plan.objective,spec:{directions:{quality:'max',cost:'min'}},rounds:[
   {round:'round01',need:'Initial test',arms:[{id:baseline,baseline:'original',effect:'better',need:'Measure change',
    deltas:{quality:1}}]},
   {round:'round02',need:'Test dependency',parent:{round:'round01',variant:baseline},
    metric_display:{labels:{timing:'Duration <B>'},units:{timing:'ms'}},
    arms:[{id:'high',baseline,need:'Isolate effect',effect:'worse',experiment_type:'ablation',
      deltas:{timing:2},paired_stats:{timing:{gain:-2,se:0.5,wins:0,n:2}}}]},
   {round:plan.round,need:'Select range',parent:{round:'round01',variant:baseline},
    evidence_from:[{round:'round02',variant:'high'}],user_goals:[{text:'Limit cost',status:'pending'}],
    hypotheses:{A:'Scale affects cost'},arms,decision,progress_note:'Latest note'}
 ]};
 return {plan,tree,state:{jobs,complete,verified:complete,trained:complete?jobs.length:0,
   evaluated:complete?jobs.length:0,generated_at:'2026-01-02T03:04:05Z',decision},
   summary:{complete,metrics,groups:complete?groups:{},contrasts:complete?[{metrics:groups.low,label:'low − control'}]:[],
     errors:complete?[]:['缺少 low-s0']},
   journal:'## 2026-01-02T03:04:05Z\nPrevious note\n## 2026-01-02T04:04:05Z\nLatest note',report:'Test report'};
}

function render(dir,payload){
 const html=execFileSync('python3',['-B','-c',
   'import json,sys; from src.publish import render; print(render(json.load(sys.stdin)))'],
   {cwd:path.resolve(__dirname,'..'),input:JSON.stringify(payload)});
 const file=path.join(dir,'index.html');
 fs.writeFileSync(file,html);
 return pathToFileURL(file).href;
}

async function verify(browser,dir,complete){
 const payload=fixture(complete);
 const errors=[];
 const page=await browser.newPage({viewport:{width:1420,height:970}});
 page.setDefaultTimeout(3500);
 page.on('pageerror',e=>errors.push(e.message));
 page.on('console',e=>{if(e.type()==='error')errors.push(e.text())});
 page.on('request',r=>{if(r.url().startsWith('http'))errors.push(r.url())});
 await page.goto(render(dir,payload));
 const el=q=>page.locator(q),tab=i=>el('nav button').nth(i).click();
 const fits=async label=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),
   page.viewportSize().width+' overflow '+label);
 assert.deepEqual(await el('nav button').allTextContents(),['实验总览','任务明细','评测对比']);
 assert.equal(await el('.goalHead p').innerText(),payload.plan.objective);
 assert.deepEqual(await el('.goalItem span').allInnerTexts(),['Score <A> (%)','Resource use','timing (s)']);
 assert.deepEqual(await el('.goalItem strong').allInnerTexts(),['主指标 · 提高','约束指标 · 降低','仅记录']);
 assert.match(await el('.goalItem').first().innerText(),/最小改善 0.5 个百分点/);
 assert.match(await el('.goalItem').nth(1).innerText(),/允许退化 0/);
 if(complete){
   assert.match(await el('.metrics').innerText(),/本轮评测\s+已核验/);
   await el('#goalArm').selectOption('high');
   assert.equal(await el('.newValue b').first().innerText(),'52');
 }else assert.equal(await el('#goalArm').count(),0);
 await el('[data-round-report]').click();
 const roundReport=el('#round-report');
 assert(await roundReport.isVisible());
 assert.equal(await roundReport.evaluate(node=>node.closest('.tree-round').dataset.round),'round03');
 if(complete){
   assert.match(await roundReport.locator('.report-metrics').innerText(),/control · 基线/);
   assert.deepEqual(await roundReport.locator('.report-metrics tbody th small').allTextContents(),['主指标','约束指标']);
   assert.equal(await roundReport.locator('.report-metrics tbody tr').first().locator('td').last().innerText(),'52 ± 2');
   await roundReport.locator('button[data-page="2"]').click();
   assert(await el('#ranks').isVisible());
 }else assert.equal(await roundReport.locator('.report-metrics, .report-errors').count(),0);
 await tab(0);
 assert.deepEqual(await el('#metric option').allTextContents(),['loss','aux']);
 assert.deepEqual(await page.evaluate(()=>curveFor('control','loss').slice(0,2)),[[15,1],[30,2]]);
 await el('#chart').hover({position:{x:300,y:100}});
 assert(await el('.tip').isVisible());
 await el('#metric').selectOption('aux');
 const lines=await el('.legend button').all();
 for(const item of lines)await item.click();
 assert(await el('#chart .empty').isVisible());
 for(const item of lines)await item.click();
 assert(await el('#chart svg').isVisible());

 const tree=el('#experimentTree'),rounds=tree.locator('.tree-round'),current=rounds.last();
 const detail=tree.locator('#branchDetail');
 const selected=tree.locator('.tree-arm[aria-expanded=true]');
 const checkSelected=async(round,id)=>{
   assert.equal(await selected.evaluate(b=>b.closest('.tree-round').dataset.round),round);
   assert.equal(await selected.getAttribute('data-arm-id'),id);
   assert(await detail.isVisible());
   await detail.locator('[data-collapse]').click();
 };
 await el('.current-baseline').click();
 await checkSelected(complete?'round03':'round01',complete?'low':'control');
 assert.equal(await rounds.count(),3);
 assert.deepEqual(await tree.locator('.round-baseline').allTextContents(),['基线 original','基线 original→control','基线 control']);
 assert.equal(await rounds.first().locator('.arm-result').innerText(),'quality +1');
 assert.equal(await rounds.nth(1).locator('.arm-result').innerText(),'Duration <B> (ms) +2');
 await current.locator('.evidence-links button').click();
 assert.equal(await detail.locator('tbody td').first().innerText(),'Duration <B> (ms)');
 await checkSelected('round02','high');
 await current.locator('.from-arm').click();
 assert.equal(await detail.locator('.tree-deltas').innerText(),'quality +1');
 await checkSelected('round01','control');
 assert.deepEqual(await current.locator('.context-row > b').allInnerTexts(),['新增目标','研究假设','实验结论']);
 const fills=await current.locator('.context-row').evaluateAll(nodes=>nodes.map(el=>getComputedStyle(el).backgroundColor));
 assert.equal(new Set(fills).size,3);
 assert.equal(await current.locator('.tree-goal').getAttribute('data-status'),'pending');
 assert.equal(await rounds.nth(1).locator('.experiment-type').innerText(),'消融实验');
 assert.deepEqual(await current.locator('.experiment-type').allInnerTexts(),['参数实验','参数实验']);
 assert.deepEqual((await current.locator('.arm-change').allInnerTexts()).slice(1),['scale = 0.2','scale = 0.4']);
 const hypothesis=current.locator('[data-hypothesis]');
 await hypothesis.click();
 assert.equal(await tree.locator('.tree-arm.is-linked').count(),2);
 await hypothesis.click();
 assert.equal(await tree.locator('.tree-arm.is-linked').count(),0);
 if(complete){
   assert.equal(await current.locator('.arm-result').last().innerText(),'Score <A> (百分点) +2');
   assert.equal(await current.locator('.decision').innerText(),'基线 control → low');
   assert.equal(await current.locator('.decision-reason').innerText(),'Passed limits');
   assert.match(await current.locator('.confirmation').innerText(),/3、4.*Held-out gain/);
 }else assert.equal(await current.locator('.arm-meter').count(),3);
 assert.match(await current.locator('.round-conclusion').innerText(),/Latest note/);
 await current.locator('.progress-history summary').click();
 assert.match(await current.locator('.round-conclusion').innerText(),/Previous note/);

 await current.locator('[data-round-toggle]').click();
 assert(await detail.locator('.round-matrix').isVisible());
 await detail.locator('button[data-pick-arm]').last().click();
 assert.equal(await selected.getAttribute('data-arm-id'),'high');
 if(complete)assert.match(await detail.innerText(),/2 \/ 2/);
 await detail.locator('#jobFilter').selectOption('retries');
 assert.equal(await detail.locator('[data-job]').count(),0);
 await detail.locator('#jobFilter').selectOption('');
 await detail.locator('#search').fill('high-s0');
 await detail.locator('[data-job]').click();
 assert.match(await el('#details h2').innerText(),/high-s0/);
 await page.keyboard.press('Escape');
 await detail.locator('[data-collapse]').click();

 for(const width of [1420,960,768,390,320]){
   await page.setViewportSize({width,height:850});
   await tab(0);
   await fits('goals');
   await tab(1);
   assert(await rounds.evaluateAll(nodes=>nodes.every((el,i)=>{
     const panel=el.closest('.panel'),bounds=panel.getBoundingClientRect(),row=el.getBoundingClientRect();
     return getComputedStyle(el).backgroundColor===(i%2?'rgb(241, 242, 244)':'rgb(255, 255, 255)')&&
       Math.abs(row.left-bounds.left-parseFloat(getComputedStyle(panel).borderLeftWidth))<0.5&&
       Math.abs(bounds.right-row.right-parseFloat(getComputedStyle(panel).borderRightWidth))<0.5;
   })));
   assert.equal(await tree.locator('.tree-lines .trunk').count(),3);
   await current.locator('.tree-arm').last().click();
   await fits('tree');
   await checkSelected('round03','high');
   await tab(2);
   await el('#comparison').selectOption('cost');
   assert.equal(await el('.rank').count(),complete?3:0);
   await fits('results');
 }
 for(let idx=0;idx<3;idx++){
   await el('.download > summary').click();
   const [file]=await Promise.all([page.waitForEvent('download'),el('[data-save]').nth(idx).click()]);
   const content=fs.readFileSync(await file.path(),'utf8');
   if(idx===0)assert(content.includes('experiment_type'));
   if(idx===1)assert.deepEqual(JSON.parse(content),payload.state);
   if(idx===2)assert.equal(content,payload.report);
 }
 if(complete){
   payload.state.next_check='2026-01-02T06:10:00Z';
   await page.goto(render(dir,payload));
   assert.match(await el('.metrics').innerText(),/下次唤醒/);
   assert(await el('#timer').isVisible());
   delete payload.state.next_check;
   // Validation errors take precedence over stale completion flags and decisions.
   payload.state.validation_error='复评失败 <exit 9>';
   payload.summary.errors=['缺少配对试次 <17>'];
   payload.tree.rounds.at(-1).progress_summary='训练完成 6/6　评测齐全 6/6　结果已核验';
   await page.goto(render(dir,payload));
   assert.equal(await el('#heading .tag').innerText(),'待核实');
   assert.equal(await el('.current-baseline b').innerText(),'control');
   assert.doesNotMatch(await el('.metrics').innerText(),/已结束|评测已核验/);
   for(const idx of [0,1,2]){
     await tab(idx);
     assert.equal(await el('#view > .notice').innerText(),payload.state.validation_error);
     await fits('validation error');
     if(idx===1){
       assert.match(await current.locator('.round-conclusion').innerText(),/核验异常/);
       assert.doesNotMatch(await current.innerText(),/结果已核验|基线 control → low/);
       assert.equal(await current.locator('.report-metrics').count(),0);
       assert.equal(await current.locator('.report-errors li').innerText(),'缺少配对试次 <17>');
     }
     if(idx===0)assert.equal(await el('#goalArm').count(),0);
     if(idx===2){
       assert.equal(await el('.rank').count(),0);
       assert.doesNotMatch(await el('#view').innerText(),/同种子配对差/);
     }
   }
 }
 payload.state.waiting_for_resources=true;
 if(complete){
   payload.state.validation_error='独立复评等待 GPU 资源';
 }else{
   for(const job of payload.state.jobs)Object.assign(job,{stage:'queued',waiting_for_resources:true});
 }
 await page.goto(render(dir,payload));
 assert.equal(await el('#heading .tag').innerText(),'等待资源');
 assert.match(await el('#view > .notice').innerText(),/使用原计划和原输出目录接续/);
 await tab(1);
 assert.match(await current.locator('.round-conclusion').innerText(),/等待资源/);
 assert.doesNotMatch(await current.innerText(),/结果已核验|核验异常/);
 if(!complete){
   assert.equal(await current.locator('.verdict').last().innerText(),'等待资源');
   await current.locator('.tree-arm').last().click();
   assert.equal(await detail.locator('[data-job] .tag').first().innerText(),'等待资源');
 }
 await page.close();
 assert.deepEqual(errors,[]);
}

async function verifyMeasurementTab(browser,dir){
 const payload=fixture(false);
 payload.measurement={
   objective:'Pilot objective',baseline:'control',seeds:[0,1],
   groups:{primary:['quality'],checks:['cost'],descriptive:[]},
   labels:{quality:'Score <A>'},units:{quality:'%'},
   metrics:{quality:{by_seed:{0:49,1:51},mean:50,sd:Math.SQRT2}},
   supplement:'pilot/details.html',verified:true
 };
 const page=await browser.newPage({viewport:{width:390,height:850}});
 page.setDefaultTimeout(3500);
 try{
   const url=render(dir,payload);
   await page.goto(url+'#measurements');
   assert.equal(await page.locator('nav .active').innerText(),'基线测量');
   assert.match(await page.locator('#measurements tbody').innerText(),/Score <A>/);
   assert.equal(await page.locator('#watch a').getAttribute('href'),'pilot/details.html');
   await page.getByRole('button',{name:'任务明细',exact:true}).click();
   assert.equal(page.url(),url);
   assert(await page.locator('#experimentTree').isVisible());
   await page.getByRole('button',{name:'基线测量',exact:true}).click();
   assert.equal(page.url(),url+'#measurements');
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 }finally{await page.close()}
}
(async()=>{
 const browser=await chromium.launch({headless:true});
 const dir=fs.mkdtempSync(path.join(tmpdir(),'aa-ui-'));
 try{
   for(const complete of [false,true])await verify(browser,dir,complete);
   await verifyMeasurementTab(browser,dir);
   console.log('Dashboard verified · running and complete at 5 widths · validation, resource waits and baseline tab');
 }finally{
   await browser.close();
   fs.rmSync(dir,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e);process.exitCode=1});
