"""Responses contract, offline decisions, loopback transport and route state."""
import json
import socket
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

PATH = '/inference/v1/responses'
CONTRACT = 'label-text-v1'
PICKUP = json.loads(Path(__file__).with_name('pickup-cases.json').read_text())


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate property')
        result[key] = value
    return result


def invalid(value):
    raise ValueError('Nonfinite constant')


def parse(raw):
    return json.loads(raw.decode('utf8'), object_pairs_hook=unique, parse_constant=invalid)


def encode(body):
    return json.dumps(body, separators=(',', ':')).encode()


def envelope(text, name, serial):
    """Text-only, stateless test response. No token or usage assertions."""
    return {'id': 'resp_' + serial, 'object': 'response', 'created_at': int(time.time()),
            'model': name, 'status': 'completed', 'error': None, 'incomplete_details': None,
            'output': [{'id': 'msg_' + serial, 'type': 'message', 'role': 'assistant',
                        'status': 'completed', 'content': [
                            {'type': 'output_text', 'text': text, 'annotations': []}]}]}


def single_text(raw):
    """Refuse to compare partial, mixed, tool, multi-message or annotated outputs."""
    try:
        obj = parse(raw)
        if (type(obj) is not dict or set(obj) - {'id','model','object','created_at','status',
                'error','incomplete_details','output','usage'} or type(obj.get('created_at')) is not int
                or ('usage' in obj and obj['usage'] is not None and type(obj['usage']) is not dict)
                or not obj.get('model') or not obj.get('id') or obj['object'] != 'response' or obj['status'] != 'completed'
                or obj.get('error') is not None or obj.get('incomplete_details') is not None
                or not isinstance(obj['model'], str) or not isinstance(obj['id'], str)
                or type(obj['output']) is not list or len(obj['output']) != 1):
            return
        msg = obj['output'][0]
        if (type(msg) is not dict or not isinstance(msg.get('id'),str) or not msg.get('id')
                or msg['type'] != 'message' or msg['role'] != 'assistant' or msg['status'] != 'completed'
                or set(msg) - {'type','role','status','content','id'}
                or type(msg['content']) is not list or len(msg['content']) != 1):
            return
        part = msg['content'][0]
        if (part['type'] == 'output_text' and type(part['text']) is str and part['text'].strip()
                and part.get('annotations', []) == [] and not set(part) - {'type','text','annotations'}):
            return part['text']
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return


def request(rule, value):
    return dict(model=rule['model'], instructions=rule['instructions'], input=value,
                store=False, stream=False)


def decide(rule, body):
    if type(body) is not dict or set(body) != {'model','instructions','input','store','stream'}:
        return None, 'Unexpected or missing fields'
    if body['store'] is not False or body['stream'] is not False:
        return None, 'Only stateless non-streaming requests qualify'
    if body['model'] != rule['model'] or body['instructions'] != rule['instructions']:
        return None, 'Model or instructions changed'
    if type(body['input']) is not str or body['input'] not in rule['mapping']:
        return None, 'No exact input match'
    return rule['mapping'][body['input']], 'Exact label request'


def reference_keys(cases):
    return {status for _,status,expected in cases if expected is not None}


def rejects(body):
    return (type(body) is not dict or not {'model','instructions','input'} <= body.keys()
            or body.get('stream') is True or 'background' in body)


