from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.build.bfp_rustc_observe import capture, classify, record, summarize


class RustcObservationTests(unittest.TestCase):
    args = ["--crate-name", "rustdesk", "src/main.rs", "--crate-type", "bin",
            "--emit=dep-info,link", "-C", "lto=thin", "-Ccodegen-units=16",
            "-C", "link-arg=private-token-tripwire"]

    def test_only_typed_values_leave_actual_arguments(self):
        self.assertEqual(classify(self.args), {"lto": "thin", "codegen_units": 16})
        self.assertEqual(classify(self.args + ["-Clto=injected-data"]), {"lto": "unknown", "codegen_units": 16})
        self.assertIsNone(classify(self.args + ["--print=file-names"]))
        self.assertIsNone(classify(["--version"]))
        self.assertEqual(classify(["--crate-name=dep", "--emit=link"]), {})

    def test_compile_overlap_and_no_raw_arguments(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "events"
            p.touch(mode=0o600)
            record(str(p), self.args, 20, 45)
            record(str(p), ["--crate-name=dep", "--emit=link"], 40, 80)
            record(str(p), ["--crate-name=dep", "--emit=link"], 45, 84)
            result = summarize(p)
            self.assertEqual(result, dict(compilations=3, peak_rustc_processes=2,
                                          rustdesk_bin=dict(lto="thin", codegen_units=16)))
            self.assertNotIn("private-token-tripwire", p.read_text())
            self.assertNotIn("src/main.rs", p.read_text())
            record(str(p), self.args + ["-Clto"], 90, 99)
            self.assertIsNone(summarize(p)["rustdesk_bin"])

    def test_not_enabled_in_release_or_normal_ci(self):
        for env in ({"BUILD_CHANNEL": "stable"}, {"BUILD_CHANNEL": "nightly"}, {"BUILD_CHANNEL": "ci"}):
            original = dict(env)
            with capture(env) as report:
                self.assertEqual(report, {})
                self.assertEqual(env, original)
