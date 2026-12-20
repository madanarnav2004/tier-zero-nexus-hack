import './zero.js'

const $ = selector => document.querySelector(selector)
const el = name => document.createElement(name)
const reduced = matchMedia('(prefers-reduced-motion: reduce)')
const esc = x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const baseURL = s => s.hosted ? location.origin+s.proxy_path : 'http://127.0.0.1:8765/v1'
const prompt = base => 'Change only the OpenAI client’s base_url to "'+base+'". Keep all other client options, credentials, models, and request bodies unchanged. Never print or paste credentials. To revert, restore the previous base_url or remove the new argument if it was absent.'
const github = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M12 0a12 12 0 0 0-3.79 23.39c.6.11.82-.26.82-.58l-.02-2.23c-3.34.74-4.04-1.41-4.04-1.41-.55-1.39-1.34-1.76-1.34-1.76-1.09-.74.08-.73.08-.73 1.2.08 1.84 1.24 1.84 1.24 1.07 1.83 2.81 1.3 3.49.99.11-.77.42-1.3.76-1.6-2.66-.3-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.13-.3-.54-1.52.12-3.18 0 0 1.01-.32 3.3 1.23a11.56 11.56 0 0 1 6.02 0c2.29-1.55 3.3-1.23 3.3-1.23.66 1.66.25 2.88.12 3.18.77.84 1.24 1.91 1.24 3.22 0 4.61-2.81 5.62-5.49 5.92.43.37.81 1.1.81 2.22l-.01 3.29c0 .32.22.69.83.58A12 12 0 0 0 12 0"/></svg>'
const arrow = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12h17M13 5l7 7-7 7"/></svg>'
const copy = '<svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="7" y="7" width="10" height="11" rx="2"/><path d="M4 13H3a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v1"/></svg>'
const primary = (id,label) => '<button class="primary" id="'+id+'">'+label+arrow+'</button>'
const compact = new Intl.NumberFormat('en-US',{useGrouping:false,minimumSignificantDigits:2,maximumSignificantDigits:2})
const dollars = pico => '$'+compact.format(pico/1e12)
function precise(pico){
  const digits = String(pico).padStart(13,'0')
  return '$'+digits.slice(0,-12)+'.'+digits.slice(-12).replace(/0{1,10}$/,'')
}
const panel = $('#panel')
const motion=$('.motion'), intro=$('#intro'), framing=$('#framing')
let current, busy=false, polling=false, version=0, offline=false, pitch='shown', pitchTimer
let historyView=null

function link(s){
  return '<form class="scan">'+github+'<input aria-label="Public GitHub repository" required autocomplete="off" spellcheck="false" autocapitalize="none" placeholder="github.com/owner/repo">'+primary('scan','Scan')+'</form>'
    +(s?.hosted?'<a href="#" class="example" id="example">Use Needle Studio</a>':'')
}

function found(r) {
  if (!r.candidate || r.problems.length) {
    return '<h1>No call can be answered by <em>code</em> yet.</h1>'+primary('reset','New scan')
  }
  const c=r.candidate, count=c.rows.length
  const pairs=c.rows.map(([,k,v])=>'<div class="pair"><span>'+esc(k)+'</span><em>'+esc(v)+'</em></div>').join('')
  const paths=c.rows.map((_,i)=>{
    const y=(i+.5)*100/count
    return '<path pathLength="1" d="M5 '+y+' C52 '+y+' 56 50 101 50"/>'
  }).join('')
  const call=c.source.split('\n')[c.line-c.start].match(/\w+\.responses\.create/)?.[0] || 'responses.create'
  return '<h1><code>1</code> call can be answered by <em>code.</em></h1><div class="source-name">'+esc(c.path)+':'+c.line+'</div>'+
    '<div class="diagram"><div>'+pairs+'</div><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'+paths+'</svg>'+
    '<div class="call">'+esc(call).replaceAll('.', '<wbr>.')+'<small>'+esc(c.function)+'()</small></div></div>'+primary('connect','Connect')
}

function setup(s){
  return '<div class="diff"><div>− your base_url<em>+ '+esc(baseURL(s))+'</em></div><a href="#" data-copy="url">'+copy+'Copy</a></div>'+
    '<a class="prompt" href="#" data-copy="prompt">'+copy+'Copy prompt for your coding agent</a>'
}

