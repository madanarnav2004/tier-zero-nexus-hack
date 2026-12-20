import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.client import HTTPConnection

from engine import SECOND
from scanner import scan
from legacy_server import make_server
import wire

PICKUP = (Path(SECOND)/'shop'/'pickup.py').read_text()


class ResponsesTests(unittest.TestCase):
    def setUp(self):
        server = self.server = make_server(0)
        threading.Thread(target=server.serve_forever,args=(0.02,),daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.stub = server.transport.listener
        self.stub.capture = True
        self.app = server.console
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).absolute().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'desk.py'
        self.source.write_text(PICKUP)

    def post(self,path,raw,code=200,headers=None):
        conn = HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        try:
            conn.request('POST',path,raw,{'Content-Type':'application/json',**(headers or {})})
            result = conn.getresponse()
            data = result.read()
            self.assertEqual(result.status,code,data[:180])
            return data,dict(result.getheaders())
        finally:
            conn.close()

    def control(self,action,code=200,**fields):
        raw = wire.encode(dict(id=self.app.id,**fields))
        return json.loads(self.post('/api/'+action,raw,code)[0])

    def send(self,status='shipped',code=200,headers=None,**override):
        c = self.app.report['candidate']
        # Reconstruct independently, as a consumer would. Keep distinctive whitespace.
        obj = dict(model=c['model'],instructions='Return only the exact label from '+repr(c['mapping'])+'.',
                   input=status,stream=False,store=False)
        obj.update(override)
        raw = (json.dumps(obj,indent=3)+'\n').encode()
        before = self.stub.received
        data,meta = self.post('/v1/responses',raw,code,{
            'X-Tier-Zero-Contract':'label-text-v1','X-Tier-Zero-Rule':self.app.id,**(headers or {})})
        if code==400:
            self.assertEqual(before,self.stub.received)
            return
        self.assertEqual(meta['X-Tier-Zero-Upstream'],str(self.stub.received-before))
        if meta['X-Tier-Zero-Route']=='upstream':
            self.assertEqual(self.stub.received,before+1)
            path,sent,forwarded = self.stub.records[-1]
            self.assertEqual(path,'/inference/v1/responses')
            self.assertEqual(sent,raw)
            self.assertNotIn('X-Tier-Zero-Rule',forwarded)
            if code != 504:
                self.assertEqual(self.stub.responses[-1],(code,data))
                self.assertIn('X-Request-Id',meta)
        else:
            self.assertEqual(self.stub.received,before)
        return data,meta

    def enable(self, *inputs):
        trial=self.control('examples')['trial']
        self.assertEqual(trial['checks']['disagreements'],0)
        self.control('enable',400,approved=True)
        self.control('shadow')
        for value in inputs or ('shipped',):
            self.send(value)
            self.assertEqual(self.app.trial.last['comparison'],'match')
        self.assertEqual(self.control('enable',approved=True)['trial']['mode'],'local')

    def test_automatic_checks_and_single_selected_approval(self):
        for fixture,size in [('needle',23), ('parcel',22)]:
            trial=self.control('scan',example=fixture)['trial']
            self.assertEqual(trial['mode'],'off')
            self.assertEqual(len(trial['checks']['rows']),size)
            self.assertFalse(trial['checks']['disagreements'])
            self.assertEqual(self.stub.received,0)
        self.control('shadow')
        self.send('shipped')
        self.send('delivered')
        self.control('enable',400,status='processing',approved=True)
        t=self.control('enable',status='shipped',approved=True)['trial']
        self.assertEqual(t['enabled'],['shipped'])
        self.send('shipped')
        self.assertEqual(self.stub.received,2)
        self.send('delivered')
        self.assertEqual(self.stub.received,3)
        self.source.write_text(PICKUP.replace('Being made','Different'))
        t=self.control('scan',path=str(self.root))['trial']
        self.assertEqual(t['checks']['disagreements'],1)
        self.control('shadow',400)
        self.control('enable',400,status='at_counter',approved=True)
        self.assertEqual(self.stub.received,3)

    def test_isolated_local_check_can_never_fall_back(self):
        self.control('scan',path=str(self.root))
        body=wire.request(self.app.report['candidate'],'at_counter')
        headers={'X-Tier-Zero-Contract':wire.CONTRACT,'X-Tier-Zero-Rule':self.app.id}
        def check(code=409,meta=headers,**delta):
            before=self.stub.received,self.server.transport.attempts
            response=self.post('/v1/local-check',wire.encode(dict(body,**delta)),code,meta)
            self.assertEqual(before,(self.stub.received,self.server.transport.attempts))
            return response
        check()
        self.enable('at_counter')
        data,meta=check(200)
        self.assertEqual(wire.single_text(data),'Ready for pickup')
        self.assertEqual(meta['X-Tier-Zero-Upstream'],'0')
        self.assertEqual(meta['X-Tier-Zero-Attempts'],'0')
        for delta in [dict(input='collected'),dict(input='?'),dict(input=[]),
                      dict(store=0),dict(stream=0),dict(instructions='Other'),dict(tools=[])]:
            check(**delta)
        check(400,stream=True)
        check(meta={})
        check(meta={**headers,'X-Tier-Zero-Rule':'stale'})
        check(403,meta={**headers,'X-Tier-Zero-Target':'fireworks-auto'})
        self.assertEqual(self.app.trial.rejects,12)
        self.assertEqual(self.app.trial.local_checks,1)
        self.source.write_text(PICKUP+'\n# changed before isolated check\n')
        check()
        self.assertEqual(self.app.trial.mode,'off')
        self.assertTrue(self.app.notice)
        self.assertEqual(self.stub.received,1)

    def test_dispute_evidence_survives_scans_and_isolated_checks(self):
        self.enable('shipped')
        self.control('shadow')
        self.send('processing')
        expected={'processing':dict(predicted='Getting ready',actual='Preparing parcel')}
        for rescan in [False,True]:
            if rescan:
                self.control('scan',rescan=True)
            self.assertEqual(self.app.trial.state()['disputes'],expected)
            body=wire.request(self.app.report['candidate'],'shipped')
            self.post('/v1/local-check',wire.encode(body),409,{
                'X-Tier-Zero-Contract':wire.CONTRACT,'X-Tier-Zero-Rule':self.app.id})
            self.control('enable',400,approved=True,status='shipped')
        self.assertEqual(self.stub.received,2)

    def test_independent_fixture_and_drift(self):
        self.control('scan',path=str(self.root))
        rule=self.app.report['candidate']
        self.assertEqual(rule['line'],7)
        self.assertEqual(rule['source'],PICKUP[PICKUP.index('PICKUP_COPY'):].rstrip())
        self.assertEqual(rule['model'],'auto')
        self.control('examples')
        self.control('shadow')
        self.stub.override = (200,wire.encode(wire.envelope('Being made','stub','cutting')))
        self.send('cutting')
        self.stub.override = None
        self.send('at_counter')
        self.send('collected')
        self.control('enable',approved=True)
        before = self.stub.received
        for value,label in [('cutting','Being made'),('at_counter','Ready for pickup'),('collected','Picked up')]:
            self.assertEqual(wire.single_text(self.send(value)[0]),label)
        self.assertEqual(self.stub.received,before)
        self.source.write_text(PICKUP.replace('Picked up','Collected'))
        self.assertEqual(wire.single_text(self.send('cutting')[0]),'In the workshop')
        self.assertEqual(self.stub.received,before+1)
        self.assertEqual(self.app.trial.mode,'off')
        self.assertIsNone(self.app.trial.checks)
        self.control('enable',400,approved=True)
        self.control('scan',rescan=True)
        self.assertEqual(self.control('examples')['trial']['checks']['disagreements'],1)
        self.control('enable',400,approved=True)

    def test_custom_rule_needs_independent_labels(self):
        self.source.write_text(PICKUP.replace('cutting','stitching'))
        self.control('scan',path=str(self.root))
        self.control('examples',400)
        self.control('enable',400,approved=True)
        self.control('examples',labels=dict(stitching='Being made',at_counter='Ready for pickup',collected='Picked up'))
        self.control('shadow')
        self.stub.override=(200,wire.encode(wire.envelope('Being made','stub','test')))
        self.send('stitching')
        self.stub.override=None
        self.control('enable',approved=True)
        self.assertEqual(wire.single_text(self.send('stitching')[0]),'Being made')
        self.assertEqual(len(self.stub.records),1)

    def test_no_match_or_unsupported(self):
        self.source.write_text('def add(x): return x+1')
        self.assertFalse(scan(str(self.root))['findings'])
        for old,new in [('input=phase','input=other'),('PICKUP_COPY}', 'different}'),
                        ('phase: str','phase'),('output_text','output'),('collected','cutting'),
                        ('model=', 'stream=True, model='),('gateway.responses','different.responses')]:
            self.source.write_text(PICKUP.replace(old,new))
            r=scan(str(self.root))
            self.assertIsNone(r['candidate'])
            self.assertTrue(r['findings'])

    def test_off_local_passthrough_and_disable(self):
        self.send()
        self.control('enable',400,approved=True)
        self.control('examples')
        self.control('enable',400,approved=1)
        self.enable()
        self.assertEqual(wire.single_text(self.send()[0]),'On its way')
        self.assertEqual(self.stub.received,2)
        for args in [dict(status='Shipped'),dict(status='shipped '),dict(status='other'),dict(status='delivered'),
                     dict(status='shipped or cancelled'),dict(status=None,code=422),
                     dict(status=['shipped'],code=422),dict(model='auto'),dict(instructions='Other'),
                     dict(tools=[]),dict(text={'format':{'type':'json_object'}}),dict(store=0),
                     dict(stream=0),dict(store=True),dict(override='cancelled'),dict(previous_response_id='other'),
                     dict(headers={'X-Tier-Zero-Rule':'previous'}),dict(headers={'X-Tier-Zero-Contract':'full'}),
                     dict(headers={'Accept':'text/event-stream'})]:
            with self.subTest(args=args):
                self.send(**args)
                self.assertEqual(self.app.trial.last['upstream'],1)
        self.control('disable')
        self.send()
        self.assertEqual(self.app.trial.last['upstream'],1)
        self.assertEqual(self.app.trial.totals['local'],1)

    def test_observed_mismatch_requires_recheck_and_correct_replay(self):
        self.enable()
        self.send()
        self.control('shadow')
        data,_=self.send('processing')
        self.assertEqual(wire.single_text(data),'Preparing parcel')
        self.assertEqual(self.app.trial.last['comparison'],'mismatch')
        self.assertEqual(self.app.trial.last['predicted'],'Getting ready')
        self.assertEqual(self.app.trial.mode,'off')
        self.assertIsNone(self.app.trial.checks)
        self.assertIn('processing',self.app.trial.block_reason())
        self.control('enable',400,approved=True)
        self.control('approve',404,approved=True)
        self.control('shadow',400)
        self.send()
        self.assertEqual(self.app.trial.totals['local'],1)
        self.control('disable')
        self.control('scan',rescan=True)
        self.control('examples')
        self.control('enable',400,approved=True)
        self.control('shadow')
        self.send()
        self.assertEqual(self.app.trial.last['comparison'],'match')
        self.control('enable',400,approved=True)
        good=wire.envelope('Getting ready','stub','test')
        for bad in [dict(good,status='incomplete'),dict(good,output=good['output']*2),
                    dict(good,error={'message':'failed'}),dict(good,output=[]),
                    dict(good,output=[{'type':'function_call'}]),dict(good,output_text='other')]:
            self.stub.override=(200,wire.encode(bad))
            self.send('processing')
            self.assertEqual(self.app.trial.last['comparison'],'not comparable')
            self.control('enable',400,approved=True)
        self.stub.override=(503,wire.encode(good))
        self.send('processing',503)
        self.assertEqual(self.app.trial.totals['compared'],1)
        self.control('enable',400,approved=True)
        self.stub.override=(200,wire.encode(good))
        self.send('processing')
        self.assertEqual(self.app.trial.mode,'shadow')
        self.assertFalse(self.app.trial.pending)
        self.control('enable',approved=True)
        self.send('processing')
        self.assertEqual(self.app.trial.last['upstream'],0)

    def test_failure_and_timeout(self):
        self.enable()
        _,headers=self.send('!fail',503)
        self.assertEqual(headers['Retry-After'],'1')
        self.control('shadow')
        data,_=self.send('!timeout',504)
        self.assertIn(b'timed out',data)
        self.assertEqual(self.app.trial.last['comparison'],'not comparable')
        self.assertEqual(self.app.trial.totals,dict(sent=3,local=0,attempts=3,successes=1,upstream=3,shadow=2,compared=1,mismatches=0,errors=2))

    def test_wire_limits(self):
        self.enable()
        self.send(stream=True,code=400)
        self.send(background=False,code=400)
        self.post('/v1/responses',b'{"model":"auto","instructions":"x","input":"a","input":"b"}',400)
        self.post('/v1/responses',b'{',400)
        self.post('/v1/responses',b' '*8193,413)
        self.post('/v1/responses?url=ignored',b'{}',404)
        self.assertEqual(self.stub.received,1)

    def test_missing_flags_or_opt_in_never_hit(self):
        self.enable()
        complete=wire.request(self.app.report['candidate'],'shipped')
        for missing in ('store','stream',None):
            raw=wire.encode({k:v for k,v in complete.items() if k!=missing})
            headers=({'X-Tier-Zero-Contract':wire.CONTRACT,'X-Tier-Zero-Rule':self.app.id}
                     if missing else {})
            _,meta=self.post('/v1/responses',raw,headers=headers)
            self.assertEqual(meta['X-Tier-Zero-Route'],'upstream')
            self.assertEqual(self.stub.records[-1][1],raw)
        self.assertEqual(self.stub.received,4)
        self.assertEqual(self.app.trial.totals['local'],0)

    def test_two_disputes_each_require_a_matching_replay(self):
        for status in ('processing','delivered'):
            self.control('examples')
            self.control('shadow')
            self.stub.override=(200,wire.encode(wire.envelope('Different','stub','test')))
            self.send(status)
            self.assertEqual(self.app.trial.mode,'off')
            self.assertFalse(self.app.trial.matched)
        self.assertEqual(self.app.trial.pending,{'processing','delivered'})
        self.control('examples')
        self.control('shadow')
        self.stub.override=None
        self.send('delivered')
        self.assertEqual(self.app.trial.pending,{'processing'})
        self.control('enable',400,approved=True)
        self.stub.override=(200,wire.encode(wire.envelope('Getting ready','stub','replay')))
        self.send('processing')
        self.assertEqual(self.app.trial.mode,'shadow')
        self.assertFalse(self.app.trial.pending)
        self.control('enable',approved=True)
        self.send('delivered')
        self.assertEqual(self.app.trial.last['attempts'],0)

    def test_explicit_client_and_unusable_reply(self):
        from label_client import LabelClient
        self.control('scan',example='needle')
        labels={'cutting':'Being made','at_counter':'Ready for pickup','collected':'Picked up'}
        with self.assertRaises(ValueError):
            LabelClient.connect('other',labels,port=self.server.server_port)
        with self.assertRaises(ValueError):
            LabelClient.connect('auto',labels,port=self.server.server_port,fireworks=True)
        client=LabelClient.connect('auto',labels,port=self.server.server_port)
        self.assertEqual(client.label('at_counter'),'Ready for pickup')
        self.control('examples')
        self.control('shadow')
        self.assertEqual(client.label('at_counter'),'Ready for pickup')
        self.control('enable',approved=True)
        self.assertEqual(client.label('at_counter'),'Ready for pickup')
        self.assertEqual(self.stub.received,2)
        self.assertEqual(client.label('cutting'),'In the workshop')
        self.assertEqual(client.label('unknown'),'Ask the shop')
        self.assertEqual(self.stub.received,4)
        self.control('shadow')
        self.stub.override=(200,b'not JSON')
        with self.assertRaises(ValueError):
            client.label('at_counter')
        self.assertEqual(self.app.trial.last['comparison'],'not comparable')
        self.control('enable',400,approved=True)
        self.assertEqual(self.app.trial.totals['successes'],4)
        self.assertEqual(self.app.trial.totals['attempts'],5)
        self.assertEqual(self.app.trial.totals['mismatches'],0)
        self.assertEqual(self.app.trial.totals['local'],1)
