import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from engine import Console, CASES
from scanner import scan, MAX_FILE

FIXTURE = Path(__file__).resolve().parent / "legacy" / "parcel-shop"
from legacy_server import make_server

SOURCE = (FIXTURE / 'labels.py').read_text()
MATCH = dict(status='shipped', task='order_label', locale='en-US')


class SourceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).absolute().parent)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.folder = self.root / 'sample'
        self.folder.mkdir()
        self.file = self.folder / 'main.py'
        self.file.write_text(SOURCE)

    def read(self):
        return scan(str(self.folder))

    def test_evidence(self):
        report = scan(str(FIXTURE))
        self.assertFalse(report['problems'])
        self.assertEqual(report['files'], 2)
        self.assertEqual(report['findings'], [['returns.py', 3, 'Unsupported call shape']])
        c = report['candidate']
        self.assertEqual((c['path'], c['line']), ('labels.py', 11))
        self.assertEqual(c['rows'][1], [4, 'shipped', 'On its way'])

    def test_read_only_no_execution(self):
        marker = self.root / 'executed'
        (self.folder / 'evil.py').write_text(f'open({str(marker)!r}, "w").close()')
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.folder.iterdir()}
        before = snapshot()
        app = Console()
        app.load(str(self.folder))
        app.change('check', {'id':app.id})
        app.change('approve', {'id':app.id, 'approved':True})
        self.assertEqual(app.serve(MATCH)['route'], 'Tier 0')
        self.assertFalse(marker.exists())
        self.assertEqual(before, snapshot())

    def test_links_and_secrets(self):
        other = self.root / 'outside'
        other.mkdir()
        (other / 'extra.py').write_text(SOURCE)
        (self.folder / 'link.py').symlink_to(other / 'extra.py')
        (self.folder / 'dir').symlink_to(other, target_is_directory=True)
        os.link(other / 'extra.py', self.folder / 'hard.py')
        (self.folder / 'secrets.py').write_text(SOURCE)
        (self.folder / '.env').write_text('PRIVATE')
        (self.folder / 'example.py').write_text('password="SENTINEL"\n'+SOURCE)
        r = self.read()
        self.assertNotIn('SENTINEL',json.dumps(r))
        self.assertFalse(r['problems'])
        self.assertEqual(r['skipped'], {'excluded':2,'link or special':3,'sensitive content':1})
        with self.assertRaises(OSError):
            scan(str(self.folder / 'dir'))
        with self.assertRaises(OSError):
            scan(str(self.folder / 'dir' / 'sub'))

    def test_conflicting_modules(self):
        extra = self.folder / 'extra.py'
        extra.write_text(SOURCE)
        self.assertIsNone(self.read()['candidate'])
        extra.write_text("ORDER_LABELS = {'shipped':'Delayed'}")
        self.assertTrue(self.read()['problems'])

    def test_reject_near_misses(self):
        for text in [SOURCE.replace('"processing"', '"shipped"'),
                     SOURCE.replace('input=status', 'input=status.lower()'),
                     SOURCE.replace('input=status', 'input=customer'),
                     SOURCE.replace('On its way','In transit'),
                     SOURCE.replace('On its way','Cancelled'),
                     SOURCE.replace('gpt-4.1-mini','other-model'),
                     SOURCE + '\nORDER_LABELS.clear()',
                     SOURCE.replace('client.responses.create','wrapper.invoke')]:
            with self.subTest(text=text):
                self.file.write_text(text)
                r = self.read()
                self.assertIsNone(r['candidate'])
                self.assertTrue(r['findings'])

    def test_bad_syntax_or_limits(self):
        bad = self.folder / 'x.py'
        for source, reason in [('broken(', 'parse error'), ('#' * (MAX_FILE+1), 'oversized')]:
            bad.write_text(source)
            r = self.read()
            self.assertEqual(r['skipped'][reason],1)
            self.assertTrue(r['problems'])
        bad.write_text('x=1')
        for limit in ['MAX_ENTRIES','MAX_TOTAL','MAX_FILES']:
            with patch('scanner.'+limit,1):
                r = self.read()
                self.assertTrue(r['problems'])
                self.assertIn('scan limit reached', r['skipped'])

    def test_disagreement_blocks_approval(self):
        self.file.write_text(SOURCE.replace('Getting ready','TEMP').replace('On its way','Getting ready').replace('TEMP','On its way'))
        app = Console()
        app.load(str(self.folder))
        app.change('check', {'id': app.id})
        self.assertEqual(app.checks['disagreements'],2)
        with self.assertRaises(ValueError):
            app.change('approve', {'id':app.id, 'approved':True})
        self.assertFalse(app.active)

    def test_source_drift_fails_closed(self):
        app = Console()
        app.load(str(self.folder))
        data = {'id':app.id,'approved':True}
        app.change('check',data)
        app.change('approve',data)
        self.file.write_text(SOURCE+'\n# changed')
        reply = app.serve(MATCH)
        self.assertEqual(reply['downstream'],1)
        self.assertFalse(app.active)
        self.assertIsNone(app.checks)
        with self.assertRaises(ValueError):
            app.change('approve',data)

    def test_stale_approval_and_failed_rescan(self):
        app = Console()
        app.load(str(self.folder))
        ident = app.id
        app.change('check',{'id':ident})
        app.change('approve',{'id':ident,'approved':True})
        with self.assertRaises(ValueError):
            app.load(str(self.folder / 'missing'))
        self.assertFalse(app.active)
        self.assertIsNone(app.report)
        with self.assertRaises(ValueError):
            app.change('approve', {'id': ident,'approved': True})


