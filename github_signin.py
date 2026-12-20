"""Optional local-only GitHub Device Flow. One authorization, one snapshot."""
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode, urlsplit
import json
import re
import secrets
import threading
import time

import public_repo as repo

CLIENT_ID = "Iv23lip7ep6jfyMb3PaL"  # Public GitHub App identifier, not a client secret.
EXPIRED = "GitHub sign-in expired. Scan again."
DENIED = "GitHub could not read this repository. Check the app installation."


def exchange(path, **fields):
    conn = HTTPSConnection("github.com",443,timeout=repo.TIMEOUT)
    try:
        conn.request("POST",path,urlencode(dict(client_id=CLIENT_ID,**fields)),
                     {"Accept":"application/json","Content-Type":"application/x-www-form-urlencoded",
                      "User-Agent":"TierZero-local-scan"})
        response = conn.getresponse()
        raw = response.read(16385)
        if response.status == 200 and len(raw)<=16384:
            result = json.loads(raw)
            if type(result) is dict:
                return result
    except (ValueError, HTTPException, OSError, RecursionError):
        pass
    finally:
        conn.close()
    raise ValueError("GitHub sign-in unavailable.")


def private_scan(url, bearer):
    """The API returns one signed, short-lived codeload location. Never persist it."""
    name = repo.repository(url)
    try:
        commit = repo.head(url,bearer=bearer)
        location = repo.get("api.github.com",f"/repos/{name}/tarball/{commit}",
                            "application/vnd.github+json",0,bearer=bearer,archive=True)
        target = urlsplit(location)
        if (target.scheme != "https" or target.netloc != "codeload.github.com" or target.fragment
                or len(location)>4096 or not location.isascii() or any(ord(c)<33 for c in location)
                or target.path.lower() not in (f"/{name.lower()}/legacy.tar.gz/{commit}",
                                               f"/{name.lower()}/tar.gz/{commit}")):
            raise ValueError()
        path = target.path+("?"+target.query if target.query else "")
        raw = repo.get("codeload.github.com",path,"application/octet-stream",repo.MAX_WIRE)
    except (ValueError,TypeError,HTTPException,OSError):
        raise ValueError(DENIED) from None
    report = repo.snapshot(url,name,commit,raw)
    report["authenticated"] = True
    return report


class Device:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None

    def start(self, scan_id, url):
        repo.repository(url)
        result = exchange("/login/device/code")
        if (not re.fullmatch("[A-Za-z0-9-]{6,16}",str(result.get("user_code","")))
                or not re.fullmatch("[A-Za-z0-9_-]{20,128}",str(result.get("device_code","")))):
            raise ValueError("Device authorization unavailable.")
        delay = max(5,int(result.get("interval",5)))
        life = min(900,int(result.get("expires_in",900)))
        ticket = secrets.token_hex(16)
        with self.lock:
            now = time.monotonic()
            self.pending = dict(ticket=ticket,scan=scan_id,url=url,code=result["device_code"],
                                due=now+delay,delay=delay,until=now+life)
        return dict(ticket=ticket,code=result["user_code"],wait=delay)

    def expire(self):
        with self.lock:
            if self.pending and time.monotonic() >= self.pending["until"]:
                self.pending = None

    def poll(self, scan_id, ticket):
        self.expire()
        with self.lock:
            p = self.pending
            if not p or p["ticket"] != ticket or p["scan"] != scan_id:
                raise ValueError(EXPIRED)
            if time.monotonic() < p["due"]:
                return {"wait":p["delay"]}
            self.pending = None
        result = exchange("/login/oauth/access_token", device_code=p["code"],
                          grant_type="urn:ietf:params:oauth:grant-type:device_code")
        if result.get("error") in ("authorization_pending","slow_down"):
            if result["error"] == "slow_down":
                p["delay"] = max(p["delay"]+5, int(result.get("interval",0)))
            p["due"] = time.monotonic()+p["delay"]
            with self.lock:
                if not self.pending:
                    self.pending = p
            return {"wait":p["delay"]}
        if (not isinstance(result.get("access_token"),str) or not result["access_token"]
                or result.get("token_type","").lower() != "bearer"):
            raise ValueError(EXPIRED)
        return private_scan(p["url"],result["access_token"])
