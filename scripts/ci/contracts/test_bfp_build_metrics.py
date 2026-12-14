import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.build import bfp_build_metrics as m

class BuildMetricsTests(unittest.TestCase):
    def test_log_numeric_only(self):
        env = dict(PLATFORM="macos", PLATFORM_ARCH="x86_64", VARIANT="standard")
        metrics = m.Metrics({}, env)
        for line in ("Compiling rustdesk v1.5.5", "    Finished release profile in 46m 03s",
                     "Total install time: 22m 12s", "Restored 0 package(s)",
                     "Xcode build done.  1087.0s", "Total install time: secret"):
            metrics.line(line)
        with patch.object(m, "child_usage", return_value=None):
            result = metrics.finish(0, env)
        self.assertEqual(result["cargo_finished_seconds"], [2763])
        self.assertEqual(result["cargo_compiling_lines"], 1)
        self.assertEqual(result["vcpkg_install_seconds"], [1332])
        self.assertEqual(result["vcpkg_restored_packages"], [0])
        self.assertEqual(result["xcode_reported_seconds"], [1087])
        self.assertIsNone(result["observed_child_cpu_seconds"])

    def test_hosted_log_formats(self):
        env = dict(PLATFORM="macos", PLATFORM_ARCH="x86_64", VARIANT="standard")
        metrics = m.Metrics({}, env)
        for line in ("\x1b[1m\x1b[32m   Compiling\x1b[0m rustdesk v1.5.5",
                     "\x1b[1m\x1b[32m    Finished\x1b[0m `release` profile [optimized] target(s) in 27m 38s",
                     "All requested installations completed successfully in: 10 min",
                     "All requested installations completed successfully in: 9.7 min",
                     "Total install time: 1.4 s", "Restored 0 package(s)"):
            metrics.line(line)
        with patch.object(m.time, "monotonic", side_effect=[100, 708.43]):
            metrics.line("Building macOS application...")
            metrics.line("✓ Built build/macos/Build/Products/Release/RustDesk.app (88.7MB)")
        self.assertEqual(metrics.cargo, [1658])
        self.assertEqual(metrics.compiling, 1)
        self.assertEqual(metrics.vcpkg, [600, 582, 1.4])
        self.assertEqual(metrics.flutter_macos, [608.43])
        self.assertEqual(metrics.xcode, [])
        self.assertEqual(m.duration("64.2 ms"), 0.064)
        self.assertIsNone(m.duration("10 min secret"))

    def test_unit_summary_closed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"target/cargo-timings"
            p.mkdir(parents=True)
            (p/"cargo-timing.html").write_text(
                'const UNIT_DATA = [{"name":"rustdesk","duration":40.5,"secret":"never output"},'
                '{"name":"bad / path","duration":100}];', encoding="utf-8")
            env = dict(BUILD_CHANNEL="ci", BUILD_CONFIGURATION="TEST ONLY",
                       FORMAL_VALIDATION="true", RUNNER_ENVIRONMENT="github-hosted",
                       PLATFORM="macos", PLATFORM_ARCH="x86_64", BFP_TIMINGS="on",
                       PREPARED_SOURCE_DIR=tmp)
            self.assertEqual(m.crate_summary(env), {"observed_units":1,
                             "longest_units":[{"crate":"rustdesk","seconds":40.5}]})
            self.assertIsNone(m.crate_summary(dict(env, BUILD_CHANNEL="stable")))
