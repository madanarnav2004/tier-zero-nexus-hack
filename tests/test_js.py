"""The JS subset is parsed as data. No source evaluation in the scanner."""
from email.message import Message
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import public_repo
import routing
import scanner

JS = '''const LABELS = { making: "Being made", "ready": 'Ready for pickup' };
export async function label(client, status) {
  return (await client.responses.create({
    model: "auto",
    input: status,
    instructions: `Return only the exact label from ${JSON.stringify(LABELS)}.`
  })).output_text;
}'''
TS = '''import type OpenAI from "openai"
const LABELS: Record<string, string> = { making: "Being made", ready: "Ready for pickup" } as const
export async function label(client: OpenAI, status: string): Promise<string> {
  const reply = await client.responses.create({
    input: status,
    model: 'auto',
    instructions: `Return only the exact label from ${JSON.stringify(LABELS)}.`,
  })
  return reply.output_text
}'''


class JavascriptTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=public_repo.BASE)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_ts_and_js_render_identical_exact_json(self):
        for suffix,source in (("js",JS),("ts",TS),("mjs",JS)):
            path = self.folder / ("pickup."+suffix)
            path.write_text(source)
            report = public_repo.isolated_scan(str(self.folder))
            self.assertFalse(report["problems"])
            rule = report["candidate"]
            self.assertEqual(rule["line"],4 if suffix=="ts" else 3)
            self.assertEqual(rule["rows"][0][1:],["making","Being made"])
            prompt = 'Return only the exact label from {"making":"Being made","ready":"Ready for pickup"}.'
            self.assertEqual(rule["instructions"],prompt)
            headers = Message()
            headers["Content-Type"]="application/json"
            headers["Authorization"]="Bearer local"
            raw=json.dumps(dict(model="auto",input="ready",instructions=prompt)).encode()
            self.assertEqual(routing.match(rule,"/v1/responses",raw,headers),"ready")
            self.assertIsNone(routing.match(rule,"/v1/responses",raw.replace(b'":',b'": ',1).replace(b'made',b'Made'),headers))
            path.unlink()

    def test_dynamic_code_near_misses_and_shadowing(self):
        file = self.folder / "pickup.js"
        for src in [JS+'\nprocess.exit(1)', JS.replace("await ",""), JS.replace("ready","making"),
                    JS.replace("Ready for pickup","Being made"), JS.replace("status,", "String(status),"),
                    JS.replace("auto","auto2"), JS.replace("return (","return\n("),
                    JS.replace("LABELS","JSON"), JS.replace("JSON.stringify(LABELS)","LABELS"),
                    JS.replace("model:","tools: [], model:"), JS.replace("LABELS = {","LABELS = {...other,"),
                    JS.replace("label(","status("), JS.replace("Being made","Private key"),
                    JS.replace("async function","async\nfunction"), TS]:
            file.write_text(src)
            self.assertIsNone(scanner.scan(str(self.folder))["candidate"],src)
        file.write_text(JS)
        (self.folder/"other.ts").write_text('LABELS.ready = "Maybe"')
        self.assertTrue(scanner.scan(str(self.folder))["problems"])
        (self.folder/"other.ts").write_text(TS)
        self.assertIsNone(scanner.scan(str(self.folder))["candidate"])
