import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.build import intel_flutter as driver


class IntelFlutterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "flutter"
        self.project.mkdir()
        tools = self.root / "tools"
        tools.mkdir()
        flutter = tools / "flutter"
        flutter.write_text("""#!/bin/sh
set -eu
echo "$*" >> calls
test "$FLUTTER_SUPPRESS_ANALYTICS" = true
case "$1" in
  --version) exit "${START_FAIL:-0}";;
  pub) mkdir .dart_tool; touch .dart_tool/package_config.json; echo lock >pubspec.lock; exit "${PUB_FAIL:-0}";;
  build) test "$FLUTTER_XCODE_ARCHS" = x86_64; exit "${BUILD_FAIL:-0}";;
esac
""")
        flutter.chmod(0o700)
        env = patch.dict(os.environ, PATH=str(tools)+os.pathsep+os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)
        self.args = ["bash", "-ec", "cd flutter; echo cargo >> calls; FLUTTER_XCODE_ARCHS=x86_64 flutter build macos --release"]

    def test_sequence(self):
        driver.build(self.root, self.args)
        self.assertEqual((self.project / "calls").read_text().splitlines(),
                         ["--version", "pub get", "cargo", "build macos --no-pub --release"])

    def test_fail_before_cargo(self):
        for key in ("START_FAIL", "PUB_FAIL"):
            with patch.dict(os.environ, {key: "37"}), self.assertRaises(SystemExit) as exc:
                driver.build(self.root, self.args)
            self.assertEqual(exc.exception.code, 37)
            self.assertNotIn("cargo", (self.project / "calls").read_text())

    def test_build_exit(self):
        with patch.dict(os.environ, BUILD_FAIL="17"), self.assertRaises(SystemExit) as exc:
            driver.build(self.root, self.args)
        self.assertEqual(exc.exception.code, 17)

    def test_timeout(self):
        self.assertEqual(driver.run_stage("startup", [sys.executable, "-c", "import time;time.sleep(30)"],
                                          self.root, os.environ, 0.1), 124)

    def test_lock_drift(self):
        self.args[-1] += "; echo drift > pubspec.lock"
        with self.assertRaisesRegex(RuntimeError, "lock changed"):
            driver.build(self.root, self.args)

    def test_missing_invocation(self):
        with self.assertRaisesRegex(RuntimeError, "wrapper did not complete"):
            driver.build(self.root, ["true"])