class LiveTests(unittest.TestCase):
    def setUp(self):
        srv = self.server = make_server(0, legacy_tests=True)
        worker = threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.01),daemon=True)
        worker.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.ident = srv.console.id

    def call(self, path, data, status=200, **headers):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=8)
        raw = data if type(data) == bytes else json.dumps(data)
        try:
            conn.request('POST',path,raw,headers={'Content-Type':'application/json',**headers})
            res = conn.getresponse()
            self.assertEqual(res.status,status)
            return json.loads(res.read())
        finally:
            conn.close()

    def enable(self):
        before = self.server.console.state()['counts']
        data = {'id':self.ident,'approved':True}
        q = self.call('/api/check',data)['checks']
        self.assertEqual((len(q['rows']),q['disagreements'],q['fallbacks'],q['downstream']),(20,0,16,20))
        self.assertTrue(q['complete'])
        self.assertGreater(q['shadowUs'],0)
        state = self.call('/api/approve',data)
        self.assertTrue(state['active'])
        self.assertEqual(state['counts'],before)

    def test_full_corpus_over_http(self):
        self.enable()
        for kind, body, label in CASES:
            with self.subTest(kind=kind,body=body):
                result = self.call('/v1/order-label',body)
                self.assertEqual(result['route'],'Tier 0' if label else 'Local mock')
                self.assertEqual(result['label'],label or 'Manual review')
                self.assertEqual(result['downstream'], int(label is None))
        self.assertEqual(result['counts'],dict(requests=20,hits=4,downstream=16))

    def test_explicit_approval_and_reversal(self):
        data = {'id':self.ident,'approved':True}
        self.call('/api/approve',data,400)
        self.assertEqual(self.call('/v1/order-label',MATCH)['downstream'],1)
        self.call('/api/check',data)
        self.call('/api/approve',{'id':self.ident,'approved':1},400)
        self.assertEqual(self.call('/v1/order-label',MATCH)['downstream'],1)
        self.enable()
        with patch.object(self.server.console.mock, 'invoke', side_effect=AssertionError):
            self.assertEqual(self.call('/v1/order-label',MATCH)['downstream'],0)
        self.call('/api/disable',data)
        self.assertEqual(self.call('/v1/order-label',MATCH)['downstream'],1)

    def test_malformed_input(self):
        self.enable()
        for raw in [b'{"status":"cancelled","status":"shipped","task":"order_label","locale":"en-US"}',
                    b'', b'{', b'NaN', b'\xff', b'['*2000+b']'*2000]:
            self.assertEqual(self.call('/v1/order-label',raw)['route'],'Local mock')
        self.assertEqual(self.call('/v1/order-label',MATCH,**{'Content-Type':'text/plain'})['route'],'Local mock')
        self.call('/v1/order-label',b' ' * 8193,413)

    def test_request_boundary(self):
        self.call('/api/scan',{},403, Origin='https://example.invalid')
        self.call('/api/scan',{},403, Host='example.invalid')
        self.call('/api/scan',{'id':'stale'},400)
        self.call('/api/other',{},404)
