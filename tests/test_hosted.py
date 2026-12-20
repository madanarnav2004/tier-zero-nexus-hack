from email.message import Message
import os
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from hosted import CloudLedger, HostedHandler, Snapshot
from routing import Console


class HostedTests(unittest.TestCase):
    def test_identity_and_cloud_headers_never_reach_fireworks(self):
        handler = object.__new__(HostedHandler)
        handler.path = "/v1/responses"
        handler.error = Mock()
        headers = handler.headers = Message()
        headers["Host"] = "tier-zero-nexus-123.asia-south1.run.app"
        headers["Authorization"] = "Bearer test-sentinel"
        self.assertFalse(handler.allowed())
        headers["X-Serverless-Authorization"] = "Bearer google-sentinel"
        headers["X-Goog-Authenticated-User-Email"] = "test@example.org"
        headers["X-Forwarded-For"] = "127.0.0.1"
        headers["Cookie"] = "test"
        self.assertTrue(handler.allowed())
        self.assertEqual(set(headers),{"Authorization","Host"})
        headers["X-Serverless-Authorization"] = "Bearer google-sentinel"
        headers.replace_header("Authorization","Bearer eyJidentity")
        self.assertFalse(handler.allowed())
        handler.path="/api/state"
        self.assertTrue(handler.allowed())
        headers["Origin"] = "https://example.org"
        self.assertFalse(handler.allowed())

    def test_persistent_generation_and_conflict(self):
        storage=Snapshot("tier-zero-private")
        with patch.object(storage,"request",return_value=(404,None,b"")):
            self.assertIsNone(storage.load())
        with patch.object(storage,"request",return_value=(200,None,b'{"generation":"321"}')) as post:
            storage.save(b"first")
            self.assertIn("ifGenerationMatch=0",post.call_args.args[1])
        self.assertEqual(storage.generation,"321")
        with patch.object(storage,"request",return_value=(412,None,b"")) as post:
            with self.assertRaises(OSError):
                storage.save(b"second")
            self.assertIn("ifGenerationMatch=321",post.call_args.args[1])
            post.assert_called_once()
        with patch.object(storage,"request",return_value=(200,"21",b"not sqlite")):
            with self.assertRaises(OSError):
                storage.load()

    def test_cold_start_restores_separate_database_and_stops_on_failed_write(self):
        snapshot = Mock()
        snapshot.load.return_value = None
        with tempfile.TemporaryDirectory() as directory:
            first = CloudLedger(Path(directory)/"first", snapshot)
            session = Console(first).state()
            snapshot.save.assert_called_once()
            first.close()
            snapshot.load.return_value = snapshot.save.call_args.args[0]
            second = CloudLedger(Path(directory)/"second",snapshot)
            console = Console(second)
            self.assertEqual(session,console.state())
            snapshot.save.side_effect = OSError("storage unavailable")
            with self.assertRaises(OSError):
                console.change("reset",{"id":session["id"]})
            self.assertTrue(second.stale)
            with self.assertRaises(OSError):
                console.state()
            second.close()


class LinkTests(unittest.TestCase):
    def test_explicit_cloud_destination_only(self):
        from deploy import link
        with patch.dict(os.environ, {}, clear=True), patch.object(link.subprocess, "check_output") as cli:
            for name in ("TIER_ZERO_PROJECT", "TIER_ZERO_REGION"):
                with self.assertRaises(ValueError):
                    link.destination()
                os.environ[name] = {"TIER_ZERO_PROJECT":"test-project","TIER_ZERO_REGION":"test-region"}[name]
            cli.assert_not_called()
            cli.return_value = b"https://tier-zero-nexus-a1-b2.a.run.app\n"
            self.assertEqual(link.destination(), ("test-project","tier-zero-nexus-a1-b2.a.run.app"))
            self.assertIn("--project=test-project", cli.call_args.args[0])
            self.assertIn("--region=test-region", cli.call_args.args[0])
            for url in (b"http://tier-zero-nexus-123.test.run.app", b"https://other-123.test.run.app",
                        b"https://tier-zero-nexus-123.test.run.app.invalid", b"https://x.invalid/"):
                cli.return_value = url
                with self.assertRaises(ValueError):
                    link.destination()

    def test_deploy_requires_env_and_stages_only_allowed_files(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory)/"gcloud"
            cli.write_text('''#!/bin/sh
set -eu
for arg do
    echo "$arg"
    case "$arg" in --source=*) cd "${arg#--source=}" ;; esac
done
find . -type f
''')
            cli.chmod(0o700)
            env = dict(PATH=directory+os.pathsep+os.defpath, TIER_ZERO_PROJECT="test-project",
                       TIER_ZERO_REGION="test-region",TIER_ZERO_BUCKET="test-bucket",
                       TIER_ZERO_SERVICE_ACCOUNT="runtime@test-project.iam.gserviceaccount.com")
            def run(config):
                return subprocess.run(["/bin/sh", str(root/"deploy/cloud-run.sh")], env=config,
                                      text=True, capture_output=True)
            for key in set(env)-{"PATH"}:
                result = run(dict(env, **{key:""}))
                self.assertNotEqual(result.returncode,0)
                self.assertFalse(result.stdout)
            self.assertNotEqual(run(dict(env, TIER_ZERO_BUCKET="b,OTHER=value")).returncode,0)
            result = run(env)
            self.assertEqual(result.returncode,0,result.stderr)
            for arg in ("--project=test-project","--region=test-region","--no-allow-unauthenticated",
                        "--service-account="+env["TIER_ZERO_SERVICE_ACCOUNT"],
                        "--set-env-vars=TIER_ZERO_BUCKET=test-bucket","./web/fonts/Instrument.woff2",
                        "./web/fonts/DM.woff2","./web/fonts/Plex.woff2"):
                self.assertIn(arg, result.stdout.splitlines())
            for omitted in (".env","sqlite","examples/","tests/","docs/"):
                self.assertNotIn(omitted,result.stdout)

    def test_protected_link_keeps_both_credentials_separate(self):
        from deploy import link
        from http.client import HTTPConnection
        from test_proxy import running
        with patch.object(link,"destination",return_value=("test-project","tier-zero-nexus-123.test.run.app")), \
                running(link.LocalLink(("127.0.0.1",0),link.Link)) as srv, \
                patch.object(link,"HTTPSConnection") as https, \
                patch.object(link.subprocess,"check_output",return_value=b"identity") as token:
            reply = https.return_value.getresponse.return_value
            reply.status = 200
            reply.headers = Message()
            reply.headers["X-Serverless-Authorization"] = "sensitive"
            reply.read1.side_effect = [b"ok",b""]
            client = HTTPConnection("127.0.0.1",srv.server_port,timeout=4)
            client.request("POST","/v1/responses",b"body",{"Authorization":"Bearer caller","Cookie":"unknown"})
            res=client.getresponse()
            self.assertEqual(res.read(),b"ok")
            self.assertIsNone(res.getheader("X-Serverless-Authorization"))
            client.close()
            token.assert_called_once()
            self.assertIn("--project=test-project",token.call_args.args[0])
            https.assert_called_once_with("tier-zero-nexus-123.test.run.app", timeout=100)
            headers=https.return_value.request.call_args.args[3]
            self.assertEqual(headers["Authorization"],"Bearer caller")
            self.assertEqual(headers["X-Serverless-Authorization"],"Bearer identity")
            self.assertNotIn("Cookie",headers)
