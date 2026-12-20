// The browser opts into the same text-only contract as LabelClient.
export const sample = (rule,input) => ({
  model:rule.model, instructions:rule.instructions, input, store:false, stream:false
})

function request(raw,scan,remote) {
  return {method:'POST', redirect:'error', credentials:'omit',
    headers:{'Content-Type':'application/json', Accept:'application/json',
      'X-Tier-Zero-Contract':'label-text-v1','X-Tier-Zero-Rule':scan,
      'X-Tier-Zero-Target':remote?'fireworks-auto':'loopback'},
    body:raw}
}

// Only for an explicit user send.
export const send = (raw,scan,remote) => fetch('/v1/responses',request(raw,scan,remote))
// This endpoint has no fallback or upstream transport.
export const checkLocal = (raw,scan) => fetch('/v1/local-check',request(raw,scan,false))
