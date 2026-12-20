"""Read-only, bounded POSIX scan. No module resolution or source execution."""
import ast
import hashlib
import os
import re
import stat
import sys
import tokenize
import io
from collections import Counter
from itertools import islice

if __name__ == '__main__':
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import js_scanner

MAX_ENTRIES, MAX_FILES, MAX_DEPTH = 1000, 100, 5
MAX_FILE, MAX_TOTAL = 65536, 1024 * 1024
IGNORE = {'node_modules', 'venv', 'env', 'dist', 'build', '__pycache__', 'vendor',
          'secrets', 'credentials', 'site-packages', 'target'}
PRIVATE = re.compile(r'secret|credential|password|passwd|token|private|api.?key|config|settings|auth|\.pem', re.I)
SENSITIVE = re.compile(rb'(?i)api.?key|access.?token|password|secret|authorization|private key|(?:fw_|fw-|sk-)[\w-]{10}|gh[pousr]_|github_pat_|AKIA[A-Z0-9]{16}|bearer\s')
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# Retain the original fixture's vocabulary constraint for that exact status set.
# Other dictionaries are bounded by structure and checked against separate labels.
KEYS = {'processing', 'shipped', 'delivered', 'cancelled'}
LABELS = {'Getting ready', 'On its way', 'Delivered', 'Cancelled'}
PREFIX = "Return only the exact label from "
CHAIN = {'client.responses.create', 'client.chat.completions.create',
         'client.messages.create', 'responses.create', 'messages.create', 'completions.create'}


def open_root(path):
    if not isinstance(path, str) or not path.startswith('/') or '\0' in path:
        raise ValueError('Enter an absolute local folder path.')
    parts = [p for p in path.split('/') if p]
    if len(parts) < 2 or any(p.startswith('.') for p in parts) or PRIVATE.search(parts[-1]) or len(parts) > 64:
        raise ValueError('Choose a specific non-hidden source folder.')
    fd = os.open('/', DIR)
    try:
        for part in parts:
            new = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = new
        return fd
    except BaseException:
        os.close(fd)
        raise


def display(name):
    if PRIVATE.search(name) or SENSITIVE.search(name.encode('utf8', 'replace')) or not re.fullmatch(r'[a-zA-Z0-9_. -]{1,80}', name):
        return '[hidden]'
    return name


def parse_source(raw):
    # Reject pathological nesting before entering the AST parser.
    source = raw.decode('utf8')
    depth = 0
    for i, tok in enumerate(tokenize.generate_tokens(io.StringIO(source).readline)):
        if i >= 4000 or depth > 60:
            raise ValueError('complex source')
        if tok.type == tokenize.OP:
            depth += int(tok.string in '([{') - int(tok.string in ')]}')
    return ast.parse(source)


def extract(tree, path, source):
    if len(tree.body) != 2:
        return
    assign, fn = tree.body
    if not (isinstance(assign, ast.Assign) and len(assign.targets) == 1
            and isinstance(assign.targets[0], ast.Name) and isinstance(assign.value, ast.Dict)
            and 2 <= len(assign.value.keys) <= 12 and isinstance(fn, ast.FunctionDef)
            and not fn.decorator_list and not fn.returns and not getattr(fn, 'type_params', [])
            and len(fn.body) == 1 and isinstance(fn.body[0], ast.Return)):
        return
    args = fn.args
    if (len(args.args) != 2 or args.posonlyargs or args.kwonlyargs or args.defaults
            or args.vararg or args.kwarg or args.args[0].annotation):
        return
    client, status = args.args
    table = assign.targets[0].id
    names = {client.arg, status.arg, fn.name, table, 'str'}
    if (len(names) != 5 or any(not re.fullmatch('[a-zA-Z_][a-zA-Z0-9_]{0,39}', n) for n in names)
            or not isinstance(status.annotation, ast.Name) or status.annotation.id != 'str'):
        return
    output = fn.body[0].value
    if not (isinstance(output, ast.Attribute) and output.attr == 'output_text'
            and isinstance(output.value, ast.Call)):
        return
    call = output.value
    kw = {k.arg: k.value for k in call.keywords}
    if (call.args or len(call.keywords) != 3 or set(kw) != {'model','instructions','input'}
            or ast.unparse(call.func) != client.arg + '.responses.create'
            or not isinstance(kw['model'], ast.Constant) or kw['model'].value not in ('gpt-4.1-mini', 'auto')
            or not isinstance(kw['input'], ast.Name) or kw['input'].id != status.arg):
        return
    instructions = kw['instructions']
    if not isinstance(instructions, ast.JoinedStr) or len(instructions.values) != 3:
        return
    first, field, last = instructions.values
    if not (isinstance(first, ast.Constant) and first.value == PREFIX
            and isinstance(field, ast.FormattedValue) and field.conversion == -1 and not field.format_spec
            and isinstance(field.value, ast.Name) and field.value.id == table
            and isinstance(last, ast.Constant) and last.value == '.'):
        return
    mapping, rows = {}, []
    for k,v in zip(assign.value.keys,assign.value.values):
        if not (isinstance(k, ast.Constant) and type(k.value) is str
                and re.fullmatch('[a-z][a-z0-9_]{0,31}',k.value)
                and isinstance(v, ast.Constant) and type(v.value) is str
                and re.fullmatch('[A-Za-z][A-Za-z0-9 -]{0,47}',v.value) and v.value == v.value.strip()
                and k.value not in mapping and v.value not in mapping.values()):
            return
        mapping[k.value] = v.value
        rows.append([k.lineno,k.value,v.value])
    if set(mapping) == KEYS and set(mapping.values()) != LABELS:
        return
    # Do not surface unrelated source or comments. Keep original spacing and line numbers.
    lines = source.split('\n')[assign.lineno-1:fn.end_lineno]
    excerpt = '\n'.join(lines)
    if (len(excerpt) > 3000 or len(lines) > 55 or not excerpt.isascii()
            or any(ch in excerpt for ch in ('#', chr(92), chr(0)))
            or SENSITIVE.search(excerpt.encode())):
        return
    return dict(path=path, line=call.lineno,end=call.end_lineno,start=assign.lineno,
                rows=rows,mapping=mapping,source=excerpt,table=table,function=fn.name,
                model=kw['model'].value,instructions=PREFIX + repr(mapping) + '.')