def examples(rule, parcel, custom=None, remote=False):
    """Expected actions are specified independently of the decision under test."""
    keys = set(rule['mapping'])
    if keys == reference_keys(PICKUP):
        cases = PICKUP
    elif keys == reference_keys(parcel):
        cases = parcel
    elif (isinstance(custom,dict) and set(custom) == keys
          and all(type(x) is str and 0 < len(x) <= 48 for x in custom.values())):
        cases = [('provided',k,v) for k,v in custom.items()]
    else:
        raise ValueError('Supply one independent expected label for every status.')
    tests = [(kind,request(rule,inp),'local' if label is not None else 'forward',label)
             for kind,inp,label in cases]
    sample = cases[0][1]
    base = request(rule,sample)
    for kind, delta in [
        ('unknown',{'input':'?'}), ('case',{'input':sample.upper()}),
        ('ambiguous',{'input':sample+' or another'}), ('invalid',{'input':None}),
        ('conflict',{'override':'different'}), ('changed prompt',{'instructions':'Summarize'}),
        ('other model',{'model':'different'}), ('format',{'text':{'format':{'type':'json_object'}}}),
        ('storage',{'store':True}), ('tool',{'tools':[]})]:
        if not any(encode(body) == encode(dict(base,**delta)) for _,body,_,_ in tests):
            tests.append((kind,dict(base,**delta),'forward',None))
    tests.append(('stream',dict(base,stream=True),'reject',None))
    for field in ('store','stream'):
        tests.append(('missing '+field,{k:v for k,v in base.items() if k!=field},'forward',None))
    rows = []
    for kind,body,expected,label in tests:
        predicted, reason = decide(rule,body)
        observed = 'local' if predicted is not None else 'forward'
        if rejects(body):
            observed = 'reject'
        if remote:
            from fireworks_transport import permitted
            if expected == 'forward':
                expected = 'reject'
            if not permitted(body):
                observed = 'reject'
        rows.append(dict(kind=kind,body=body,expected=expected,observed=observed,
                         label=label,predicted=predicted,reason=reason,
                         same=predicted==label and observed==expected))
    return dict(rows=rows,disagreements=sum(not r['same'] for r in rows),
                expected={a:sum(r['expected']==a for r in rows) for a in ('local','forward','reject')})


def error(code, detail):
    return code, encode({'error':{'message':detail}}), {'Content-Type':'application/json'}


class Loopback:
    """Only a process-owned loopback listener. No credentials, redirects or retries."""
    remote = False
    remaining = None

    def __init__(self, listener):
        self.attempts = 0
        self.listener = listener
        self.timeout = 0.6

    def send(self, raw, content_type):
        conn = HTTPConnection('127.0.0.1', self.listener.server_port, timeout=self.timeout)
        try:
            self.attempts += 1
            conn.request('POST', PATH, raw, {'Content-Type':content_type, 'Accept':'application/json'})
            reply = conn.getresponse()
            data = reply.read(65537)
            if len(data) > 65536 or (reply.getheader('Content-Length') is not None
                                      and str(len(data)) != reply.getheader('Content-Length')):
                return error(502,'Invalid or oversized upstream response')
            headers = {k:reply.getheader(k) for k in ('Content-Type','X-Request-Id','Retry-After')
                       if reply.getheader(k)}
            return reply.status, data, headers
        except socket.timeout:
            return error(504,'Local upstream timed out')
        except (OSError,HTTPException):
            return error(502,'Local upstream unavailable')
        finally:
            conn.close()


