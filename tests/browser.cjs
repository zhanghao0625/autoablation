// Optional browser integration test. Run from the repo root after generating the example pages.
const {chromium}=require('playwright');
const {pathToFileURL}=require('url');
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const output=path.resolve('results/qa');
fs.mkdirSync(output,{recursive:true});
(async()=>{
 const browser=await chromium.launch({headless:true});
 try{
 const errors=[];
 for(const name of process.argv.length>2?process.argv.slice(2):['mini','round18']){
  const page=await browser.newPage({viewport:{width:1420,height:970}});
  page.setDefaultTimeout(4500);
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',e=>{if(e.type()==='error')errors.push(e.text())});
  page.on('request',r=>{if(r.url().startsWith('http')) errors.push('Unexpected network request '+r.url())});
  await page.goto(pathToFileURL(path.resolve('results',name,'index.html')).href);
  const screen=async label=>page.screenshot({path:path.join(output,name+'-'+label+'.png'),fullPage:true});
  const tab=async i=>page.locator('nav button').nth(i).click();
  const fits=async label=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),
    name+' overflow '+page.viewportSize().width+' '+label);
  const shot=await page.locator('#data').textContent().then(JSON.parse);
  const tasks=shot.state.jobs;
  const chart=page.locator('#chart');
  const tabs=['实验总览','任务明细','评测对比'];
  const checkOverview=async()=>{
    assert.equal(await page.locator('#view .research, #view .progress-history').count(),0);
    assert.doesNotMatch(await page.locator('#view').textContent(),/研究记录|后续安排|运行动态/);
    assert(await page.locator('#view .metrics').getByText('下次唤醒',{exact:true}).isVisible());
    assert(await page.locator('#view > section:last-child #chart').isVisible());
  };
  assert.deepEqual(await page.locator('nav button').allTextContents(),tabs);
  await checkOverview();
  await screen('desktop');
  assert.equal(await page.locator('footer, .runNote, #footdate').count(),0);
  assert.doesNotMatch(await page.locator('main').innerText(),/短训通过|尾部评测估时|重新生成后更新|离线快照|采集于/);
  assert(await page.evaluate(()=>document.querySelector('.goals').getBoundingClientRect().bottom <
    document.querySelector('.metrics').getBoundingClientRect().top));
  assert((await page.locator('.goals').innerText()).includes(shot.plan.objective));
  const checkGoals=async()=>{
    const keys=['primary','checks','descriptive'].flatMap(k=>shot.plan.evaluation[k]||[]);
    const displayed=await page.locator('.goalItem:visible').evaluateAll(items=>items.map(item=>item.dataset.key));
    assert.deepEqual(displayed.sort(),keys.sort());
    assert.equal(await page.locator('#moreGoals').count(),0);
  };
  await checkGoals();
  if(name==='round18'){
    assert.equal(await page.locator('.goalItem:visible').count(),10);
    assert((await page.locator('[data-key="success_pct"]').innerText()).includes('≥ 99%'));
    assert((await page.locator('[data-key="stable_s_p50"]').innerText()).includes('仅记录'));
  }
  if(name==='mini'){
    await page.selectOption('#goalArm','both');
    await checkGoals();
    assert((await page.locator('[data-key="rmse"] .newValue').innerText()).includes('0.0038'));
  }
  await page.locator('.goals [data-page="2"]').click();
  assert(await page.locator('#comparison').isVisible());
  await tab(0);
  assert.equal(await page.locator('nav .active').count(),1);
  await page.locator('.legend button').first().click();
  assert.equal(await page.locator('.legend button.off').count(),1);
  await page.locator('.legend button').first().click();
  if(name==='round18')await page.selectOption('#metric','wm_loss');
  await chart.hover({position:{x:140,y:100}});
  assert(await page.locator('.tip').isVisible());
  const legend=await page.locator('.legend button').all();
  for(const item of legend)await item.click();
  assert(await chart.locator('.empty').isVisible());
  await chart.hover();
  await page.locator('h1').hover();
  for(const item of legend)await item.click();
  assert(await chart.locator('svg').isVisible());
  assert.equal(await page.locator('#view .timeline, #view .variants, #view table').count(),0);
  assert.deepEqual(await page.locator('#view > section h2').allTextContents(),['研究目标','训练曲线']);
  await tab(1);
  assert.equal(await page.locator('#view .timeline').count(),0);
  assert.equal(await page.locator('[data-mode]').count(),0);
  const tree=page.locator('#experimentTree');
  const detail=page.locator('#branchDetail');
  const branch=id=>tree.locator('.tree-arm[data-arm-id="'+id+'"]');
  const rounds=tree.locator('.tree-round[data-round]');
  const expectedRounds=name==='round18'?['round16','round17','round18']:[shot.plan.round];
  assert(await tree.isVisible());
  assert.deepEqual(await rounds.evaluateAll(nodes=>nodes.map(el=>el.dataset.round)),expectedRounds);
  const needs=await rounds.evaluateAll(nodes=>nodes.map(round=>{
   const need=[...round.querySelectorAll('.tree-need')].find(el=>!el.closest('.tree-arm')&&el.closest('.tree-round')===round);
   return need?.innerText.trim();
  }));
  assert(needs.every(Boolean),'Each round needs an improvement objective');
  assert.equal(new Set(needs).size,expectedRounds.length);
  for(const arm of await tree.locator('.tree-arm').all()){
    assert(await arm.isVisible());
    assert((await arm.locator('.tree-need').innerText()).trim());
    assert.match(await arm.getAttribute('data-effect'),/^(better|worse|mixed|pending|neutral)$/);
  }
  await fits('tree');
  await screen('tree');
  const checkRoundLayout=async(round,expanded=false)=>{
    const id=await round.getAttribute('data-round');
    const r=shot.tree.rounds.find(r=>r.round===id);
    const expected=[r.user_goals?.length&&'新增目标',Object.keys(r.hypotheses||{}).length&&'研究假设',
      'arm-grid',expanded&&'branchDetail','实验结论'].filter(Boolean);
    const blocks=await round.locator('.context-row:visible, .arm-grid:visible, #branchDetail:visible').evaluateAll(nodes=>nodes.map(el=>{
      const {top,bottom,left,right}=el.getBoundingClientRect();
      const title=el.querySelector(':scope > b')?.innerText;
      return {name:el.id|| (el.classList.contains('arm-grid')?'arm-grid':title),
        fill:el.classList.contains('context-row')?getComputedStyle(el).backgroundColor:null,
        top,bottom,left,right};
    }));
    assert.deepEqual(blocks.map(b=>b.name),expected,id+' round order and headings');
    assert(blocks.every((b,j)=>j===0||blocks[j-1].bottom<=b.top),id+' vertical layout');
    const grid=blocks.find(b=>b.name==='arm-grid');
    assert(blocks.every(b=>b.left>=grid.left-1&&b.right<=grid.right+1),id+' round width');
    const colors=blocks.map(b=>b.fill).filter(Boolean);
    assert.equal(new Set(colors).size,colors.length,id+' distinct context colors');
    for(const [selector,label] of [['user-goals','新增目标'],['research-hypotheses','研究假设']]){
      if(!expected.includes(label))continue;
      const row=round.locator('.context-row.'+selector);
      assert.equal(await row.locator(':scope > b').innerText(),label);
      const [red,green,blue]=blocks.find(b=>b.name===label).fill.match(/\d+/g).map(Number);
      assert(blue>Math.max(red,green)&&(selector==='user-goals'?red>green:green>red),id+' '+label+' color');
    }
  };
  const checkProgress=async()=>{
    for(const round of await rounds.all())await checkRoundLayout(round);
    const entries=shot.journal.trim().split(/(?=^## \d{4}-\d\d-\d\dT)/m).map(s=>s.trim()).filter(Boolean);
    const needsHistory=entries.length>1||!shot.state.complete;
    const active=rounds.nth(shot.tree.rounds.findIndex(r=>r.round===shot.plan.round));
    const progress=active.locator('.round-conclusion');
    const history=progress.locator('details.progress-history');
    assert.equal(await tree.locator('details.progress-history').count(),Number(needsHistory));
    assert.equal(await history.count(),Number(needsHistory));
    const latest=shot.tree.rounds.find(r=>r.round===shot.plan.round).progress_note;
    if(latest){
      const note=progress.locator('.progress-note:visible');
      assert.equal(await note.count(),1);
      assert((await note.textContent()).includes(latest));
      if(needsHistory)assert((await note.boundingBox()).y<(await history.boundingBox()).y);
    }
    const toggle=history.locator('summary');
    if(needsHistory){
      assert.equal(await history.evaluate(el=>el.open),false);
      await toggle.click();
      assert.equal(await history.evaluate(el=>el.open),true);
      await fits('progress history');
      if(!shot.state.complete)assert((await history.innerText()).includes('后续安排'));
    }
    const content=await progress.innerText();
    const stamps=await progress.locator('time[datetime]:visible').evaluateAll(times=>times.map(el=>el.dateTime));
    for(const line of shot.journal.trim().split(/\r?\n/).filter(Boolean)){
      if(/^## \d{4}-\d\d-\d\dT/.test(line))assert(stamps.includes(line.slice(3)),line);
      else assert(content.includes(line.trim()),line);
    }
    if(needsHistory){
      await toggle.click();
      assert.equal(await history.evaluate(el=>el.open),false);
      if(latest)assert(await progress.locator('.progress-note:visible').isVisible());
    }
  };
  await checkProgress();
  const checkArmHypotheses=async id=>{
    const roundId=await detail.evaluate(el=>el.closest('.tree-round').dataset.round);
    const round=shot.tree.rounds.find(item=>item.round===roundId);
    await checkRoundLayout(rounds.nth(shot.tree.rounds.indexOf(round)),true);
    const arm=round.arms.find(item=>item.id===id);
    const ids=arm.hypothesis_ids||[];
    const entries=await detail.locator('.arm-hypothesis:visible').allInnerTexts();
    assert.equal(entries.length,ids.length,roundId+' '+id+' hypothesis count');
    for(const key of ids){
      const body=round.hypotheses[key];
      assert(body&&entries.some(text=>text.includes(key)&&text.includes(body)),roundId+' '+id+' '+key);
    }
  };
  for(const [i,r] of shot.tree.rounds.entries()){
    const round=rounds.nth(i);
    assert.equal(await round.getAttribute('data-round'),r.round);
    const goals=r.user_goals||[];
    const displayed=round.locator('.tree-goal:visible');
    assert.equal(await displayed.count(),goals.length,r.round+' user goals');
    for(const [j,goal] of goals.entries()){
      const el=displayed.nth(j);
      assert((await el.innerText()).includes(goal.text),r.round+' '+goal.text);
      const status=await el.getAttribute('data-status');
      assert.match(status,/^(active|pending)$/);
      if(goal.status)assert.equal(status,goal.status);
    }
    const hypotheses=r.hypotheses||{};
    const progress=round.locator('.context-row.round-conclusion');
    assert.equal(await progress.count(),1,r.round+' conclusion block');
    assert(await progress.isVisible());
    assert.equal(await progress.locator(':scope > b').innerText(),'实验结论');
    const text=await progress.innerText();
    if(r.round===shot.plan.round){
      assert(text.includes(`训练完成 ${shot.state.trained}/${tasks.length}`),r.round+' trained count');
      assert(text.includes(`评测齐全 ${shot.state.evaluated}/${tasks.length}`),r.round+' evaluated count');
      const finding=progress.locator('.finding');
      if(!shot.state.complete||!shot.state.verified){
        assert.deepEqual(await finding.allTextContents(),r.progress_note?[]:['暂未得出结论']);
      }else if(!r.progress_note){
        const summary=await finding.innerText();
        for(const arm of r.arms.filter(a=>a.id!==shot.plan.baseline&&a.evidence&&a.effect!=='pending')){
          assert(summary.includes(arm.id)&&summary.includes(arm.evidence),arm.id+' verified outcome');
        }
      }
    }else if(r.progress_note){
      assert(text.includes(r.progress_note),r.round+' historical progress');
    }
    const buttons=round.locator('button[data-hypothesis]');
    const keys=await buttons.evaluateAll(nodes=>nodes.map(el=>el.dataset.hypothesis));
    assert.deepEqual([...keys].sort(),Object.keys(hypotheses).sort(),r.round+' hypotheses');
    for(const [j,key] of keys.entries()){
      const button=buttons.nth(j);
      assert(await button.isVisible());
      assert((await button.innerText()).includes(hypotheses[key]),r.round+' '+key);
      assert.equal(await button.getAttribute('aria-pressed'),'false');
      await button.click();
      assert.equal(await button.getAttribute('aria-pressed'),'true');
      const expected=r.arms.filter(a=>a.hypothesis_ids?.includes(key)).map(a=>a.id);
      const linked=await round.locator('.tree-arm.is-linked').evaluateAll(nodes=>nodes.map(el=>el.dataset.armId));
      assert.deepEqual(linked.sort(),expected.sort(),r.round+' '+key+' linked arms');
      assert.equal(await tree.locator('.tree-arm.is-linked').count(),expected.length,'Highlight stays inside its round');
      assert.equal(await tree.locator('button[data-hypothesis][aria-pressed="true"]').count(),1);
      if(name==='round18'&&r.round==='round18'&&key==='H1')await screen('tree-h1');
      await button.click();
      assert.equal(await button.getAttribute('aria-pressed'),'false');
      assert.equal(await tree.locator('.tree-arm.is-linked').count(),0);
    }
  }
  const roundToggle=round=>round.locator('[data-round-toggle]');
  const openMatrix=async round=>{
    const button=roundToggle(round);
    assert.equal(await button.getAttribute('aria-expanded'),'false');
    await button.click();
    assert.equal(await button.getAttribute('aria-expanded'),'true');
    assert.equal(await detail.count(),1);
    const matrix=round.locator('#branchDetail .round-matrix');
    assert(await matrix.isVisible());
    await checkRoundLayout(round,true);
    await fits('matrix '+await round.getAttribute('data-round'));
    return matrix;
  };
  for(const round of await rounds.all()){
    const id=await round.getAttribute('data-round');
    const current=id===shot.plan.round;
    const matrix=await openMatrix(round);
    const arms=await round.locator('.tree-arm').evaluateAll(items=>items.map(el=>el.dataset.armId));
    const expected=current?Object.keys(shot.plan.variants):arms;
    if(!current)assert.equal(expected.length,4);
    const first=matrix.locator('tbody tr td:first-child');
    const ids=(await first.allInnerTexts()).map(text=>text.trim());
    assert.deepEqual([...ids].sort(),[...expected].sort());
    const columns=(await matrix.locator('thead th').allInnerTexts()).map(text=>text.trim());
    if(current){
      assert(columns.includes('方案进度'));
      await screen('round-matrix');
    }
    if(id==='round16')assert(columns.some(text=>text.includes('全身载荷代价')));
    if(id==='round17')assert(columns.some(text=>text.includes('低支撑参考混合比例')));
    const button=roundToggle(round);
    await button.click();
    assert.equal(await button.getAttribute('aria-expanded'),'false');
    assert.equal(await detail.count(),0);
    await openMatrix(round);
    const chosen=arms[0];
    await first.nth(ids.indexOf(chosen)).locator('button[data-pick-arm]').click();
    assert.equal(await button.getAttribute('aria-expanded'),'false');
    assert.equal(await detail.count(),1);
    assert.equal(await matrix.count(),0);
    assert.equal(await round.locator('.tree-arm[aria-expanded="true"]').getAttribute('data-arm-id'),chosen);
    assert((await detail.locator('h3').first().innerText()).includes(chosen));
    await checkArmHypotheses(chosen);
    await detail.locator('[data-collapse]').click();
  }
  if(name==='round18'){
    assert.equal(await tree.locator('svg.tree-lines .trunk').count(),3);
    for(const link of await tree.locator('.from-arm').all()){
      await link.click();
      assert.equal(await branch('16d').getAttribute('aria-expanded'),'true');
      assert((await detail.locator('h3').first().innerText()).includes('16d'));
      await detail.locator('[data-collapse]').click();
      assert.equal(await detail.count(),0);
    }
    assert.equal(await branch('16d').getAttribute('data-effect'),'better');
    assert.equal(await branch('17a').getAttribute('data-effect'),'worse');
    for(const id of ['16a','16b','16c','16d','17a','17b','17c','17d']){
      await branch(id).click();
      assert.equal(await detail.count(),1);
      assert(await detail.isVisible());
      await checkArmHypotheses(id);
      assert((await detail.locator('.tree-evidence').first().innerText()).trim());
      assert.equal(await detail.locator('tr.open').count(),0);
      assert(await detail.locator('table tbody tr').count()>0);
      await fits('historical arm '+id);
    }
  }
  if(name==='mini')assert.equal(await branch('both').getAttribute('data-effect'),'better');
  for(const id of new Set(tasks.map(t=>t.variant))){
    const arm=branch(id);
    if(name==='round18'&&!shot.state.complete)assert.equal(await arm.getAttribute('data-effect'),'pending');
    await arm.click();
    assert.equal(await detail.count(),1);
    assert(await detail.isVisible());
    await checkArmHypotheses(id);
    const tasksForArm=tasks.filter(t=>t.variant===id);
    const rows=detail.locator('#jobs tr.open[data-job]');
    const ids=await rows.evaluateAll(nodes=>nodes.map(el=>el.dataset.job));
    assert.deepEqual(ids.sort(),tasksForArm.map(t=>t.id).sort());
    await detail.locator('#jobFilter').selectOption('retries');
    assert.equal(await rows.count(),tasksForArm.filter(t=>t.attempt>1).length);
    await detail.locator('#jobFilter').selectOption('');
    assert.equal(await rows.count(),tasksForArm.length);
    const search=detail.locator('#search');
    await search.fill(tasksForArm[0].id);
    assert.equal(await rows.count(),1);
    assert.equal(await rows.first().getAttribute('data-job'),tasksForArm[0].id);
    await rows.first().click();
    assert(await page.locator('#details').isVisible());
    assert((await page.locator('#details h2').innerText()).includes(await rows.first().getAttribute('data-job')));
    await page.keyboard.press('Escape');
    await search.fill('');
    assert.equal(await rows.count(),tasksForArm.length);
    await fits('current arm '+id);
  }
  await tab(2);
  await screen('results');
  await page.selectOption('#comparison',{index:1});
  assert((await page.locator('.rank').count())>0);
  await tab(0);
  for(let idx=0;idx<3;idx++){
   await page.locator('.download > summary').click();
   const [file]=await Promise.all([page.waitForEvent('download'),page.locator('[data-save]').nth(idx).click()]);
   const text=fs.readFileSync(await file.path(),'utf8');
   assert(text.length>80);
   if(idx===1){
    const exported=JSON.parse(text);
    assert.equal(exported.jobs.length,tasks.length);
    assert.deepEqual(exported.events,shot.state.events);
   }
  }
  for(const w of [390,320,768,960]){
   await page.setViewportSize({width:w,height:850});
   for(let i=0;i<tabs.length;i++){
    await tab(i);
    await fits('tab '+i);
    if(i===1){
     assert(await tree.isVisible());
     await fits('tree');
     if(w===390)await screen('tree-mobile');
     await checkProgress();
     assert(await tree.locator('[data-hypothesis] b').evaluateAll(labels=>
       labels.every(el=>el.clientHeight<=parseFloat(getComputedStyle(el).lineHeight)+4)));
     for(const round of await rounds.all()){
      await openMatrix(round);
      await round.locator('.tree-arm').first().click();
      assert.equal(await detail.count(),1);
      assert(await round.locator('#branchDetail').isVisible());
      await checkRoundLayout(round,true);
      assert.equal(await detail.locator('.round-matrix').count(),0);
      await fits('tree detail '+await round.getAttribute('data-round'));
     }
    }
    if(!i && w===390)await screen('mobile');
    if(!i){
     await checkGoals();
     await checkOverview();
    }
   }
  }
  console.log(name,'tabs, tree, chart, filters, modal, downloads, 5 widths OK');
  await page.close();
 }
 assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
