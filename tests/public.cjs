// Exercise the public UI over an intercepted HTTPS origin. No external hosts or billable calls.
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const {spawn} = require('node:child_process')
const {createInterface} = require('node:readline')
const http = require('node:http')
const host = 'tier-zero-public-abc-test.a.run.app'
const origin = 'https://'+host

function local(port,path,method,headers,body){
  return new Promise((resolve,reject)=>{
    const request=http.request({hostname:'127.0.0.1',port,path,method,headers:{...headers,host}},res=>{
      const pieces=[]
      res.on('data',data=>pieces.push(data))
      res.on('end',()=>{
        const headers={...res.headers}
        if(headers['set-cookie']) headers['set-cookie']=headers['set-cookie'][0]
        delete headers.connection
        resolve({status:res.statusCode,headers,body:Buffer.concat(pieces)})
      })
    })
    request.on('error',reject)
    request.end(body)
  })
}

async function journey(browser,port,mobile){
  const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1350,height:820},
    reducedMotion:mobile?'reduce':'no-preference'})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(10000)
  await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.copied=t}}}))
  await page.route('**/*',async route=>{
    const r=route.request(), url=new URL(r.url())
    if(url.origin!==origin) return route.abort()
    const headers=await r.allHeaders()
    await route.fulfill(await local(port,url.pathname,r.method(),headers,r.postDataBuffer()))
  })
  const state=()=>page.evaluate(async()=>await (await fetch('/api/state')).json())
  try{
    await page.goto(origin)
    await page.waitForSelector('body[data-view=landing]')
    assert.equal(await page.locator('#headline').innerText(),'Keep more\nof every\nAI dollar.')
    assert.equal((await page.locator('#framing').innerText()).replace(/\s+/g,' ').trim(),
      'Nexus Auto decides which model. Tier Zero decides whether you need one.')
    assert.equal(await page.locator('#framing a svg path').count(),3)
    assert.equal(await page.locator('button:visible').count(),1)
    assert.equal(await page.locator('.motion').isVisible(),!mobile)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    if(!mobile){
      await page.locator('#pause').check()
      await page.mouse.move(950,360)
      await page.mouse.down()
      await page.mouse.move(980,350)
      await page.mouse.up()
      await page.locator('#pause').uncheck()
    }
    await page.click('#begin')
    await page.waitForSelector('body[data-view=link]')
    await page.goBack()
    await page.waitForSelector('body[data-view=landing]')
    await page.click('#begin')
    await page.click('#example')
    assert.equal(await page.inputValue('input'),'https://github.com/madanarnav2004/needle-studio')
    await page.click('#scan')
    await page.click('#connect')
    await page.click('[data-copy=url]')
    const url=await page.evaluate(()=>window.copied)
    assert.equal(new URL(url).origin,origin)
    assert.match(new URL(url).pathname,/^\/w\/[a-f0-9]{32}\/v1$/)
    await page.click('[data-copy=prompt]')
    const prompt=await page.evaluate(()=>window.copied)
    assert.ok(prompt.includes(url))
    assert.match(prompt,/only .*base_url.*revert/)
    assert.doesNotMatch(prompt,/127\.0\.0\.1|__Host|API_KEY|Bearer|test-sentinel/i)
    assert.equal(await page.evaluate(()=>document.cookie),'')
    assert.equal(await page.locator('a[href^="http://127.0.0.1"]').count(),0)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const s=await state()
    assert.equal(s.requests,0)
    assert.equal(s.live.saved,null)
    assert.equal(s.race,null)
    const {model,instructions}=s.report.candidate
    const body=JSON.stringify({model,instructions,input:'collected'})
    const send=()=>local(port,s.proxy_path+'/responses','POST',
      {'content-type':'application/json','authorization':'Bearer test-sentinel','content-length':Buffer.byteLength(body)},body)
    assert.equal(s.remaining,21)
    for(let i=0;i<20;i++) assert.equal((await send()).status,200)
    await page.waitForSelector('#enable')
    assert.equal((await state()).remaining,1)
    assert.equal((await send()).status,200)
    await page.waitForSelector('#restart')
    await page.click('#restart')
    await page.waitForSelector('#restart',{state:'detached'})
    await page.reload()
    await page.waitForSelector('[data-view=race]')
    assert.equal((await state()).compared,21)
    await page.click('summary')
    await page.click('[data-copy=url]')
    assert.equal(await page.evaluate(()=>window.copied),url)
    assert.equal((await state()).remaining,21)
    assert.equal((await send()).status,200)
    assert.equal((await state()).compared,22)
    assert.deepEqual(errors,[])
    return url
  }finally{await page.close()}
}

;(async()=>{
  const srv=spawn('python3',['-IB','tests/public_browser.py'],{stdio:['pipe','pipe','inherit']})
  const browser=await chromium.launch({executablePath:process.env.CHROME,args:['--disable-background-networking']})
  try{
    const port=(await createInterface({input:srv.stdout})[Symbol.asyncIterator]().next()).value
    const one=await journey(browser,port,false)
    assert.notEqual(one,await journey(browser,port,true))
    console.log('Public dashboard passed in two isolated browsers at desktop and 390 px.')
  }finally{
    srv.stdin.end()
    await browser.close()
  }
})().catch(err=>{console.error(err);process.exitCode=1})