def inspect_module(tree, path, source, references):
    candidate = extract(tree, path, source)
    findings = []
    if candidate is None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func)
                if (any(name == c or name.endswith('.' + c) for c in CHAIN)
                        or name.endswith(('.create','.invoke','.complete','.generate','.predict'))
                        or name in ('llm','ask_model')):
                    findings.append([path,node.lineno,'Unsupported call shape'])
            if isinstance(node, (ast.Name, ast.FunctionDef, ast.AsyncFunctionDef, ast.Attribute)):
                name = getattr(node, 'id', None) or getattr(node, 'name', None) or node.attr
                references.setdefault(name, (path,node.lineno))
    return candidate, findings


def scan(path, *, fingerprint_only=False):
    counts = Counter()
    candidates, findings, references = [], [], {}
    digest = hashlib.sha256()
    entries = files = size = 0
    capped = False

    def skip(key):
        counts[key] += 1

    def read_file(parent, name, info):
        nonlocal files, size, capped
        if info.st_size > MAX_FILE:
            skip('oversized')
            return
        if files >= MAX_FILES or size + info.st_size > MAX_TOTAL:
            capped = True
            return
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            current = os.fstat(fd)
            if (not stat.S_ISREG(current.st_mode) or current.st_nlink != 1
                    or not os.path.samestat(info, current)):
                skip('changed or linked')
                return
            files += 1
            raw = stream.read(info.st_size)
            size += len(raw)
            if len(raw) != info.st_size or os.fstat(fd).st_size != info.st_size:
                skip('changed or linked')
                return
            if SENSITIVE.search(raw):
                skip('sensitive content')
                return
            return raw

    def walk(fd, prefix, depth):
        nonlocal entries, capped
        with os.scandir(fd) as it:
            names = sorted(item.name for item in islice(it, MAX_ENTRIES - entries + 1))
        entries += len(names)
        if entries > MAX_ENTRIES:
            capped = True
            return
        for name in names:
            if capped:
                break
            if (name.startswith('.') or name.lower() in IGNORE or PRIVATE.search(name)
                    or SENSITIVE.search(name.encode('utf8', 'replace'))):
                skip('excluded')
                continue
            path_name = prefix + display(name)
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    if depth >= MAX_DEPTH:
                        skip('too deep')
                        continue
                    sub = os.open(name, DIR, dir_fd=fd)
                    try:
                        walk(sub, path_name + '/', depth + 1)
                    finally:
                        os.close(sub)
                elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    skip('link or special')
                elif not name.endswith(('.py','.js','.ts','.mjs')):
                    skip('other file')
                else:
                    raw = read_file(fd, name, info)
                    if raw is None:
                        continue
                    digest.update(repr((prefix, name, len(raw))).encode())
                    digest.update(raw)
                    if fingerprint_only:
                        continue
                    source = raw.decode('utf8')
                    if name.endswith('.py'):
                        candidate, notes = inspect_module(parse_source(raw), path_name, source, references)
                    else:
                        candidate, notes = js_scanner.inspect(source, path_name, references, PREFIX, KEYS, LABELS)
                    if candidate:
                        candidates.append(candidate)
                    findings.extend(notes)
            except OSError:
                skip('unreadable')
            except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError, tokenize.TokenError):
                skip('parse error')

    root = open_root(path)
    try:
        walk(root, '', 0)
    finally:
        os.close(root)
    if capped:
        skip('scan limit reached')
    digest.update(repr(sorted(counts.items())).encode())
    if fingerprint_only:
        return digest.hexdigest()
    problems = []
    if len(candidates) != 1:
        problems.append('Multiple matching modules.' if candidates else 'No supported label module found.')
    for candidate in candidates:
        for symbol in (candidate['table'], candidate['function']):
            if symbol in references:
                findings.append([*references[symbol], 'Unverified reference to ' + symbol])
    if any(note[2].startswith('Unverified') for note in findings):
        problems.append('Unverified or competing label definition.')
    if counts.keys() - {'other file', 'excluded', 'sensitive content', 'link or special'}:
        problems.append('Incomplete scan. Resolve file errors or reduce scope.')
    if len(candidates) > 1:
        findings.extend([c['path'], c['line'], 'Competing label module'] for c in candidates)
    found = candidates[0] if len(candidates) == 1 else None
    if found and '[hidden]' in found['path']:
        problems.append('Source path cannot be displayed safely.')
    return dict(name=display(os.path.basename(path.rstrip('/'))),
                files=files, skipped=dict(counts), candidate=found, problems=problems,
                findings=findings[:30], findingCount=len(findings), fingerprint=digest.hexdigest())


if __name__ == '__main__':
    import json
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        print(json.dumps(scan(json.load(sys.stdin))))
    except (OSError, ValueError, RecursionError):
        sys.exit(1)