class Trial:
    def __init__(self):
        self.mode = 'off'
        self.checks = self.last = None
        self.pending = set()
        self.matched = set()
        self.enabled = set()
        self.disputes = {}
        self.rejects = 0
        self.local_checks = 0
        self.totals = dict(sent=0,local=0,attempts=0,successes=0,upstream=0,
                           shadow=0,compared=0,mismatches=0,errors=0)

    def invalidate(self):
        self.mode = 'off'
        self.checks = self.last = None
        self.matched.clear()
        self.enabled.clear()

    def block_reason(self):
        if not self.pending:
            return ''
        return ('The answers differed for ' + ', '.join(sorted(self.pending)) +
                '. Routing is off. Resolve the difference, test again and compare each disputed status.')

    def state(self):
        return dict(mode=self.mode,block=self.block_reason(),pending=sorted(self.pending),
                    enabled=sorted(self.enabled),disputes=self.disputes.copy(),
                    rejects=self.rejects,localChecks=self.local_checks,
                    matched=sorted(self.matched),checks=self.checks,last=self.last,totals=self.totals.copy())

    def candidate(self, app, body, opted_in):
        if self.mode == 'off':
            return None, 'Routing is off.'
        if not app.fresh():
            return None, app.notice
        if not opted_in:
            return None, 'Missing or different output contract or scan'
        return decide(app.report['candidate'],body)

    def eligible(self, value, predicted):
        return (self.mode == 'local' and not self.pending and predicted is not None
                and value in self.enabled and value in self.matched
                and self.checks is not None and not self.checks['disagreements'])

    def local_answer(self, text):
        self.totals['sent'] += 1
        self.totals['local'] += 1
        payload = envelope(text,'tier-zero-local','local_'+str(self.totals['sent']))
        return 200, encode(payload), {'Content-Type':'application/json'}

    def check_only(self, app, body, opted_in):
        """No upstream parameter, retry or fallback. Even an inactive route must reject."""
        if app.remote or self.mode != 'local':
            return error(409,'Local check unavailable. Nothing was forwarded.')
        predicted,reason = self.candidate(app, body, opted_in)
        if not self.eligible(body.get('input'),predicted):
            return error(409,app.notice or 'Input is not approved. Nothing was forwarded.')
        self.local_checks += 1
        self.last = dict(mode='local',route='local',reason=reason,status=200,upstream=0,
                         attempts=0,predicted=predicted,actual=None,comparison=None,
                         upstreamSuccess=False,input=body['input'],checkOnly=True)
        return self.local_answer(predicted)

    def route(self, app, raw, body, opted_in, content_type, upstream):
        mode = self.mode
        value = body.get('input')
        predicted,reason = self.candidate(app,body,opted_in)
        local = self.eligible(value,predicted)
        if mode == 'local' and predicted is not None and not local:
            reason = 'This status is outside the active lookup.'
        before = upstream.listener.received if upstream.listener else 0
        start = upstream.attempts
        comparison = actual = None
        if local:
            status, data, headers = self.local_answer(predicted)
        else:
            self.totals['sent'] += 1
            if upstream.remote and app.notice:
                status, data, headers = error(403,'Source is no longer current')
            else:
                status, data, headers = upstream.send(raw,content_type)
            if status == 200 and headers.get('Content-Type','').split(';')[0] == 'application/json':
                actual = single_text(data)
            if upstream.attempts == start:
                self.rejects += 1
            if actual is not None:
                self.totals['successes'] += 1
            else:
                self.totals['errors'] += upstream.attempts - start
            if mode == 'shadow':
                self.totals['shadow'] += upstream.attempts - start
                if predicted is None or actual is None:
                    comparison = 'not comparable'
                    if predicted is not None:
                        self.matched.discard(value)
                    if actual is None:
                        reason = 'No comparable answer. Check the upstream response and try again.'
                elif not app.fresh():
                    comparison = 'not comparable'
                    reason = app.notice
                else:
                    self.totals['compared'] += 1
                    if predicted != actual:
                        comparison = 'mismatch'
                        self.totals['mismatches'] += 1
                        self.pending.add(value)
                        self.disputes[value] = dict(predicted=predicted,actual=actual)
                        self.invalidate()
                        app.checks = None
                        app.active = False
                        reason = self.block_reason()
                    else:
                        comparison = 'match'
                        reason = 'Both answers match exactly.'
                        self.pending.discard(value)
                        self.disputes.pop(value,None)
                        self.matched.add(value)
        calls = upstream.listener.received - before if upstream.listener else None
        attempts = upstream.attempts - start
        self.totals['attempts'] += attempts
        self.totals['upstream'] += calls or 0
        self.last = dict(mode=mode,route='local' if local else 'upstream',reason=reason,
                         status=status,upstream=calls,attempts=attempts,predicted=predicted,
                         actual=actual,comparison=comparison,upstreamSuccess=actual is not None,
                         input=value if predicted is not None else None)
        return status,data,headers
