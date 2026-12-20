"""Bounded GitHub snapshots. Public downloads are always anonymous."""
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import json
import subprocess
import sys
import zlib
import gzip
import io
import re
import ssl
import tarfile
import scanner

BASE = Path(__file__).absolute().parent
MAX_WIRE = 5_000_000
MAX_EXPANDED = 12_000_000
TIMEOUT = 12
UNAVAILABLE = 'Private repos need GitHub sign-in.'
INVALID = 'Use https://github.com/owner/repo for a public repository.'
UNSAFE = 'Archive rejected. Use a small repository without links or unsafe paths.'


def repository(url):
    match = re.fullmatch(r'https://github\.com/([a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?)/([a-zA-Z0-9_.-]{1,100})',url) if type(url) is str else None
    if not match or match[2] in ('.','..') or match[2].endswith('.git') or scanner.SENSITIVE.search(url.encode()):
        raise ValueError(INVALID)
    return '/'.join(match.groups())


def get(host,path,accept,limit, *, bearer=None, archive=False):
    deadline = monotonic()+TIMEOUT
    conn = HTTPSConnection(host,443,timeout=TIMEOUT,context=ssl.create_default_context())
    try:
        headers = {'Accept':accept,'User-Agent':'TierZero-local-scan'}
        if bearer:
            if host != 'api.github.com':
                raise ValueError(UNAVAILABLE)
            headers['Authorization'] = 'Bearer '+bearer
        conn.request('GET', path, headers=headers)
        reply = conn.getresponse()
        if reply.status in (401,404):
            raise ValueError(UNAVAILABLE)
        if archive and bearer and reply.status == 302:
            return reply.getheader("Location","")
        if reply.status != 200 or reply.getheader('Content-Encoding','identity') != 'identity':
            raise ValueError('GitHub could not serve this snapshot. Check access and rate limits.')
        declared = reply.getheader('Content-Length')
        if declared and (not declared.isdigit() or len(declared)>10 or int(declared)>limit):
            raise ValueError('GitHub response exceeds the size limit.')
        buf = bytearray()
        while len(buf)<=limit:
            remaining = deadline-monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if conn.sock:
                conn.sock.settimeout(remaining)
            piece = reply.read1(min(65536,limit+1-len(buf)))
            if not piece:
                break
            buf.extend(piece)
        if len(buf)>limit or (declared and int(declared)!=len(buf)):
            raise ValueError('GitHub response exceeds the limit or is incomplete.')
        return bytes(buf)
    except (OSError,HTTPException,OverflowError):
        raise ValueError('GitHub connection failed or timed out.') from None
    finally:
        conn.close()


def head(url, **auth):
    repo = repository(url)
    raw = get('api.github.com',f'/repos/{repo}/commits/HEAD','application/vnd.github.sha',80, **auth)
    if not re.fullmatch(b'[a-f0-9]{40}\n?',raw):
        raise ValueError('Could not verify the public commit.')
    return raw.strip().decode('ascii')


def unpack(raw, destination):
    """Write regular files under a new private root. Never call extract/extractall."""
    paths = []
    if len(raw)>MAX_WIRE:
        raise ValueError(UNSAFE)
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            data = stream.read(MAX_EXPANDED+1)
        if len(data)>MAX_EXPANDED:
            raise ValueError(UNSAFE)
        root, seen = None, set()
        with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as archive:
            for index, entry in enumerate(archive):
                name = entry.name.rstrip('/')
                parts = name.split('/')
                if (index > scanner.MAX_ENTRIES or len(name)>512 or len(parts)>32
                        or entry.type not in (tarfile.DIRTYPE,tarfile.REGTYPE,tarfile.AREGTYPE)
                        or entry.sparse is not None or entry.size<0 or entry.size>MAX_EXPANDED
                        or entry.linkname or '\\' in name or ':' in name
                        or any(ord(c)<32 or ord(c)==127 for c in name)
                        or any(p in ('','.','..') for p in parts)
                        or name.casefold() in seen):
                    raise ValueError(UNSAFE)
                seen.add(name.casefold())
                root = root or parts[0]
                if parts[0]!=root or (len(parts)==1 and not entry.isdir()):
                    raise ValueError(UNSAFE)
                if len(parts)==1:
                    continue
                # No repo permissions, extended attributes or links are restored.
                out = destination.joinpath(*parts[1:])
                if any(p.startswith('.') or p.lower() in scanner.IGNORE or scanner.PRIVATE.search(p)
                       or scanner.SENSITIVE.search(p.encode()) for p in parts[1:]):
                    continue
                if entry.isdir():
                    out.mkdir(mode=0o700,parents=True,exist_ok=True)
                    continue
                content = archive.extractfile(entry).read(entry.size+1)
                if len(content)!=entry.size:
                    raise ValueError(UNSAFE)
                if len(paths)<40 and all(scanner.display(p) != '[hidden]' for p in parts[1:]):
                    paths.append('/'.join(parts[1:]))
                if scanner.SENSITIVE.search(content):
                    continue
                out.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                with out.open('xb') as f:
                    f.write(content)
        if root is None:
            raise ValueError(UNSAFE)
    except (OSError,EOFError,tarfile.TarError,UnicodeError,RecursionError,OverflowError,zlib.error):
        raise ValueError(UNSAFE) from None
    return paths


def isolated_scan(path):
    """Only the trusted scanner runs. No inherited credentials or repository imports."""
    try:
        result = subprocess.run([sys.executable, '-IB', str(BASE / 'scanner.py')],
                                input=json.dumps(path), text=True, capture_output=True,
                                timeout=6, env={})
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass
    raise ValueError('Could not scan this repository within the scan limits.')


def inspect(url, scan=isolated_scan):
    repo = repository(url)
    commit = head(url)
    raw = get('codeload.github.com',f'/{repo}/tar.gz/{commit}','application/octet-stream',MAX_WIRE)
    return snapshot(url,repo,commit,raw,scan)


def snapshot(url,repo,commit,raw,scan=isolated_scan):
    scratch = BASE / 'snapshots' if (BASE / 'snapshots').is_dir() else BASE
    with TemporaryDirectory(dir=scratch,prefix='import-snapshot-') as name:
        paths = unpack(raw,Path(name))
        report = scan(name)
    report.update(name=repo,url=url,commit=commit,paths=paths)
    return report