function connect(s){
  return (s.hosted?'<div class="instruction">Change <code>base_url</code> in your app, then send a request.</div>':'')+
    setup(s)+
    '<div class="try">'+primary('history','See a historic run')+
    (s.remaining && !s.fault?'<a href="#" id="try-request">Send a request</a>':'')+'</div>'+
    '<div class="wait" role="status">Waiting for your first request…</div>'
}

function compare(s){
  const last=s.events.at(-1)
  let reason = last?.comparison
  if (last?.http_status>=400) reason='HTTP '+last.http_status
  else if (!reason && last) reason=last.reason==='not eligible' ? 'not eligible' : 'No comparable answer'
  return '<div class="counter" aria-live="polite">'+s.compared+' <span>/ '+s.gate+'</span></div>'+
    '<div class="progress" aria-label="Compared requests">'+Array.from({length:s.gate},(_,i)=>
      '<i class="'+(i<s.compared?'filled':'')+(i===s.compared-1?' last':'')+'"></i>').join('')+'</div>'+
    '<div class="tagline">'+(last?.status ? esc(last.status)+' · ':'')+
    '<span class="'+(reason==='same'?'same':'')+'">'+esc(reason || 'Compare')+'</span></div>'
}

function hold(s){
  const h=s.holds[0]
  return '<h1 class="bad">Code stays off · '+esc(h.status)+' differed</h1><div class="answers">'+
    '<div>Code<strong>'+esc(h.code_answer ?? 'Expired')+'</strong></div>'+
    '<div>Model<strong>'+esc(h.model_answer ?? 'Expired')+'</strong></div></div>'
}

function race(s,recorded=false){
  const r=s.race
  const lane=(label,model,calls)=>'<div class="track-row"><span class="lane-name">'+label+'</span><div class="lane">'+
    r.events.map(e=>'<i class="'+(model || e.model?'':'local')+'"></i>').join('')+
    '</div><code>'+calls+(calls===1?' call':' calls')+'</code></div>'
  const priced=r.before!==null && r.after!==null && r.percent!==null
  const headline=priced?'−'+r.percent+'%':r.n+' → '+r.modelCalls+' calls'
  const price=priced? dollars(r.before)+' <span>→</span> <em>'+dollars(r.after)+'</em>':
    (r.tokens===null?'':r.tokens+' tokens · ')+'price unavailable'
  const pitchCopy=recorded?'<span class="recording">Recorded race · Needle Studio</span>':pitch==='gone'?'':'<p class="pitch'+(pitch==='leaving'?' out':'')+'"><span>Nexus Auto decides <em>which model</em>.</span> <span>Tier Zero decides <em>whether you need one</em>.</span></p>'
  return '<div class="pitch-slot">'+pitchCopy+'</div><h1 class="saving">'+headline+'</h1><div class="price">'+price+'</div>'+
    '<div class="note">on this call site · 1 in 20 still checked by the model'+(priced?' · Fireworks list price':'')+'</div>'+
    '<div class="race">'+lane('Nexus Auto',true,r.n)+lane('Tier Zero + Nexus Auto',false,r.modelCalls)+
    '</div>'+(recorded?primary('history-results','See the next '+s.events.filter(e=>e.mode==='on').length+' requests'):primary('enable','Turn on'))
}

function live(s,recorded=false){
  const l=s.live
  const amount=l.spent!==null && l.saved!==null ?
    'Spent <b>'+dollars(l.spent)+'</b> · Saved <b>'+dollars(l.saved)+'</b>' :
    (l.tokens===null ? 'Price unavailable' : l.tokens+' model tokens')
  return '<div class="stats" aria-live="polite"><div>Model calls<strong>'+l.model+'</strong></div>'+
    '<div>Answered by code<strong>'+l.code+'</strong></div></div><div class="spend">'+amount+
    ' <span>'+(recorded?'in this recorded run':'since you connected')+'</span></div>'
}

