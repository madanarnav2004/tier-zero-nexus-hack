"""Exercise the two-terminal quickstart with local executables and no credentials."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copy(ROOT / "desk", self.root)
        self.app = self.root / "examples" / "needle-studio"
        self.app.mkdir(parents=True)
        self.env = dict(PATH=str(self.root)+os.pathsep+os.defpath)
        bootstrap = self.root / "python3"
        bootstrap.write_text("""#!/bin/sh
set -eu
if [ "$1" = "-c" ]; then exit 0; fi
test "$*" = '-m venv .venv'
mkdir -p .venv/bin
cp ../../interpreter .venv/bin/python
echo created
""")
        bootstrap.chmod(0o700)
        interpreter = self.root / "interpreter"
        interpreter.write_text("""#!/bin/sh
set -eu
case "$1" in
  -c) test -f .venv/installed ;;
  -m) test "$2" = pip && test "$3" = install || exit 3
      test -z "${FIREWORKS_API_KEY:-}" || exit 4
      touch .venv/installed
      echo installed ;;
  app.py) test -f .env || test -n "${FIREWORKS_API_KEY:-}"
          echo launched ;;
  *) exit 5 ;;
esac
""")
        interpreter.chmod(0o700)

    def launch(self):
        return subprocess.run([str(self.root/"desk")], env=self.env, cwd=self.root,
                              stdin=subprocess.DEVNULL, text=True, capture_output=True, check=True)

    def test_first_run_then_offline_restart(self):
        self.env["FIREWORKS_API_KEY"] = "test-sentinel"
        first = self.launch()
        self.assertEqual(first.stdout, "created\ninstalled\nlaunched\n")
        self.assertEqual(first.stderr,"")
        self.assertFalse((self.app/".env").exists())
        self.assertEqual(self.launch().stdout,"launched\n")

    def test_env_belongs_to_the_app_only(self):
        # A shell would execute this line if the launcher sourced the file.
        (self.app/".env").write_text("exit 9\n")
        self.assertTrue(self.launch().stdout.endswith("launched\n"))
        self.assertEqual((self.app/".env").read_text(),"exit 9\n")
