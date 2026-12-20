"""An explicit text-only consumer. No SDK patch, provider key or configurable remote host."""
from http.client import HTTPConnection
import wire


class LabelClient:
    def __init__(self, scan_id, model, labels, *, port=8765, fireworks=False):
        if type(labels) is not dict or not labels or not all(
                type(k) is str and type(v) is str for k,v in labels.items()):
            raise ValueError('Expected a nonempty string mapping.')
        self._port = port
        self._headers = {'Content-Type':'application/json','Accept':'application/json',
                         'X-Tier-Zero-Contract':wire.CONTRACT,'X-Tier-Zero-Rule':scan_id,
                         'X-Tier-Zero-Target':'fireworks-auto' if fireworks else 'loopback'}
        self._rule = {'model':model,'instructions':f'Return only the exact label from {labels}.'}

    @classmethod
    def connect(cls, model, labels, *, port=8765, fireworks=False):
        """Bind an explicit application contract to a previously inspected scan."""
        conn = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            conn.request('GET','/api/state')
            reply = conn.getresponse()
            if reply.status != 200:
                raise RuntimeError('Local console unavailable.')
            state = wire.parse(reply.read())
        finally:
            conn.close()
        client = cls(state['id'],model,labels,port=port,fireworks=fireworks)
        report = state.get('report') or {}
        rule = report.get('candidate') or {}
        if (state['remote'] is not fireworks or state['notice'] or report.get('problems')
                or any(rule.get(k) != v for k,v in client._rule.items())):
            raise ValueError('The selected scan or destination differs from the client contract.')
        return client

    def label(self, status):
        if type(status) is not str:
            raise TypeError('Expected one status string.')
        conn = HTTPConnection('127.0.0.1', self._port, timeout=15)
        try:
            conn.request('POST','/v1/responses',wire.encode(wire.request(self._rule,status)),self._headers)
            reply = conn.getresponse()
            raw = reply.read(65537)
            if reply.status != 200:
                raise RuntimeError(f'Label request failed (HTTP {reply.status})')
            text = wire.single_text(raw)
            if (text is None or len(raw)>65536 or
                    reply.getheader('Content-Type','').split(';')[0] != 'application/json'):
                raise ValueError('Response outside the single-label text contract.')
            return text
        finally:
            conn.close()