function details(s,screen){
  const r=s.report, last=s.events.at(-1)
  let content=''
  if(!r){
    content='Public GitHub · Python, JS, TS · 5 MB archive limit'
    if(s.github) content+='<a href="#" data-signin>Sign in with GitHub</a>'
  }
  else {
    content='<div class="row"><a target="_blank" rel="noreferrer" href="'+esc(r.url)+'">'+esc(r.name)+'</a><span>'+esc(r.commit.slice(0,10))+'</span></div>'
    content+=r.problems.map(message=>'<div>'+esc(message)+'</div>').join('')
    if(r.findings.length) content+=r.findings.map(([file,line,reason])=>'<div>'+esc(file)+':'+line+' · '+esc(reason)+'</div>').join('')
    if(s.connected){
      if(s.hosted && screen!=='connect') content+=setup(s)
      content+='<strong>'+esc(s.gateLabel)+'</strong><div>On · 1 in 20 matched requests goes to the model</div>'
      if(screen==='race'){
        const {n,before,after}=s.race
        content+='<div>Replay · '+n+' compared · every 20th logged cost retained</div>'
        if(before!==null && after!==null) content+='<div class="exact">Nexus Auto '+precise(before)+' → Tier Zero + Nexus Auto '+precise(after)+'</div>'
      }
      if(screen==='live'){
        const {spent,saved,measured}=s.live
        if(spent!==null && saved!==null) content+='<div class="exact">Spent '+precise(spent)+' · Saved '+precise(saved)+'</div>'
        content+='<div>Saved · code answers × mean cost of '+measured+' matched model calls</div>'
      }
      if(s.holds.length) content+='<div>Compare again · '+s.holds.map(h=>esc(h.status)).join(', ')+'</div>'
      if(r.name==='madanarnav2004/needle-studio') content+=s.hosted?
        '<a href="'+esc(r.url)+'#readme" target="_blank" rel="noreferrer">Run Needle Studio ↗</a>':
        '<a href="http://127.0.0.1:8766/" target="_blank" rel="noreferrer">Open Needle Studio ↗</a>'
      if(last) content+='<div class="logs">'+s.events.slice().reverse().map(e=>
        '<span>#'+e.id+' · '+esc(e.status || 'not eligible')+' · '+esc(e.model || e.route)+' · '+e.http_status+' · '+e.latency_ms.toFixed(1)+' ms'+
        (e.comparison?' · '+esc(e.comparison):'')+(e.cost_pico!=null?' · '+precise(e.cost_pico):'')+
        (e.usage?' · '+esc(JSON.stringify(e.usage)):'')+'</span>').join('')+'</div>'
    }
    if(r.candidate) content+='<pre>'+esc(r.candidate.source)+'</pre>'
  }
  const label=screen==='link'?'Scan details':screen==='found'?'Source':'Details'
  if(s.hosted) content+='<div>This browser controls the workspace. Keep its base_url private.</div><div>Use non-sensitive data. Fireworks calls may incur charges. Answers are kept for 30 days.</div>'
  const cap=s.remaining===0 ? (s.hosted ? s.connected?
    '<div class="cap">Call cap reached · <a href="#" id="restart">Restart proxy</a></div>':'' :
    '<div class="tagline">Call cap reached · Restart the proxy</div>'):''
  return cap+'<details><summary>'+label+'</summary><div class="meta">'+content+
    '<div>Provider attempts left · '+s.remaining+'</div><div>SQLite · 30 days</div>'+
    '<a href="https://fireworks.ai/pricing" target="_blank" rel="noreferrer">Fireworks list price ↗</a></div></details>'
}

function screenFor(s){
  if(!s.report) return location.hash==='#scan'?'link':'landing'
  if(!s.connected) return 'found'
  if(s.mode==='on') return 'live'
  if(s.mode==='off') return 'off'
  if(s.holds.length) return 'hold'
  if(s.ready) return 'race'
  return s.requests?'compare':'connect'
}

