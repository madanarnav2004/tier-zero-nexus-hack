import json
import unittest
from unittest.mock import patch

from github_signin import Device, private_scan
from test_proxy import ProxyCase
from test_public_repo import PICKUP, SHA, URL, tar, tarfile

DEVICE = {"device_code":"x"*40, "user_code":"ABCD-EFGH", "expires_in":60, "interval":5}
APPROVAL = {"access_token":"test-sentinel", "refresh_token":"never-return", "token_type":"bearer"}
LOCATION = "https://codeload.github.com/madanarnav2004/needle-studio/legacy.tar.gz/"+SHA.decode()+"?token=temporary"
ARCHIVE = tar(("root/shop/pickup.py",tarfile.REGTYPE,PICKUP))


class DeviceTests(unittest.TestCase):
    def test_interval_slow_down_denied_and_expiry(self):
        device=Device()
        with patch("github_signin.time.monotonic",return_value=0) as clock, \
                patch("github_signin.exchange",side_effect=[DEVICE,{"error":"authorization_pending"},
                    {"error":"slow_down","interval":10},{"error":"access_denied"},DEVICE]) as exchange:
            start=device.start("one",URL)
            self.assertNotIn(DEVICE["device_code"],json.dumps(start))
            self.assertEqual(device.poll("one",start["ticket"]),{"wait":5})
            exchange.assert_called_once()
            for t,wait in [(5,5),(10,10),(18,10)]:
                clock.return_value=t
                self.assertEqual(device.poll("one",start["ticket"]),{"wait":wait})
            self.assertEqual(exchange.call_count,3)
            clock.return_value=21
            with self.assertRaises(ValueError):
                device.poll("one",start["ticket"])
            start=device.start("one",URL)
            clock.return_value=82
            device.expire()
            self.assertIsNone(device.pending)
            with self.assertRaises(ValueError):
                device.poll("one",start["ticket"])

    def test_only_follow_signed_location_on_pinned_origin_repo_and_commit(self):
        for location in (LOCATION.replace("https","http"),LOCATION.replace("github.com","github.com.evil"),
                         LOCATION.replace("mada","wrong"),LOCATION.replace("999","888"),
                         LOCATION.replace("https://","https://evil@"),LOCATION+"#anything"):
            with patch("public_repo.get",side_effect=[SHA,location]) as get, self.assertRaises(ValueError):
                private_scan(URL,"test-sentinel")
            self.assertEqual(get.call_count,2)


class DeviceIntegration(ProxyCase):
    def post(self,name,data,status=200):
        code,_,raw=self.send(json.dumps(data),"/api/github/"+name)
        self.assertEqual(code,status,raw)
        for marker in (b"test-sentinel",b"temporary",b"never-return",DEVICE["device_code"].encode()):
            self.assertNotIn(marker,raw)
            self.assertNotIn(marker,self.path.read_bytes())
        return json.loads(raw)

    def test_single_scan_no_token_in_state_archive_request_or_database(self):
        sid=self.console.state()["id"]
        with patch("github_signin.exchange",side_effect=[DEVICE,APPROVAL]), \
                patch("public_repo.get",side_effect=[SHA,LOCATION,ARCHIVE]) as get:
            start=self.post("start",dict(id=sid,url=URL))
            self.post("poll",dict(id=sid,ticket="wrong"),400)
            self.proxy.github.pending["due"]=0
            state=self.post("poll",dict(id=sid,ticket=start["ticket"]))
            self.assertTrue(state["report"]["authenticated"])
            self.assertEqual(state["report"]["candidate"]["function"],"describe_pickup")
            self.assertIsNone(self.proxy.github.pending)
            self.assertEqual(get.call_args_list[0].kwargs["bearer"],"test-sentinel")
            self.assertEqual(get.call_args_list[1].kwargs["bearer"],"test-sentinel")
            self.assertEqual(get.call_args_list[2].args[0],"codeload.github.com")
            self.assertFalse(get.call_args_list[2].kwargs)
            self.post("poll",dict(id=sid,ticket=start["ticket"]),400)
            self.assertEqual(self.proxy.remaining,3)
            self.assertEqual(self.upstream.calls,[])
