"""No credentials. Mock HTTPS in memory before any transport invocation."""
import json
import socket
import ssl
import unittest
from unittest.mock import patch
from http.client import HTTPConnection

import fireworks_transport as ft
from legacy_server import make_server
import wire


class PrivateTests(unittest.TestCase):
    def setUp(self):
        fake=patch.object(ft,'HTTPSConnection')
        self.https=fake.start()
        self.addCleanup(fake.stop)
        self.conn=self.https.return_value
        self.reply=self.conn.getresponse.return_value
        self.reply.status=200
        self.reply.getheader.side_effect=lambda k,*args:'application/json' if k=='Content-Type' else None
        self.reply.read.return_value=wire.encode(wire.envelope('Ready for pickup','test','test'))
        self.body=dict(input='at_counter',instructions=ft.INSTRUCTIONS,model='auto',store=False,stream=False)
        self.raw=wire.encode(self.body)
        self.transport=ft.Fireworks(2,None)

    def test_denied_without_private_input_and_closed_payload(self):
        for limit in [0,4,True]:
            with self.assertRaises(ValueError):
                ft.Fireworks(limit,None)
        self.assertEqual(self.transport.send(self.raw,'application/json')[0],403)
        with patch.object(self.transport,'_headers',return_value={}):
            for delta in [dict(input='shipped'),dict(tools=[]),dict(stream=True),
                          dict(store=0),dict(model='other'),dict(instructions='other')]:
                bad=wire.encode(dict(self.body,**delta))
                self.assertEqual(self.transport.send(bad,'application/json')[0],403)
        self.https.assert_not_called()
        self.assertEqual(self.transport.remaining,2)

    def test_fixed_tls_budget_no_redirect_or_retry(self):
        with patch.object(self.transport,'_headers',return_value={}):
            self.reply.status=307
            self.assertEqual(self.transport.send(self.raw,'application/json')[0],502)
            self.assertEqual(self.conn.request.call_count,1)
            args,kwargs=self.https.call_args
            self.assertEqual(args,('api.fireworks.ai',443))
            self.assertTrue(kwargs['context'].check_hostname)
            self.assertEqual(kwargs['context'].verify_mode,ssl.CERT_REQUIRED)
            self.assertEqual(self.conn.request.call_args.args[0:2],('POST','/inference/v1/responses'))
            self.assertEqual(json.loads(self.conn.request.call_args.args[2]),self.body)
            self.conn.request.side_effect=socket.timeout()
            self.assertEqual(self.transport.send(self.raw,'application/json')[0],504)
            self.assertEqual(self.transport.send(self.raw,'application/json')[0],429)
            self.assertEqual(self.conn.request.call_count,2)
            self.assertEqual(self.transport.attempts,2)

    def test_offline_private_contract_and_process_budget_across_scans(self):
        import threading
        srv=make_server(0,private_transport=self.transport)
        threading.Thread(target=srv.serve_forever,args=(0.02,),daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        app=srv.console
        def send(payload,target,path='/v1/responses'):
            con=HTTPConnection('127.0.0.1',srv.server_port,timeout=5)
            try:
                con.request('POST',path,payload,{'Content-Type':'application/json',
                    'X-Tier-Zero-Rule':app.id,'X-Tier-Zero-Target':target,'X-Tier-Zero-Contract':wire.CONTRACT})
                reply=con.getresponse()
                reply.read()
                return reply.status
            finally:
                con.close()
        with patch.object(self.transport,'_headers',return_value={}):
            self.assertEqual(send(self.raw,'fireworks-auto','/v1/local-check'),403)
            self.assertEqual(send(self.raw,'loopback','/v1/local-check'),403)
            self.assertEqual(send(self.raw,'loopback'),403)
            self.assertEqual(send(wire.encode(dict(self.body,extra=True)),'fireworks-auto'),403)
            self.https.assert_not_called()
            self.assertEqual(send(self.raw,'fireworks-auto'),200)
            app.change('scan',{'id':app.id,'rescan':True})
            app.change('examples',{'id':app.id})
            self.assertEqual(app.trial.checks['disagreements'],0)
            app.change('shadow',{'id':app.id})
            self.assertEqual(send(self.raw,'fireworks-auto'),200)
            self.assertEqual(app.trial.last['comparison'],'match')
            app.change('enable',{'id':app.id,'approved':True})
            self.assertEqual(send(self.raw,'fireworks-auto'),200)
            self.assertEqual(app.trial.last['route'],'local')
            self.assertEqual(send(self.raw,'fireworks-auto','/v1/local-check'),403)
            self.assertEqual(app.trial.local_checks,0)
            app.change('disable',{'id':app.id})
            self.assertEqual(send(self.raw,'fireworks-auto'),429)
            self.assertEqual(self.conn.request.call_count,2)
            self.assertEqual(app.trial.totals['attempts'],1)