function drawFlow(s,screen,fresh){
  const box=$('#flow')
  box.replaceChildren()
  if(!['live','compare','hold'].includes(screen)) return
  const height=760*box.clientHeight/box.clientWidth
  const mid=height*.545
  const peak=height*.112
  const model='M30 '+mid+' C190 '+mid+' 155 '+peak+' 325 '+peak+' H435 C600 '+peak+' 570 '+mid+' 730 '+mid
  const code='M30 '+mid+' H730'
  const last=s.events.at(-1)
  const bad=last?.comparison==='different'
  const end=last?.comparison || (last?.forwarded?'model':last?.route==='code'?'code':'')
  const point=(path,accent,delay)=>'<circle r="6" fill="var('+(accent?'--c1':'--text')+')"><animateMotion path="'+path+'" begin="'+delay+'s" dur="1.2s" fill="freeze" calcMode="paced"/></circle>'
  let dots=''
  if(!reduced.matches){
    fresh.filter(e=>e.forwarded||e.route==='code').forEach((e,i)=>{
      if(e.forwarded) dots+=point(model,false,i*.16)
      if(e.comparison || e.route==='code') dots+=point(code,true,i*.16)
    })
  }
  box.innerHTML='<svg viewBox="0 0 760 '+height+'" preserveAspectRatio="none">'+
    '<path class="track" d="'+model+'"/><path class="track through" d="'+code+'"/>'+
    '<text x="380" y="'+height*.05+'" text-anchor="middle">Model</text><circle cx="30" cy="'+mid+'" r="5" fill="var(--dim)"/>'+
    dots+'<circle cx="730" cy="'+mid+'" r="7" fill="var('+(bad?'--bad':end==='same'?'--good':end==='code'?'--c1':'--soft')+')"/>'+
    '<text text-anchor="end" x="737" y="'+(mid+36)+'" class="'+(bad?'red':end==='same'?'same':'ename')+'">'+esc(end)+'</text></svg>'
}

function show(s,force=false){
  const old=current
  current=s
  const retry=$('#single-request') && old?.id===s.id && s.mode==='compare' && !s.compared &&
    !s.holds.length && s.remaining && !s.fault && s.events.at(-1)?.http_status>=400
  if(retry && !force){
    $('#detail').innerHTML=details(s,'connect')
    return
  }
  const screen=screenFor(s), changed=force || !!historyView || !old || screenFor(old)!==screen || old.id!==s.id
  historyView=null
  delete document.body.dataset.recorded
  const fresh=old && old.id===s.id ? s.events.filter(e=>e.id>(old.events.at(-1)?.id||0)) : []
  const connected=s.live.model>0
  $('.indicator').textContent=connected?'Fireworks auto':'Waiting for traffic'
  $('.indicator').classList.toggle('active',connected)
  $('#off').hidden=screen!=='live'
  if(screen==='landing'){
    $('header').append(motion)
    $('main').prepend(intro)
    $('main').append(framing)
  }else {
    motion.remove()
    intro.remove()
    framing.remove()
  }
  document.body.dataset.view=screen
  if(changed || !['landing','link','found','connect','off'].includes(screen)){
    panel.innerHTML=({landing:()=>'',link,found:()=>found(s.report),connect,compare,hold,race,live,
      off:()=>'<h1>Code is off.</h1>'+primary('connect','Compare')})[screen](s)
    panel.classList.toggle('enter',changed)
    if(changed) window.scrollTo(0,0)
    if(screen==='found'){
      $('#files').replaceChildren(...s.report.paths.slice(0,12).map((path,i)=>{
        const span=el('span')
        span.textContent=path
        span.style.animationDelay=(i*.115)+'s'
        return span
      }))
      document.querySelectorAll('.pair, .diagram path').forEach((p,i)=>{
        p.style.animationDelay=(.45+.07*(i%s.report.candidate.rows.length))+'s'
      })
    }else $('#files').replaceChildren()
    if(screen==='race'){
      animateLanes()
      if(pitch==='shown' && !pitchTimer) pitchTimer=setTimeout(()=>{
        pitch='leaving'
        $('.pitch')?.classList.add('out')
        pitchTimer=setTimeout(()=>{pitch='gone';$('.pitch')?.remove();pitchTimer=null},reduced.matches?0:600)
      },3500)
    }
    drawFlow(s,screen,fresh)
  }
  const expanded=$('details')?.open
  $('#detail').innerHTML=details(s,screen)
  $('details').open=!!expanded && !changed
  if(s.fault) $('#error').textContent='Logging unavailable · Code is off'
  document.title='Tier Zero'+(screen==='landing'?'':' · '+(screen==='race'?'Ready':screen[0].toUpperCase()+screen.slice(1)))
}


function animateLanes(){
  document.querySelectorAll('.lane').forEach((lane,k)=>{
    Array.from(lane.children).forEach((dot,i)=>{ dot.style.animationDelay=(i*(k ? .025 : .085))+'s' })
  })
}

