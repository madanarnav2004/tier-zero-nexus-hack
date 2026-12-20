import {sample,send,checkLocal} from './parcel.js'

const $ = s => document.querySelector(s)
const esc = x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const pretty = obj => JSON.stringify(obj,null,2)
let state, raw='', busy=false, queuedOff=false, advanced=false, exchange=null
let folder='', labels='', selecting=false
const modes = {off:'Off',shadow:'Compare',local:'On'}
const target = () => state.remote ? 'Fireworks Auto' : 'Local test server'
const btn = (action,text,cls='primary',disabled=false) =>
  `<button data-action="${action}" class="${cls}" ${disabled?'disabled':''}>${text}</button>`
const arrow = '<span aria-hidden="true">→</span>'
const rule = () => state.report?.candidate
const passed = () => state.trial.checks && !state.trial.checks.disagreements
const table = (heads,rows) => `<table><thead><tr>${heads.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table>`
const intro = (title,description) => `<h1>${title}</h1><p class="intro">${description}</p>`

function choices(c) {
  const keys=c.rows.map(row=>row[1])
  if(state.remote) return ['at_counter','cutting','collected']
  const primary=keys.find(k=>['shipped','at_counter'].includes(k)) || keys[0]
  return [primary,keys.find(k=>k!==primary),keys.includes('returned')?'?':'returned']
}
function source(c) {
  return c.source.split('\n').map((line,i)=>{
    const n=c.start+i
    const text=esc(line).replace(/(&quot;.*?&quot;|'.*?')/g,'<span class="str">$1</span>')
    return `<span class="line ${n===c.line?'highlight':''}"><span>${n}</span><span>${text || ' '}</span></span>`
  }).join('')
}
function scope(r) {
  return `<details class="scope"><summary>What the scanner covers · ${r.files} Python file${r.files===1?'':'s'} read · ${r.findingCount} outside scope · ${Object.values(r.skipped).reduce((a,b)=>a+b,0)} skipped</summary>
    <p>One literal dictionary of 2–12 string pairs followed by one undecorated two-argument Python function. The second parameter must be annotated <code>str</code>. It must return <code>client.responses.create(...).output_text</code> with the exact “Return only the exact label from {mapping}.” instruction, a direct string parameter and the literal model <code>auto</code> or <code>gpt-4.1-mini</code>. Names and keyword order can vary.</p>
    <p>Only that pattern qualifies. Wrappers, dynamic prompts, other languages and excluded files can be missed. The scan cannot measure runtime volume or establish safety. No inspected code runs.</p>
    <p>Limits of 100 Python files, 64 KiB per file, 1 MiB total, 1,000 entries and five levels. Links, hidden entries and likely secrets are skipped. Filtering is best effort.</p>
    ${r.findings.map(([file,n,t])=>`<p><code>${esc(file)}:${n}</code> · ${esc(t)}. Review only.</p>`).join('')}
    <p>${Object.entries(r.skipped).map(([k,v])=>esc(k)+' · '+v).join(' &nbsp; ')}</p></details>`
}
function requestEditor(c) {
  const values=choices(c)
  const extras={Case:sample(c,values[0].toUpperCase()),Ambiguous:sample(c,values[0]+' or another'),
    Conflict:{...sample(c,values[0]),override:'cancel'},Invalid:sample(c,null),
    Reject:{...sample(c,values[0]),stream:true},Model:{...sample(c,values[0]),model:'other'},Outage:sample(c,'!fail'),Timeout:sample(c,'!timeout')}
  return `<div class="presets" role="group" aria-label="Choose a status">${values.map(v=>
    `<button data-value="${esc(v)}" aria-pressed="${raw===pretty(sample(c,v))}">${esc(v)}</button>`).join('')}</div>
    <details id="advanced" ${advanced?'open':''}><summary>${state.remote?'View exact request':'Advanced cases and request JSON'}</summary>
    <p>Explicit text-only client · POST /v1/responses · Both storage and streaming must be false. A different prompt, model or extra field cannot qualify.</p>
    ${state.remote?'':`<div class="extras">${Object.keys(extras).map(k=>`<button data-json="${esc(pretty(extras[k]))}">${k}</button>`).join('')}</div>`}
    <label for="body">Synthetic input only</label><textarea id="body" spellcheck="false" ${state.remote?'readonly':''}>${esc(raw)}</textarea></details>`
}
function scanView(){
  return `<div class="start">
    ${intro('Find a local answer','Check if your Python code already has the order label it asks for.')}
    <form id="scan"><label for="path">Your folder</label>
      <div class="inline"><input id="path" value="${esc(folder)}" required placeholder="/absolute/path/to/shop" autocomplete="off" spellcheck="false">
      <button class="primary">Scan ${arrow}</button></div>
      <p>Read-only Python scan. Use a sanitized folder. No imported code runs.</p>
    </form>
    <h2>Try an example</h2>
    <p>Two synthetic shops with independent offline checks.</p>
    <div class="shops">
    ${[['parcel','Parcel Shop','shipped','On its way'],['needle','Needle Studio','at_counter','Ready for pickup']].map(([key,name,k,v])=>
      `<button data-action="${key}" aria-label="Scan ${name}"><strong>${name}</strong><span><code>${k}</code> → ${v}</span><b>Scan ${arrow}</b></button>`).join('')}
    </div>
    <p>Scan runs available offline checks. Compare uses a local test server with fixed answers.</p>
  </div>`
}
function evidence(c,compact) {
  const inside=`<div class="split">
    <div><div class="row"><h2>Source</h2><code>${esc(c.path)}<span class="blue">:${c.line}</span></code></div>
    <pre class="source" tabindex="0">${source(c)}</pre></div>
    <div><h2>Extracted answers</h2>
    ${table(['Status','Label'],c.rows.map(([,k,v])=>`<tr><td><code>${esc(k)}</code></td><td>${esc(v)}</td></tr>`))}
    <p>Only an exact, compared and approved status can answer locally. A scan cannot tell how often this code runs.</p></div>
  </div>`
  return compact?`<details><summary>Source &amp; answers · ${esc(c.path)}:${c.line}</summary>${inside}</details>`:inside
}
function tests(t){
  const q=t.checks
  const custom=state.labeled?'':`<label for="labels">Enter independently verified labels for every status as a JSON object.</label>
    <textarea id="labels" placeholder='{"state":"Expected label"}'>${esc(labels)}</textarea>`
  if(!q) return `<div class="retry">${custom}${btn('test',state.labeled?'Run checks again':'Check labels')}</div>`
  const x=q.expected
  return `${q.disagreements?`<p class="warn" role="alert">Stopped · ${q.disagreements} offline disagreement${q.disagreements===1?'':'s'}. Review the expected labels before continuing.</p>`:''}
    <details class="tests"><summary>${q.rows.length} offline examples · ${q.disagreements} disagreement${q.disagreements===1?'':'s'}</summary>
    <p>No requests sent. With each exact status approved, we expect ${x.local} would answer locally, ${x.forward} would forward and ${x.reject} would reject.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Offline examples">
    ${table(['Case','Input','Expected','Rule would'], q.rows.map(row=>{
      const fmt=(a,v)=>esc(a==='local'?'local · '+v:a)
      return `<tr class="${row.same?'':'warn'}"><td>${esc(row.kind)}</td><td><code>${esc(JSON.stringify(row.body.input))}</code></td><td>${fmt(row.expected,row.label)}</td><td>${fmt(row.observed,row.predicted)}</td></tr>`
    }))}</div>${custom}${btn('test','Run checks again','secondary')}</details>`
}
function pair(a,b){
  return `<div class="pair"><div>Extracted answer<strong>${esc(a??'No eligible lookup')}</strong></div>
    <div>${target()}<strong>${esc(b??'No usable answer')}</strong></div></div>`
}
function blocked(t){
  if(!t.pending.length) return ''
  return `<section role="alert" class="blocked"><h2>Turn on blocked · Answers differ</h2>
    ${t.pending.map(v=>`<code>${esc(v)}</code>${pair(t.disputes[v].predicted,t.disputes[v].actual)}`).join('')}
    <p>Resolve the difference, rerun checks and compare every disputed status. Each must match before you can turn on.</p>
    ${state.report.fixture&&!state.remote?'<p>This example differs by design. An unchanged replay will still disagree.</p>':''}</section>`
}
function disclosure(){
  if(!exchange||state.remote) return ''
  const x=exchange
  return `<details><summary>Request &amp; response · HTTP ${x.status}</summary>
    <p>POST ${x.path} · label-text-v1 · loopback</p>
    <pre>${x.rejected?'Rejected request omitted':esc(x.raw)}</pre>
    <p>Response body</p><pre>${esc(x.body)}</pre></details>`
}
function counts(t){
  const x=t.totals
  const count=(n,label)=>n+' '+label+(n===1?'':'s')
  return `<div class="counts"><strong>Since scan</strong> · ${count(x.attempts,'upstream attempt')} · ${count(x.successes,'usable upstream response')}${state.remote?'':' · '+count(x.upstream,'test-server receipt')} · ${count(x.local,'local answer')} (${count(t.localChecks,'check')}) · ${count(t.rejects,'reject')}
    <details><summary>How to read these counts</summary>
    <p>${x.errors} failed or unusable attempts. Compare had ${x.compared} comparable answers, ${x.mismatches} mismatches and ${x.shadow-x.compared} attempts without a comparison.</p>
    <p>Receipts count arrivals, even if the test server fails or times out. Only valid single-text responses count as usable. Rejects stop before forwarding. Local answers include local-only checks.</p>
    </details>${btn('refresh','Refresh counts','text')}</div>`
}
function integration(c,status){
  if(state.remote) return ''
  const quote=JSON.stringify
  const port=location.port==='8765'?'':', port='+Number(location.port)
  const snippet=`from label_client import LabelClient

labels = {
${c.rows.map(([,k,v])=>'    '+quote(k)+': '+quote(v)+',').join('\n')}
}
client = LabelClient.connect(${quote(c.model)}, labels${port})
print(client.label(${quote(status)}))`
  return `<section class="integration"><div class="row"><h2>Use it in your app</h2>${btn('copy','Copy Python','secondary')}</div>
    <p>Keep this server running. Run Python from the hack project root so it can import <code>label_client</code> and <code>wire</code>.</p>
    <pre id="snippet" tabindex="0">${esc(snippet)}</pre><div role="status" id="copied"></div>
    <p>Replace the label call explicitly. This client returns one string and pins the current scan. Keep the mapping in order and reconnect after scanning. A base URL change alone won’t work.</p>
    <p>Only the approved request can answer locally. Other requests may reach the local test server or be rejected. Refresh counts after using Python.</p></section>`
}
function result(t){
  if(!exchange) return ''
  if(exchange.rejected) return `<p class="warn" role="alert">Rejected · HTTP ${exchange.status} · ${state.notice?'':esc(exchange.message)} No upstream attempt.</p>`
  const r=t.last
  if(!r) return ''
  const local=r.route==='local', failed=!local&&!r.upstreamSuccess
  const title=local?(r.checkOnly?'Local check passed':'Answered locally'):
    failed?(r.status===504?'Request timed out':r.attempts?'No usable response':'Rejected'):
    r.comparison==='match'?'Exact match':r.comparison==='mismatch'?'Upstream answer returned':
    r.comparison?'No comparison':'Answered by the '+target()
  return `<div class="result"><div class="row"><h2 class="${failed?'warn':''}">${title}</h2>
    <span>${r.attempts} upstream attempt${r.attempts===1?'':'s'}${state.remote?'':' · '+r.upstream+' test-server receipt'+(r.upstream===1?'':'s')}</span></div>
    ${r.comparison==='mismatch'?'':r.comparison?pair(r.predicted,r.actual):
      `<strong>${esc(local?r.predicted:r.actual??'HTTP '+r.status)}</strong>`}
    ${r.comparison==='mismatch'||r.comparison==='match'?'':`<p>${esc(r.checkOnly?'The local-only check cannot forward.':r.reason)}</p>`}</div>`
}
function workspace(c,t){
  const on=t.mode==='local', last=t.last
  const matched=t.mode==='shadow' && exchange && !exchange.rejected && last?.comparison==='match'
    && t.matched.includes(last.input) && !t.pending.length
  const canCompare=passed()&&!state.notice&&!state.report.problems.length
  const title=state.notice?'Source needs review':on?'Local routing is on':t.pending.length?'Review the difference':
    matched?'Turn on this answer?':!canCompare?'Review the checks':'Compare one status'
  const desc=t.pending.length?'':on?`Only <code>${t.enabled.map(esc).join(', ')}</code> is enabled for this exact request. Turn it off at any time.`:
    matched?`Approve only <code>${esc(last.input)}</code> for this scan and text contract.`:
    canCompare?`Compare sends one request to the ${state.remote?'Fireworks API':'local test server'}. Its ${state.remote?'':'fixed '}answer goes back to the client.`:''
  const editor=`${requestEditor(c)}<div class="actions">
      ${!on?btn('compare','Compare '+arrow):''}
      ${t.mode!=='shadow'?btn('send',on?'Send request':'Send with routing off',on?'primary':'text'):''}
      ${on?btn('compare','Turn off and compare','text'):''}</div>
      <p>Exact text contract only. Other requests may be forwarded or rejected.</p>`
  return `<h1>${title}</h1>${desc?`<p class="intro">${desc}</p>`:''}
    ${blocked(t)}
    ${result(t)}
    ${matched&&canCompare?`<div class="approval">${btn('enable','Turn on '+arrow)}
      <span>${state.remote?'No request will be sent.':'Includes one local-only check.'}</span></div>`:''}
    ${canCompare?(matched||on?`<details><summary>Try another request</summary>${editor}</details>`:editor):''}
    ${disclosure()}
    ${state.notice?btn('rescan','Scan again'):!state.report.problems.length?tests(t):''}
    ${on?integration(c,t.enabled[0]):''}
    ${evidence(c,!!(on||matched||t.pending.length))}
    ${scope(state.report)}
    ${counts(t)}`
}
function render(focus=true){
  const t=state.trial,r=state.report,c=rule()
  const start=selecting||!r
  const step=start||!c||state.notice||(!passed()&&!t.block)?0:t.mode==='local'||(exchange&&!exchange.rejected&&t.last?.comparison==='match'&&!t.block&&t.mode==='shadow')?2:1
  $('#target').textContent=state.remote?'Fireworks Auto · '+state.remaining+' left':'Local test server'
  $('#mode').textContent=modes[t.mode]
  $('#mode').className=t.mode
  $('#off').disabled=t.mode==='off'&&!state.active
  $('nav').innerHTML=['Scan','Compare','Turn on'].map((s,i)=>
    `<span ${i===step?'aria-current="step"':''}><b>${i<step?'✓':'0'+(i+1)}</b> ${s}</span>`).join('<i></i>')
  const context=!start?`<div class="row context"><span>${r.fixture?'Example':'Folder'} · ${esc(r.name)}${c?' · 1 candidate call site':''}</span>${!state.remote?btn('new','New scan','text'):''}</div>`:''
  const noCandidate=!start&&!c
  $('#view').innerHTML=context+(start?scanView():
    r.problems.map(p=>`<p class="warn">${esc(p)}</p>`).join('')+(noCandidate?
      intro(r.findingCount?'Unsupported pattern':r.files?'No matching call found':'No Python files read','Only the supported order label pattern can be compared. Try a different folder or an example.')+scope(r):
      workspace(c,t)))
  $('footer').textContent=state.remote?'Private pickup trial · Explicit sends only':'Local demo · Fixed test-server answers · No external provider connected'
  $('#error').textContent=start?'':state.notice
  if(focus){
    $('#view').focus({preventScroll:true})
    window.scrollTo(0,0)
  }
}
async function api(action='state',params={}){
  const options={redirect:'error',credentials:'omit'}
  if(action!=='state') Object.assign(options,{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:state.id,...params})
  })
  const r=await fetch('/api/'+action,options)
  const data=await r.json()
  if(data.state||r.ok) state=data.state||data
  if(!r.ok) throw Error(data.error)
}
function resetInput(){
  if(rule()) raw=pretty(sample(rule(),state.trial.pending.find(k=>Object.hasOwn(rule().mapping,k))||state.trial.enabled[0]||choices(rule())[0]))
  advanced=false
}
async function record(reply,body,path){
  const text=await reply.text()
  const rejected=!reply.headers.has('X-Tier-Zero-Route')
  const scan=state.id
  await api()
  if(scan!==state.id) throw Error('Scan changed. Review the new scan.')
  exchange={path,raw:body,status:reply.status,body:text,rejected,
    message:rejected?JSON.parse(text).error?.message:''}
}
async function run(action){
  if(busy){if(action==='disable') queuedOff=true;return}
  if(['send','compare'].includes(action)&&state.remote&&!confirm('Send one request that may reach Fireworks Auto using the private process budget?')) return
  const previous=state?.trial.last
  const payload=raw
  busy=true
  $('main').setAttribute('aria-busy','true')
  $('#status').textContent=['compare','send'].includes(action)?'Waiting for the response…':''
  exchange=null
  try{
    if(action==='state'||action==='refresh') {
      await api()
      resetInput()
    }else if(action==='new'||action==='disable'){
      await api('disable')
      selecting=action==='new'
      resetInput()
    }else if(['scan','parcel','needle','rescan'].includes(action)){
      await api('scan',action==='scan'?{path:folder}:action==='rescan'?{rescan:true}:{example:action})
      selecting=false
      labels=''
      resetInput()
    }else if(action==='test'){
      await api('examples',state.labeled?{}:{labels:JSON.parse(labels)})
      resetInput()
    }else if(action==='compare'||action==='send'){
      if(action==='compare') await api('shadow')
      if(!queuedOff) await record(await send(payload,state.id,state.remote),payload,'/v1/responses')
    }else if(action==='enable'){
      await api('enable',{approved:true,status:previous.input})
      resetInput()
      if(!state.remote&&!queuedOff) await record(await checkLocal(raw,state.id),raw,'/v1/local-check')
    }
    render()
  }catch(e){
    if(state) render()
    $('#error').textContent=e.message
  }finally{
    $('#status').textContent=''
    busy=false
    $('main').removeAttribute('aria-busy')
    if(queuedOff){queuedOff=false;run('disable')}
  }
}
async function copy(){
  const el=$('#snippet')
  try{
    await navigator.clipboard.writeText(el.textContent)
    $('#copied').textContent='Python copied'
  }catch{
    if(!el.isConnected)return
    el.focus()
    window.getSelection().selectAllChildren(el)
    $('#copied').textContent='Text selected. Use your copy shortcut.'
  }
}
function edit(){
  // A previously matched response cannot approve an edited request.
  if($('.approval')){
    $('.approval').remove()
    $('h1').textContent='Compare another status'
    $('.intro').textContent='The answer below is from the previous request. Compare your new selection to continue.'
  }
  document.querySelectorAll('[data-value]').forEach(el=>el.setAttribute('aria-pressed',String(raw===pretty(sample(rule(),el.dataset.value)))))
}
$('#off').onclick=()=>run('disable')
document.addEventListener('submit',e=>{e.preventDefault();run('scan')})
document.addEventListener('input',e=>{
  if(e.target.id==='path') folder=e.target.value
  if(e.target.id==='labels') labels=e.target.value
  if(e.target.id==='body'){raw=e.target.value;advanced=true;edit()}
})
document.addEventListener('click',e=>{
  const b=e.target.closest('button')
  if(!b||busy||b.disabled) return
  const d=b.dataset
  if(d.action==='copy') return copy()
  if(d.action) return run(d.action)
  if(d.value!=null||d.json!=null){
    advanced=d.json!=null
    raw=advanced?d.json:pretty(sample(rule(),d.value))
    $('#body').value=raw
    $('#advanced').open=advanced
    edit()
  }
})
run('state')
