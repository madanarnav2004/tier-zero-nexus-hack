"""Process-only opt-in transport for the bundled synthetic pickup example."""
import os
import socket
import ssl
import stat
import sys
from http.client import HTTPSConnection, HTTPException

import wire

HOST = 'api.fireworks.ai'
MAX_BUDGET = 3
# Independent outbound allowlist. Never derive the remote destination or prompt from an import.
PICKUP = {'cutting': 'Being made', 'at_counter': 'Ready for pickup', 'collected': 'Picked up'}
INSTRUCTIONS = f'Return only the exact label from {PICKUP}.'


def from_pipe(budget):
    """Only invoked by the explicit CLI flag. Never accept the value in arguments or env."""
    if not stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode):
        raise SystemExit('A private process pipe is required. Terminal and file input are refused.')
    value = sys.stdin.buffer.readline(1026).rstrip(b'\r\n')
    sys.stdin.close()
    if not (1 <= len(value) <= 1024 and all(33 <= c <= 126 for c in value)):
        raise SystemExit('Invalid private input.')
    return Fireworks(budget, value)


def permitted(body):
    return (type(body) is dict and set(body) == {'input','model','instructions','store','stream'}
            and type(body['input']) is str and body['input'] in PICKUP
            and body['model'] == 'auto' and body['instructions'] == INSTRUCTIONS
            and body['stream'] is False and body['store'] is False)


class Fireworks:
    remote = True
    listener = None

    def __init__(self, budget, private_input):
        if type(budget) is not int or not 1 <= budget <= MAX_BUDGET:
            raise ValueError('Choose a process budget from 1 to 3.')
        self.remaining = budget
        self._private_input = private_input
        self.attempts = 0

    def _headers(self):
        if not self._private_input:
            return None
        return {'Content-Type':'application/json', 'Accept':'application/json',
                'Authorization':b'Bearer ' + self._private_input}

    def send(self, raw, content_type):
        # Server serializes calls. Re-validate here to prevent alternate callers
        # using this transport to relay arbitrary bytes, instructions or tools.
        try:
            body = wire.parse(raw)
        except (ValueError, RecursionError):
            return wire.error(400,'Unsupported payload')
        if not permitted(body):
            return wire.error(403,'Only the three synthetic pickup statuses are permitted')
        if self.remaining == 0:
            return wire.error(429,'Process request budget exhausted')
        headers = self._headers()
        if headers is None:
            return wire.error(403,'Private runtime input unavailable')
        conn = None
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            conn = HTTPSConnection(HOST,443,timeout=12,context=context)
            conn.set_debuglevel(0)
            self.remaining -= 1
            self.attempts += 1
            conn.request('POST',wire.PATH,wire.encode(body),headers)
            reply = conn.getresponse()
            if reply.status != 200:
                # Do not relay provider diagnostics, redirects or authentication material.
                code = reply.status if 400 <= reply.status <= 599 else 502
                return wire.error(code,'Fireworks did not return a successful response')
            data = reply.read(65537)
            if (len(data) > 65536 or (self._private_input and self._private_input in data)
                    or reply.getheader('Content-Type','').split(';')[0].lower() != 'application/json'
                    or reply.getheader('Content-Length') not in (None,str(len(data)))
                    or wire.single_text(data) is None):
                return wire.error(502,'Fireworks response outside the supported text contract')
            return 200,data,{'Content-Type':'application/json'}
        except socket.timeout:
            return wire.error(504,'Fireworks timed out')
        except (OSError, HTTPException, ValueError):
            return wire.error(502,'Fireworks connection failed')
        finally:
            if conn is not None:
                conn.close()