// A recorded view never replaces the live state or calls a routing control.
function renderHistory(run,screen){
  const first=run.events.filter(e=>e.mode==='compare')
  const last=run.events.filter(e=>e.mode==='on')
  const events=screen==='live'?last:first
  const total=first.length, same=first.filter(e=>e.comparison==='same').length
  historyView={run,screen,events}
  document.body.dataset.view=screen
  document.body.dataset.recorded='true'
  document.title='Tier Zero · Recorded run'
  $('.indicator').textContent='Recorded · Needle Studio'
  $('.indicator').classList.remove('active')
  $('#off').hidden=true
  $('#error').textContent=''
  const back='<a class="back" href="#" data-dismiss>Back to Connect</a>'
  const title='<div class="recording">Needle Studio · '+esc(run.date)+'</div>'
  if(screen==='compare'){
    panel.innerHTML=title+compare({events,compared:same,gate:total})+primary('history-race','See the race')
    document.querySelectorAll('.progress i').forEach((dot,i)=>{dot.style.animationDelay=(i*.08)+'s'})
  }else if(screen==='race'){
    panel.innerHTML=race(run,true)
    animateLanes()
  }else{
    panel.innerHTML=title+live(run,true)+primary('history-done','Back to Connect')
  }
  const {before,after}=run.race, {spent,saved}=run.live
  const exact=screen==='race' && before!=null && after!=null ? precise(before)+' → '+precise(after):
    screen==='live' && spent!=null && saved!=null ? 'Spent '+precise(spent)+' · Saved '+precise(saved):''
  $('#detail').innerHTML=(screen==='live'?'':back)+
    '<details><summary>Run details</summary><div class="meta">'+
    '<div>Recorded · '+esc(run.date)+' · '+esc(run.model)+'</div>'+
    '<div>'+same+' same · '+(total-same)+' different · '+run.live.tokens+' model tokens</div>'+
    (exact?'<div class="exact">'+exact+'</div>':'')+
    '<div>Read-only replay · No calls or changes to your workspace</div>'+
    '<a href="https://github.com/madanarnav2004/tier-zero-nexus-hack/blob/main/docs/verification.md#public-https-run" rel="noreferrer" target="_blank">Run and calculation ↗</a></div></details>'
  drawFlow(historyView,screen,events)
  window.scrollTo(0,0)
}

async function historyRun(){
  if(busy || !current || screenFor(current)!=='connect') return
  const original=current
  const trigger=$('#history')
  if(!trigger || trigger.disabled) return
  trigger.disabled=true
  $('#error').textContent=''
  try{
    const res=await fetch('/api/history/needle-studio',{credentials:'omit',redirect:'error',mode:'same-origin'})
    if(!res.ok) throw new Error()
    const run=await res.json()
    if(current===original && trigger.isConnected && !busy) renderHistory(run,'compare')
  }catch{
    if(trigger.isConnected) $('#error').textContent='Recorded run unavailable. Try again.'
  }finally{trigger.disabled=false}
}

function requestPanel(){
  if(busy || !current?.remaining || current.fault || screenFor(current)!=='connect') return
  const rule=current.report.candidate
  $('#error').textContent=''
  panel.innerHTML='<div id="single-request" role="group" aria-label="Live Fireworks request">'+
    '<div class="source-name">'+esc(rule.function)+'() · '+esc(rule.model)+'</div>'+
    '<div class="request-fields"><label>Input<select id="phase">'+
    rule.rows.map(([,key])=>'<option>'+esc(key)+'</option>').join('')+'</select></label>'+
    '<label>Fireworks API key<input type="password" id="request-key" autocomplete="off" spellcheck="false" autocapitalize="none" placeholder="Used once" required></label></div>'+
    '<div class="tagline">One live request · May incur Fireworks charges</div>'+
    primary('send-one','Send one request')+'<a href="#" class="back" data-dismiss>Back</a></div>'
  $('#detail').innerHTML=details(current,'connect')
  $('#phase').focus({preventScroll:true})
}

