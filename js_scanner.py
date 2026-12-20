"""A tiny, closed JS/TS grammar. No Node process, imports or code execution."""
import json
import re

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
LEX = re.compile(r"""[A-Za-z_][A-Za-z0-9_]*|'[^'\r\n]*'|"[^"\r\n]*"|`[^`\r\n]*`|\S""")
RESERVED = set(("JSON function await async const let var this self null undefined true false super "
                "enum export default new import return class typeof void if else for break throw "
                "yield static delete case catch continue debugger do extends finally in instanceof "
                "switch try while with implements interface package private protected public").split())


class Unsupported(Exception):
    pass


def require(condition):
    if not condition:
        raise Unsupported()


class Parser:
    def __init__(self, source, path):
        self.path = path
        self.ts = path.endswith(".ts")
        require(source.isascii() and len(source) <= 3000 and source.count("\n") < 55)
        require("\\" not in source and "\r" not in source.replace("\r\n",""))
        self.source = source
        self.tokens = [(m[0],source.count("\n",0,m.start())+1) for m in LEX.finditer(source)]
        self.i = 0

    def take(self, expected=None):
        require(self.i < len(self.tokens))
        value, line = self.tokens[self.i]
        require(expected is None or value == expected)
        self.i += 1
        return value

    def accept(self, value):
        if self.i < len(self.tokens) and self.tokens[self.i][0] == value:
            self.i += 1
            return True
        return False

    def ident(self):
        name = self.take()
        require(IDENT.fullmatch(name) and name not in RESERVED)
        return name

    def literal(self):
        token = self.take()
        require(token[0] in "'\"" and token[-1] == token[0])
        return token[1:-1]

    def line(self):
        return self.tokens[self.i-1][1]

    def statement_end(self):
        if not self.accept(";") and self.i < len(self.tokens):
            require(self.tokens[self.i][1] > self.line() or self.tokens[self.i][0] == "}")

    def object(self, entry):
        self.take("{")
        while not self.accept("}"):
            entry()
            if not self.accept(","):
                self.take("}")
                break

    def parse(self, prefix, keys, labels):
        if self.ts and self.accept("import"):
            self.take("type")
            self.take("OpenAI")
            self.take("from")
            require(self.literal() == "openai")
            self.statement_end()
        self.take("const")
        table = self.ident()
        if self.ts and self.accept(":"):
            for t in ("Record","<","string",",","string",">"):
                self.take(t)
        self.take("=")
        mapping, rows = {}, []

        def row():
            name = self.take()
            key = name[1:-1] if name.startswith(("'",'"')) else name
            line = self.line()
            self.take(":")
            value = self.literal()
            require(re.fullmatch("[a-z][a-z0-9_]{0,31}",key) and key not in mapping)
            require(re.fullmatch("[A-Za-z][A-Za-z0-9 -]{0,47}",value) and value == value.strip())
            require(value not in mapping.values())
            mapping[key] = value
            rows.append([line,key,value])

        self.object(row)
        require(2 <= len(rows) <= 12 and (set(mapping) != keys or set(mapping.values()) == labels))
        if self.ts and self.accept("as"):
            self.take("const")
        self.statement_end()
        self.accept("export")
        self.take("async")
        line = self.line()
        self.take("function")
        require(self.line() == line)
        fn = self.ident()
        self.take("(")
        client = self.ident()
        if self.ts and self.accept(":"):
            self.take("OpenAI")
        self.take(",")
        status = self.ident()
        if self.ts:
            self.take(":")
            self.take("string")
        require(len({table,fn,client,status}) == 4)
        self.take(")")
        if self.ts and self.accept(":"):
            for t in ("Promise","<","string",">"):
                self.take(t)
        self.take("{")
        variable = None
        if self.accept("const"):
            variable = self.ident()
            require(variable not in (table,fn,client,status))
            self.take("=")
        else:
            self.take("return")
            line = self.line()
            self.take("(")
            require(self.line() == line)
        self.take("await")
        self.take(client)
        start = self.line()
        for t in (".","responses",".","create","("):
            self.take(t)
        args = {}

        def option():
            name = self.ident()
            require(name in ("model","instructions","input") and name not in args)
            self.take(":")
            args[name] = self.literal() if name == "model" else self.take()

        self.object(option)
        require(args.get("input") == status and args.get("model") in ("auto","gpt-4.1-mini"))
        require(args.get("instructions") == "`"+prefix+"${JSON.stringify("+table+")}.`")
        self.take(")")
        end = self.line()
        if variable:
            self.statement_end()
            self.take("return")
            line = self.line()
            self.take(variable)
            require(self.line() == line)
        else:
            self.take(")")
        self.take(".")
        self.take("output_text")
        self.statement_end()
        self.take("}")
        self.accept(";")
        require(self.i == len(self.tokens))
        rendered = prefix+json.dumps(mapping,separators=(",",":"))+"."
        return dict(path=self.path, line=start, end=end, start=1, rows=rows, mapping=mapping,
                    source=self.source.rstrip(), table=table, function=fn,
                    model=args["model"], instructions=rendered)


def inspect(source, path, references, prefix, keys, labels):
    try:
        return Parser(source, path).parse(prefix,keys,labels), []
    except Unsupported:
        # Be conservative about competing definitions and references.
        notes = []
        for number,line in enumerate(source.splitlines(),1):
            for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*",line):
                references.setdefault(name,(path,number))
            if re.search(r"\.(?:create|invoke|complete|generate|predict)\s*\(",line):
                notes.append([path,number,"Unsupported call shape"])
        return None, notes
