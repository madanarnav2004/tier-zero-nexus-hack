import gzip
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import public_repo as repo
from test_proxy import ProxyCase

URL = "https://github.com/madanarnav2004/needle-studio"
PICKUP = (repo.BASE / "examples/needle-studio/shop/pickup.py").read_bytes()
SHA = b"9"*40


def tar(*entries):
    data = io.BytesIO()
    with tarfile.open(fileobj=data,mode="w:gz") as archive:
        for path, kind, content in entries:
            entry = tarfile.TarInfo(path)
            entry.type = kind
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return data.getvalue()


class GithubTests(unittest.TestCase):
    def test_only_public_repo_urls(self):
        for url in [None, [], "file:///etc", "github.com/one/two", URL+"/main", URL+"?x",
                    URL+".git", URL+"#x", "https://github.com@elsewhere.com/a/b",
                    "https://github.com/abc/..", "https://github.com/a/%2e", "http://github.com/a/b"]:
            with self.assertRaises(ValueError):
                repo.repository(url)
        self.assertEqual(repo.repository(URL), "madanarnav2004/needle-studio")

    def test_tar_rejects_links_specials_and_unsafe_names(self):
        with TemporaryDirectory() as tmp:
            for kind in [tarfile.LNKTYPE, tarfile.SYMTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE]:
                with self.assertRaises(ValueError):
                    repo.unpack(tar(("repo/x",kind,b"")),Path(tmp))
            for path in ["/a/b", "a/../b", "a//b", "a/./b", "a/b\\c", "a/c:d", "a/../.git/x"]:
                with self.assertRaises(ValueError):
                    repo.unpack(tar((path,tarfile.REGTYPE,b"")),Path(tmp))
            for data in [b"x"*(repo.MAX_WIRE+1), gzip.compress(b"x"*(repo.MAX_EXPANDED+1)), b"not gzip"]:
                with self.assertRaises(ValueError):
                    repo.unpack(data,Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_https_anonymous_size_deadline_and_no_redirects(self):
        with patch.object(repo,"HTTPSConnection") as https:
            conn = https.return_value
            reply = conn.getresponse.return_value
            reply.status = 404
            with self.assertRaisesRegex(ValueError, "Private repos need GitHub sign-in."):
                repo.head(URL)
            self.assertEqual(https.call_args.args, ("api.github.com",443))
            self.assertTrue(https.call_args.kwargs["context"].check_hostname)
            self.assertNotIn("Authorization",conn.request.call_args.kwargs["headers"])
            reply.status = 302
            with self.assertRaises(ValueError):
                repo.head(URL)
            self.assertEqual(conn.request.call_count, 2)
            reply.getheader.side_effect = lambda name,default=None:default
            reply.status = 200
            reply.read1.return_value = b"x"*81
            with self.assertRaises(ValueError):
                repo.head(URL)
            reply.read1.side_effect = TimeoutError()
            with self.assertRaisesRegex(ValueError,"timed out"):
                repo.head(URL)

    def test_snapshot_deleted_even_after_failure(self):
        seen = []
        def fail(path):
            seen.append(Path(path))
            raise ValueError("scan")
        raw = tar(("root/shop/pickup.py",tarfile.REGTYPE,PICKUP))
        with patch.object(repo, "get",side_effect=[SHA,raw]), self.assertRaises(ValueError):
            repo.inspect(URL,fail)
        self.assertFalse(seen[0].exists())


class ScanTests(ProxyCase):
    def test_real_scanner_in_subprocess_over_http(self):
        raw = tar(("root/shop/pickup.py",tarfile.REGTYPE,PICKUP),
                  ("root/.env",tarfile.REGTYPE,b"should never appear"),
                  ("root/orders.html",tarfile.REGTYPE,b"Desk"))
        with patch.object(repo, "get", side_effect=[SHA,raw]) as get:
            code, _, body = self.send(json.dumps({"url":URL}), "/api/scan")
        self.assertEqual(code,200,body)
        data = json.loads(body)
        self.assertEqual(data["remaining"],3)
        self.assertEqual(data["report"]["candidate"]["function"],"describe_pickup")
        self.assertEqual(data["report"]["paths"],["shop/pickup.py","orders.html"])
        self.assertNotIn(b"should never appear",body)
        self.assertEqual(get.call_args.args[0],"codeload.github.com")
        self.assertTrue(get.call_args.args[1].endswith(SHA.decode()))
        self.assertEqual(get.call_args.args[-1],5000000)
        self.assertEqual(self.upstream.calls, [])