async function sendOne(){
  const field=$('#request-key'), button=$('#send-one')
  if(!field || !button || busy || current.mode!=='compare'||!current.remaining||current.fault) return
  if(!/^[\x21-\x2b\x2d-\x7e]+$/.test(field.value.trim())){
    $('#error').textContent='Enter your Fireworks API key.'
    return field.focus()
  }
  const rule=current.report.candidate
  const input=$('#phase').value
  const path=current.hosted?current.proxy_path:'/v1'
  if(!Object.hasOwn(rule.mapping,input) || (current.hosted && !/^\/w\/[a-f0-9]{32}\/v1$/.test(path))) return
  busy=true
  version++
  button.disabled=true
  button.textContent='Sending…'
  $('#phase').disabled=true
  $('#error').textContent=''
  try{
    // Keep credentials out of state, URLs, prompts and request bodies.
    const pending=fetch(path+'/responses',{
      method:'POST',mode:'same-origin',credentials:'omit',redirect:'error',cache:'no-store',referrerPolicy:'no-referrer',
      headers:{'Content-Type':'application/json',Authorization:'Bearer '+field.value.trim()},
      body:JSON.stringify({model:rule.model,instructions:rule.instructions,input})
    })
    field.value=''
    field.disabled=true
    const response=await pending
    await response.arrayBuffer()
    if(!response.ok) $('#error').textContent=[401,403].includes(response.status)?
      'Check your Fireworks key and model access.':'Request failed · HTTP '+response.status
  }catch{
    $('#error').textContent='Request interrupted. Check the log before retrying.'
  }finally{
    field.value=''
    field.disabled=false
    $('#phase').disabled=false
    button.disabled=false
    button.innerHTML='Send one request'+arrow
    busy=false
    await refresh()
  }
}

function closePreview(){
  if(busy || (!historyView && !$('#single-request'))) return
  if($('#request-key')) $('#request-key').value=''
  $('#error').textContent=''
  show(current,true)
}
window.addEventListener('pagehide',()=>{if($('#request-key')) $('#request-key').value=''})
document.addEventListener('keydown',e=>{
  if(e.key==='Escape') closePreview()
  if(e.key==='Enter' && e.target.id==='request-key') sendOne()
})

function visit(scan,push=true){
  if(push) history.pushState(null,'',scan?'#scan':location.pathname)
  if(!current || current.report) return
  const object=$('#object'), before=object.getBoundingClientRect()
  show(current,true)
  if(!reduced.matches && !motion.querySelector('input').checked){
    const after=object.getBoundingClientRect()
    const x=before.x-after.x+(before.width-after.width)/2
    const y=before.y-after.y+(before.height-after.height)/2
    object.animate([{transform:'translate('+x+'px,'+y+'px) scale('+(before.width/after.width)+')'},
      {transform:'none'}],{duration:680,easing:'cubic-bezier(.22,.72,.21,1)'})
  }
  if(scan) $('.scan input')?.focus({preventScroll:true})
  else $('#begin').focus({preventScroll:true})
}
window.addEventListener('popstate',()=>visit(location.hash==='#scan',false))

async function change(action,fields={}){
  if(!current || busy) return
  busy=true
  version++
  $('#error').textContent=''
  const button=$('#'+(action==='disable'?'off':action))
  if(button) button.disabled=true
  if(action==='scan') button.textContent='Scanning…'
  try{
    const res=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:current.id,...fields})})
    const data=await res.json()
    if(!res.ok){
      const message=data.error?.message || 'Request failed.'
      $('#error').textContent=message
      if(current.github && message==='Private repos need GitHub sign-in.'){
        $('#error').insertAdjacentHTML('beforeend',' <a href="#" data-signin>Sign in with GitHub</a>')
      }
    }
    else show(data)
  }catch { $('#error').textContent='Proxy unavailable' }
  finally{
    busy=false
    if(button) button.disabled=false
    if(action==='scan') button.innerHTML='Scan'+arrow
  }
}

function repositoryURL(){
  const value=$('input').value.trim()
  return value.startsWith('github.com/')?'https://'+value:value
}

