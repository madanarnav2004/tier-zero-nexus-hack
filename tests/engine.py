"""One in-memory approval for a single-user, serialized local demo."""
import json
import secrets
import subprocess
import sys
import scanner
import wire
from pathlib import Path
from time import perf_counter_ns

BASE = Path(__file__).absolute().parent
FIXTURE = str(BASE / 'legacy' / 'parcel-shop')
CASES = json.loads((BASE / 'cases.json').read_text())


def scan(path):
    try:
        run = subprocess.run([sys.executable, '-I', '-B', str(BASE.parent / 'scanner.py')],
                             input=json.dumps(path), text=True, capture_output=True, timeout=6)
        if run.returncode == 0:
            return json.loads(run.stdout)
    except subprocess.TimeoutExpired:
        pass
    raise ValueError('Scan stopped. Choose a readable absolute folder without symlinks, within scan limits.')


def lookup(mapping, body):
    if type(body) is not dict or set(body) != {'task', 'locale', 'status'}:
        return None, 'Expected only task, locale and status'
    if any(type(value) is not str for value in body.values()):
        return None, 'All three fields must be strings'
    if body['task'] != 'order_label' or body['locale'] != 'en-US':
        return None, 'Task or locale outside approval'
    if body['status'] not in mapping:
        return None, 'No exact status match'
    return mapping[body['status']], 'Exact approved match'


PARCEL = [(kind,body['status'],expected) for kind,body,expected in CASES
          if expected is not None or kind in ('ambiguous','unknown')]
SECOND = str(BASE.parent / 'examples' / 'needle-studio')


class MockFallback:
    def __init__(self):
        self.calls = 0

    def invoke(self):
        self.calls += 1
        return 'Manual review'


def elapsed(start):
    return (perf_counter_ns() - start) / 1000


