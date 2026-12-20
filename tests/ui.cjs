// Isolated browser acceptance run. Keep the developer's open demo session intact.
const {chromium}=require('playwright')
const {spawn,spawnSync}=require('node:child_process')
const {createInterface}=require('node:readline')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
;(async()=>{
 const srv=spawn('python3',['-IB','tests/browser_server.py'],{stdio:['pipe','pipe','inherit']})
 const replies=createInterface({input:srv.stdout})[Symbol.asyncIterator]()
 const tmp=fs.mkdtempSync(path.resolve('tests/browser-'))
 const file=path.join(tmp,'desk.py')
 let browser
 try {
  const port=(await replies.next()).value
  const local='http://127.0.0.1:'+port
  browser=await chromium.launch({executablePath:process.env.CHROME,args:['--disable-background-networking','--disable-component-update','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
  const page=await browser.newPage({viewport:{width:1360,height:940},reducedMotion:'reduce'})
  const errors=[], trace=[], checks=[], external=[], posts=[]
  page.on('pageerror',err=>errors.push(String(err)))
  page.on('dialog',dialog=>dialog.accept())
  await page.route('**/*',route=>route.request().url().startsWith(local+'/')?route.continue():(external.push('blocked'),route.abort()))
  page.setDefaultTimeout(4500)
  page.on('request',req=>{if(req.url().includes('/v1/'))posts.push(req.url().split('/v1/')[1])})
  // Intercept copying in this isolated page. Never touch the user's clipboard.
  await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async str=>{window.copied=str}}}))
  await page.goto(local)
  const see=t=>page.getByText(t,{exact:true}).first().waitFor()
  const button=t=>page.getByRole('button',{name:t,exact:true})
  const click=t=>button(t).click()
  const idle=()=>page.waitForSelector('main:not([aria-busy])')
  const snap=async name=>{
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),name)
   if(process.env.SNAP) {
    await page.evaluate(()=>window.scrollTo(0,0))
    await page.screenshot({path:'tests/legacy/evidence/clicks/'+name+'.png',fullPage:false})
   }
  }
  const action=async (btn,endpoint,keyboard=false)=>{
   const res=page.waitForResponse(r=>r.url().endsWith('/api/'+endpoint))
   if(keyboard){ await button(btn).focus(); await page.keyboard.press('Enter') }
   else await click(btn)
   const reply=await res
   const data=await reply.json()
   assert(reply.ok(),JSON.stringify(data.error))
   await idle()
   return data
  }
  const records=async(command='read')=>{
    srv.stdin.write(command+'\n')
    return JSON.parse((await replies.next()).value)
  }
  const state=()=>page.evaluate(async()=> (await fetch('/api/state')).json())
  const scan=async(dir,example)=>{
    const before=(await records()).length, requests=posts.length
    if(!await page.locator('#path').isVisible()) await action('New scan','disable')
    if(dir) await page.fill('#path',dir)
    const data=await action(dir?'Scan':'Scan '+example,'scan',true)
    assert.equal((await records()).length,before)
    assert.equal(posts.length,requests)
    assert.equal(data.trial.mode,'off')
    const q=data.trial.checks
    if(q){
      assert((await page.locator('.tests summary').innerText()).includes(q.rows.length+' offline examples'))
      checks.push({repo:dir?'local folder':example,cases:q.rows.length,expected:q.expected,disagreements:q.disagreements})
      assert.equal(await page.locator('.tests[open]').count(),0)
      if(!q.disagreements) assert.equal(await page.locator('.presets button').count(),3)
    }
    return data
  }
  const choose=async preset=>{
    if(!await page.locator('.presets').isVisible()) await page.getByText('Try another request',{exact:true}).click()
    if(!await button(preset).isVisible()) await page.locator('#advanced summary').click()
    await click(preset)
  }
  const send=async(verb,calls,code=200,comparison=null,keyboard=false)=>{
    const before=(await records()).length, requests=posts.length
    const endpoint=verb==='Turn on'?'local-check':'responses'
    const incoming=page.waitForResponse(r=>r.url().endsWith('/v1/'+endpoint))
    if(keyboard) await button(verb).press('Enter')
    else await click(verb)
    const reply=await incoming
    const body=await reply.text()
    await idle()
    const data=await state(),t=data.trial
    assert.equal(reply.status(),code,body.slice(0,100))
    assert.deepEqual(posts.slice(requests),[endpoint])
    const observed=await records()
    assert.equal(observed.length-before,calls)
    if(calls) assert.equal(observed.at(-1).raw,reply.request().postData())
    if(code===400||code===409){
      assert(t.rejects>0)
      await page.getByText(/Rejected · HTTP/).waitFor()
    }else{
      assert.equal(t.last.route,calls?'upstream':'local')
      assert.equal(t.last.upstream,calls)
      assert.equal(t.last.attempts,calls)
      assert.equal(t.last.comparison,comparison)
      assert.equal(!!t.last.checkOnly,verb==='Turn on')
    }
    const request=reply.request().postDataJSON()
    trace.push({verb,input:request.input,code,comparison,mode:t.mode,pending:t.pending,
      receivedDelta:observed.length-before,totals:t.totals,rejects:t.rejects,localChecks:t.localChecks})
    return data
  }
  // Independent literal examples only. Never execute text read from the page or an import.
  const snippet=async(model,labels,key)=>{
    const expected=['from label_client import LabelClient','','labels = {',
      ...Object.entries(labels).map(([k,v])=>'    "'+k+'": "'+v+'",'),'}',
      'client = LabelClient.connect("'+model+'", labels, port='+port+')',
      'print(client.label("'+key+'"))'].join('\n')
    assert.equal(await page.locator('#snippet').textContent(),expected)
    await click('Copy Python')
    await see('Python copied')
    assert.equal(await page.evaluate(()=>window.copied),expected)
    const before=(await records()).length, t=(await state()).trial
    const result=spawnSync('python3',['-B','-c',expected],{encoding:'utf8',timeout:5000,env:{...process.env,PYTHONPATH:path.resolve('tests')}})
    assert.equal(result.status,0,result.stderr)
    assert.equal(result.stdout.trim(),labels[key])
    assert.equal((await records()).length,before)
    const next=(await state()).trial
    assert.equal(next.totals.local,t.totals.local+1)
    assert.equal(next.localChecks,t.localChecks)
    trace.push({verb:'LabelClient',key,answer:result.stdout.trim(),receivedDelta:0})
  }
  const noEnable=async()=>assert.equal(await button('Turn on').count(),0)
  const compare=()=>send('Compare',1,200,'match',true)
  const enable=()=>send('Turn on',0,200,null,true)
  await see('Your folder')
  await snap('start')
  assert(await button('Scan').evaluate(el=>el.clientHeight<60))
  assert.deepEqual(posts,[])
  for(const phone of [false,true]){
    const prefix=phone?'phone-':''
    const status=phone?'at_counter':'shipped'
    if(phone){
      await page.setViewportSize({width:390,height:844})
      await action('New scan','disable')
      await snap('phone-start')
      assert(await button('Scan').evaluate(el=>el.clientHeight<60))
    }
    const scanned=await scan(null,phone?'Needle Studio':'Parcel Shop')
    assert.equal(scanned.trial.checks.disagreements,0)
    assert.equal(await button(status).getAttribute('aria-pressed'),'true')
    await see('Source')
    await page.locator('.tests summary').click()
    await page.getByText(/No requests sent. With each exact status approved/).waitFor()
    assert.equal(await page.locator('.tests tbody tr').count(),scanned.trial.checks.rows.length)
    await page.locator('.tests summary').click()
    await snap(prefix+'scan')
    await noEnable()
    await compare()
    await see('Exact match')
    await snap(prefix+'match')
    const on=await enable()
    assert.deepEqual(on.trial.enabled,[status])
    assert.deepEqual([on.trial.totals.attempts,on.trial.totals.successes,on.trial.totals.upstream,on.trial.totals.local,on.trial.localChecks],[1,1,1,1,1])
    await see('Local check passed')
    await snap(prefix+'on')
    await page.getByText(/Request & response/).click()
    await page.getByText(/POST \/v1\/local-check/).waitFor()
    await page.getByText(/Request & response/).click()
    if(phone) await snippet('auto',{cutting:'Being made',at_counter:'Ready for pickup',collected:'Picked up'},status)
    else await snippet('gpt-4.1-mini',{processing:'Getting ready',shipped:'On its way',delivered:'Delivered',cancelled:'Cancelled'},status)
    await action('Refresh counts','state')
    assert.match(await page.locator('.counts').innerText(),/2 local answers \(1 check\)/)
    await choose(status)
    await send('Send request',0)
    if(!phone){
      for(const preset of ['Case','returned','Conflict','Model','Ambiguous','processing']){
        await choose(preset)
        await send('Send request',1)
      }
      for(const [name,code] of [['Reject',400],['Invalid',422],['Outage',503],['Timeout',504]]){
        await choose(name)
        await send('Send request',code===400?0:1,code)
        if(code===504) await see('Request timed out')
        if(code===400) await snap('reject')
      }
    }
    await action('Turn off','disable')
    await see('Off')
    await noEnable()
    await send('Send with routing off',1)
    await choose(status)
    await compare()
    await enable()
    await choose(phone?'cutting':'processing')
    const blocked=await send('Turn off and compare',1,200,'mismatch')
    assert.equal(blocked.trial.mode,'off')
    assert.deepEqual(blocked.trial.enabled,[])
    await see('Turn on blocked · Answers differ')
    await see(phone?'Being made':'Getting ready')
    await see(phone?'In the workshop':'Preparing parcel')
    await snap(prefix+'blocked')
    await noEnable()
    await action('Run checks again','examples')
    await choose(status)
    await compare()
    await noEnable()
    await see('Turn on blocked · Answers differ')
    await choose('Timeout')
    await send('Compare',1,504,'not comparable')
    await noEnable()
    await scan(null,phone?'Needle Studio':'Parcel Shop')
    await see('Turn on blocked · Answers differ')
    await noEnable()
  }
  await scan(tmp)
  await see('No Python files read')
  fs.writeFileSync(file,'def add(x): return x+1')
  await scan(tmp)
  await see('No matching call found')
  fs.writeFileSync(file,'def ask(client): return client.responses.create(input="test")')
  await scan(tmp)
  await see('Unsupported pattern')
  const pickup=fs.readFileSync('examples/needle-studio/shop/pickup.py','utf8')
  fs.writeFileSync(file,pickup.replace('Being made','In the workshop'))
  assert.equal((await scan(tmp)).trial.checks.disagreements,1)
  assert.equal(await button('Compare').count(),0)
  await noEnable()
  await snap('phone-failed')
  await page.setViewportSize({width:1360,height:940})
  fs.writeFileSync(file,pickup.replace('cutting','stitching'))
  const custom=await scan(tmp)
  assert.equal(custom.trial.checks,null)
  await noEnable()
  assert.equal(await button('Compare').count(),0)
  await page.fill('#labels',JSON.stringify({stitching:'Being made',at_counter:'Ready for pickup',collected:'Picked up'}))
  assert.equal((await action('Check labels','examples')).trial.checks.disagreements,0)
  assert.equal(await button('Compare').count(),1)
  fs.writeFileSync(file,pickup.replace('auto','gpt-4.1-mini'))
  await scan(tmp)
  await compare()
  // Inject drift precisely between approval and the local-only check.
  await page.route(local+'/v1/local-check',route=>{
    fs.appendFileSync(file,'\n# synthetic change after approval\n')
    return route.continue()
  },{times:1})
  const stopped=await send('Turn on',0,409)
  assert.equal(stopped.trial.mode,'off')
  assert.match(stopped.notice,/Source changed/)
  await noEnable()
  await snap('drift')
  await scan(tmp)
  await compare()
  await enable()
  fs.appendFileSync(file,'\n# synthetic change after a successful local check\n')
  await choose('at_counter')
  const drift=await send('Send request',1)
  assert.equal(drift.trial.mode,'off')
  assert.match(drift.notice,/Source changed/)
  assert.deepEqual(errors,[])
  assert.deepEqual(external,[])
  const blockedConnections=await records('audit')
  assert.deepEqual(blockedConnections,[])
  const received=await records()
  assert.equal(received.length,trace.reduce((sum,t)=>sum+t.receivedDelta,0))
  console.log(JSON.stringify({checks,trace,received,external,blockedConnections},null,2))
  console.error('Browser journey passed:',posts.length,'browser POSTs to /v1,',received.length,'test-server receipts')
 } finally {
  srv.stdin.end()
  if(browser) await browser.close()
  if(fs.existsSync(file)) fs.unlinkSync(file)
  fs.rmdirSync(tmp)
 }
})().catch(e=>{console.error(e);process.exitCode=1})