let loginVersion=0
async function signIn(){
  if(busy || !current.github || !$('input')) return
  if(!$('input').reportValidity()) return
  const id=current.id, url=repositoryURL(), step=++loginVersion
  const post=async (path,fields)=>{
    const res=await fetch('/api/github/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,...fields})})
    const data=await res.json()
    if(!res.ok) throw new Error(data.error?.message || 'Sign-in failed.')
    return data
  }
  const fail=e=>{
    if(loginVersion!==step || current.id!==id) return
    panel.innerHTML=link()
    $('input').value=url
    $('#error').textContent=e.message
  }
  try{
    $('details').open=false
    $('#error').textContent=''
    panel.innerHTML='<div class="wait">Connecting to GitHub…</div>'
    const device=await post('start',{url})
    if(current.id!==id || loginVersion!==step) return
    panel.innerHTML='<div class="source-name">'+esc(url)+'</div><h1 class="price">'+esc(device.code)+'</h1>'+
      '<a class="primary" href="https://github.com/login/device" target="_blank" rel="noreferrer">Continue on GitHub '+arrow+'</a>'+
      '<div class="wait">Waiting for GitHub…</div><a href="#" id="cancel-login">Cancel</a>'
    async function poll(){
      if(current.id!==id || loginVersion!==step) return
      try{
        const next=await post('poll',{ticket:device.ticket})
        if(loginVersion!==step) return
        if(next.wait) setTimeout(poll,next.wait*1000+150)
        else {version++;show(next)}
      }catch(e){fail(e)}
    }
    setTimeout(poll,device.wait*1000+150)
  }catch(e){fail(e)}
}

document.addEventListener('submit',e=>{
  e.preventDefault()
  change('scan',{url:repositoryURL()})
})
document.addEventListener('click',async e=>{
  const target=e.target.closest('a,button')
  if(!target) return
  if(target.hasAttribute('data-dismiss') || target.id==='history-done' ||
      (target.matches('.brand') && (historyView || $('#single-request')))){
    e.preventDefault()
    closePreview()
  }else if(target.id==='history'){
    historyRun()
  }else if(target.id==='history-race' && historyView){
    renderHistory(historyView.run,'race')
  }else if(target.id==='history-results' && historyView){
    renderHistory(historyView.run,'live')
  }else if(target.id==='try-request'){
    e.preventDefault()
    requestPanel()
  }else if(target.id==='send-one'){
    sendOne()
  }else if(target.id==='begin'){
    visit(true)
  }else if(target.id==='example'){
    e.preventDefault()
    $('input').value='https://github.com/madanarnav2004/needle-studio'
    $('input').focus()
  }else if(target.id==='restart'){
    e.preventDefault()
    change('restart')
  }else if(target.hasAttribute('data-signin')){
    e.preventDefault()
    signIn()
  }else if(target.id==='cancel-login'){
    e.preventDefault()
    loginVersion++
    panel.innerHTML=link()
  }else if(target.matches('.brand')){
    e.preventDefault()
    if(current?.report && current.mode!=='on') change('reset')
    else if(!current?.report && location.hash==='#scan') visit(false)
  }else if(target.dataset.copy){
    e.preventDefault()
    const base=baseURL(current)
    const value=target.dataset.copy==='prompt'?prompt(base):base
    try{
      await navigator.clipboard.writeText(value)
      const original=target.innerHTML
      target.textContent='Copied'
      setTimeout(()=>{target.innerHTML=original},1400)
    }catch { $('#error').textContent=value }
  }else if(target.id==='off') change('disable')
  else if(target.id==='enable') change('enable',{approved:true})
  else if(['connect','reset'].includes(target.id)) change(target.id)
})

async function refresh(){
  if(polling || busy) return
  const start=version
  polling=true
  try{
    const res=await fetch('/api/state',{cache:'no-store'})
    if(!res.ok) throw new Error()
    const s=await res.json()
    if(start!==version) return
    if(offline) $('#error').textContent=''
    offline=false
    if(JSON.stringify(s)!==JSON.stringify(current)) show(s)
  }catch {
    if(start===version){
      offline=true
      $('#error').textContent='Waiting for the proxy…'
    }
  }finally { polling=false }
}
function redraw(){
  if(historyView) drawFlow(historyView,historyView.screen,[])
  else if(current) drawFlow(current,screenFor(current),[])
}
window.addEventListener('resize',redraw)
$('.visual').addEventListener('transitionend',e=>{
  if(current && e.propertyName==='height') redraw()
})
refresh()
document.addEventListener('visibilitychange',()=>{if(!document.hidden) refresh()})
setInterval(()=>{if(!current?.hosted || (current.connected && !document.hidden) || offline) refresh()},850)