def evaluate(mapping):
    """Shadow evaluation always returns the mock, even for a candidate hit."""
    mock, rows = MockFallback(), []
    for kind, body, expected in CASES:
        start = perf_counter_ns()
        prediction, _ = lookup(mapping, body)
        lookup_us = elapsed(start)
        served = mock.invoke()
        rows.append(dict(kind=kind, body=body, expected=expected, predicted=prediction,
                         same=prediction == expected, served=served,
                         lookupUs=lookup_us, shadowUs=elapsed(start)))

    def median(key):
        data = sorted(r[key] for r in rows)
        return (data[(len(data)-1)//2] + data[len(data)//2]) / 2

    return dict(rows=rows, disagreements=sum(not r['same'] for r in rows),
                fallbacks=sum(r['predicted'] is None for r in rows), downstream=mock.calls,
                lookupUs=median('lookupUs'), shadowUs=median('shadowUs'),
                complete={b['status'] for _, b, label in CASES if label is not None} == set(mapping))


class Console:
    def __init__(self, transport=None):
        self.transport = transport
        self.remote = bool(transport and transport.remote)
        # Session lifetime. Re-importing the same rule cannot erase contrary evidence.
        self.holds = {}
        self.reset()

    def reset(self):
        self.id = secrets.token_hex(12)
        self.path = self.report = self.checks = None
        self.active = False
        self.trial = wire.Trial()
        self.mock = MockFallback()
        self.requests = self.hits = 0
        self.notice = ''

    def load(self, path):
        if self.remote and path != SECOND:
            raise ValueError('Only the bundled pickup example is available in this session.')
        self.reset()
        self.path = path
        self.report = scan(path)
        self.report["fixture"] = path in (FIXTURE, SECOND)
        rule = self.report['candidate']
        if rule:
            key = (wire.CONTRACT,rule['model'],rule['instructions'])
            self.trial.pending,self.trial.disputes = self.holds.setdefault(key,(set(),{}))
            if not self.report['problems'] and self.has_reference():
                self.trial.checks = wire.examples(rule,PARCEL,remote=self.remote)

    def has_reference(self):
        rule = self.report and self.report['candidate']
        return bool(rule and set(rule['mapping']) in (wire.reference_keys(PARCEL),wire.reference_keys(wire.PICKUP)))

    def state(self):
        labeled = self.has_reference()
        return dict(trial=self.trial.state(), remote=self.remote,
                    remaining=self.transport.remaining if self.transport else None, labeled=labeled, id=self.id, report=self.report, checks=self.checks, active=self.active,
                    notice=self.notice, counts=dict(requests=self.requests, hits=self.hits,
                                                   downstream=self.mock.calls))

    def fresh(self):
        try:
            if scanner.scan(self.path, fingerprint_only=True) == self.report['fingerprint']:
                return True
        except (OSError, ValueError):
            pass
        self.active = False
        self.checks = None
        self.trial.invalidate()
        self.notice = 'Source changed or unavailable. Route disabled. Scan again.'
        return False

    def change(self, action, data):
        if type(data) is not dict or data.get('id') != self.id:
            raise ValueError('Console changed. Refresh before continuing.')
        if action == 'scan':
            default = SECOND if data.get('example') == 'needle' else FIXTURE
            self.load(self.path if data.get('rescan') is True else data.get('path', default))
        elif action == 'disable':
            self.active = False
            self.trial.mode = 'off'
            self.trial.enabled.clear()
        elif action in ('examples', 'shadow', 'enable'):
            if not self.report or self.report['problems'] or self.notice or not self.fresh():
                raise ValueError(self.notice or 'Scan one supported module first.')
            self.active = False
            if action == 'enable' and self.trial.pending:
                raise ValueError(self.trial.block_reason())
            if action == 'examples':
                self.trial.invalidate()
                self.trial.checks = wire.examples(self.report['candidate'], PARCEL, data.get('labels'), self.remote)
            elif not self.trial.checks or self.trial.checks['disagreements']:
                raise ValueError('Check the examples and resolve mismatches first.')
            elif action == 'shadow':
                self.trial.mode = 'shadow'
                self.trial.enabled.clear()
            elif not self.trial.matched:
                raise ValueError('Compare an exact status successfully before enabling it.')
            elif data.get('approved') is True:
                if 'status' in data:
                    value = data['status']
                    if type(value) is not str or value not in self.trial.matched:
                        raise ValueError('Compare this exact status first.')
                    self.trial.enabled = {value}
                else:
                    self.trial.enabled = self.trial.matched.copy()
                self.trial.mode = 'local'
            else:
                raise ValueError('Explicit local approval required.')
        elif action in ('check', 'approve'):
            # Compatibility only. Never enable the Responses route through this API.
            if self.remote:
                raise ValueError('Legacy controls unavailable.')
            if self.trial.pending:
                raise ValueError(self.trial.block_reason())
            if self.trial.mode != 'off':
                raise ValueError('Turn off the Responses route first.')
            if (self.active or not self.report or self.report['problems'] or self.notice
                    or not self.fresh()):
                raise ValueError(self.notice or 'A single eligible, inactive route is required.')
            if action == 'check':
                self.checks = evaluate(self.report['candidate']['mapping'])
            elif (data.get('approved') is True and self.checks and self.checks['complete']
                  and self.checks['disagreements'] == 0):
                self.active = True
            else:
                raise ValueError('Run passing checks and explicitly approve this lookup.')
        else:
            raise ValueError('Unknown operation.')

    def serve(self, body, malformed=False):
        start = perf_counter_ns()
        before = self.mock.calls
        self.requests += 1
        label, why = None, 'Route disabled'
        if malformed:
            why = 'Invalid JSON, duplicate keys or unsupported content type'
        elif self.active:
            label, why = lookup(self.report['candidate']['mapping'], body)
            if label is not None and not self.fresh():
                label, why = None, self.notice
        if label is None:
            label = self.mock.invoke()
            route = 'Local mock'
        else:
            self.hits += 1
            route = 'Tier 0'
        return dict(route=route, label=label, reason=why, downstream=self.mock.calls-before,
                    elapsedUs=elapsed(start), counts=self.state()['counts'], active=self.active,
                    id=self.id, notice=self.notice)
