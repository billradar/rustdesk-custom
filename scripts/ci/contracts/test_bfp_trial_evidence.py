import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts.ci import bfp_trial, native_completion
from scripts.ci.bfp_trial_evidence import PubObservation, VcpkgObservation, compare
from scripts.ci.contracts import test_bfp_trial
from scripts.ci.contracts.test_native_completion import fixture


TOOLS = dict(rustc="1.81.0", cargo="1.81.0", cmake="3.31.6", flutter="3.24.5",
             xcode="26.1", vcpkg_commit="d"*40)


def passing_sample(profile, run):
    jobs = None if profile == "off" else 2
    return dict(schema="bfp-trial-sample-v1", package_check="PASS", target="macos-x86_64-standard",
                requested_profile={"CARGO_BUILD_JOBS": "2"} if jobs else {},
                profile=profile, run_id=run, attempt=1, release_eligible=False,
                cross_run_reusable=False, production_reusable=False, package_sizes=[123],
                custom_sha="a"*40, upstream_sha="b"*40, recipe_digest="1"*64, patchset="v4",
                cache=dict(sdk="true", crates="true", native="true"),
                cache_key_sha256=dict(sdk="2"*64, crates="3"*64, native="4"*64),
                completion=dict(schema="drf-native-completion-v1", result="PASS", run_attempt=1,
                    release_eligible=False, cross_run_reusable=False, run_id=run,
                    custom_sha="a"*40, upstream_sha="b"*40, target_id="macos-x86_64-standard",
                    image_os="macos26", image_version="20261210.1", runner_os="macOS",
                    runner_arch="X64", tools=dict(TOOLS)),
                measurements=dict(target="macos-x86_64-standard", exit_code=0,
                    native_entry_wall_seconds=100 if jobs is None else 95,
                    requested_jobs=dict(CARGO_BUILD_JOBS=jobs, CMAKE_BUILD_PARALLEL_LEVEL=None,
                                        VCPKG_MAX_CONCURRENCY=None),
                    host_resources=dict(logical_cpu=4, physical_cpu=4, memory_mib=14336),
                    rustc_observation=dict(compilations=27, peak_rustc_processes=4 if jobs is None else 2,
                                          rustdesk_bin=dict(lto="fat", codegen_units=1)),
                    pub_packages=dict(lock_sha256="a"*64, packages_sha256="b"*64, preexisting_sha256="c"*64,
                                      newly_populated_sha256="d"*64, preexisting=0, newly_populated=123),
                    vcpkg_packages=dict(installed=12, restored=12, catalog_sha256="e"*64, rebuilt_sha256="f"*64)))


class TrialEvidenceTests(unittest.TestCase):
    def test_pub_outcome_tracks_only_resolved_package_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            pub, source = home / ".pub-cache", home / "rustdesk"
            (pub / "hosted/pub.dev/already-1.0.0").mkdir(parents=True)
            (pub / "hosted/pub.dev/unused-1.0.0").mkdir(parents=True)
            env = dict(HOME=tmp, PREPARED_SOURCE_DIR=str(source))
            observed = PubObservation(env)
            new = pub / "git/package-deadbeef/sub-package"
            new.mkdir(parents=True)
            config = source / "flutter/.dart_tool/package_config.json"
            config.parent.mkdir(parents=True)
            lock = source / "flutter/pubspec.lock"
            lock.write_text("synthetic dependency lock\n")
            config.write_text(json.dumps({"packages":[
                {"rootUri":(pub / "hosted/pub.dev/already-1.0.0").as_uri()},
                {"rootUri":new.as_uri()}, {"rootUri":"../"}]}))
            self.assertIsNone(observed.finish(env, False))
            actual = observed.finish(env, True)
            self.assertEqual((actual["preexisting"], actual["newly_populated"]), (1, 1))
            self.assertNotIn("deadbeef", str(actual))
            self.assertNotIn(tmp, str(actual))
            config.write_text(json.dumps({"packages":[{"rootUri":(pub / "hosted/pub.dev/missing-1").as_uri()}]}))
            self.assertIsNone(observed.finish(env, True))

    def test_vcpkg_warm_and_cold_are_distinct_real_outcomes(self):
        obs = VcpkgObservation()
        obs.line("Installing 1/2 vcpkg-cmake-config:x64-osx@2026-07-21...")
        obs.line("Installing 2/2 vcpkg-tool-meson:x64-osx@1.9.0#10...")
        warm = obs.finish([2])
        self.assertEqual(warm["restored"], 2)
        self.assertIsNone(obs.finish([]))
        obs.line("Building vcpkg-tool-meson:x64-osx@1.9.0#10...")
        partial = obs.finish([1])
        self.assertEqual(partial["installed"], 2)
        self.assertEqual(partial["restored"], 1)
        self.assertNotEqual(partial["rebuilt_sha256"], warm["rebuilt_sha256"])
        self.assertIsNone(obs.finish([2]))

    def test_matched_arms_and_immutable_baseline_rejections(self):
        rows = [passing_sample("off" if i <= 3 else "cargo-jobs-2", i) for i in range(1, 7)]
        self.assertEqual(compare(rows)["relative_median_percent"], -5)
        for key in ("image", "version", "pub", "vcpkg", "archive", "rustc", "duplicate", "uneven"):
            altered = copy.deepcopy(rows)
            last = altered[-1]
            if key == "image":
                last["completion"]["image_version"] = "20261211.1"
            elif key == "version":
                last["completion"]["tools"]["xcode"] = "26.2"
            elif key == "pub":
                last["measurements"]["pub_packages"]["preexisting"] = 1
            elif key == "vcpkg":
                last["measurements"]["vcpkg_packages"]["restored"] = 11
            elif key == "archive":
                last["cache_key_sha256"]["sdk"] = "f"*64
            elif key == "rustc":
                last["measurements"]["rustc_observation"]["peak_rustc_processes"] = 3
            elif key == "duplicate":
                altered[-1] = altered[-2]
            else:
                altered.pop()
            with self.subTest(drift=key), self.assertRaises(ValueError):
                compare(altered)

    def test_passed_package_is_not_a_sample_without_actual_evidence(self):
        env, event, _ = test_bfp_trial.TrialTests().fixture("thin-lto")
        report, _, _, marker, evidence = fixture("macos", "x86_64", attempt=1)
        source = event["inputs"]["source_sha"]
        report["upstream_sha"] = marker["upstream_sha"] = source
        report["packages"] = [{"name":"fixture.dmg","size":123,"sha256":"d"*64}]
        tools = dict(TOOLS)
        env.update(ImageOS="macos26", ImageVersion="20261210.1")
        completion = native_completion.completion(report, "macos", "x86_64", "standard", env, tools)
        report["native_completion"] = completion
        self.assertTrue(native_completion.verify(completion, "macos-x86_64-standard", marker,
                         evidence["source_manifest_sha256"], report["packages"], max_attempt=1))
        row = passing_sample("off", 42)
        row["profile"] = "thin-lto"
        row["measurements"]["rustc_observation"]["rustdesk_bin"]["lto"] = "thin"
        row.update(recipe_digest=event["inputs"]["recipe_digest"], upstream_sha=source,
                   schema="bfp-trial-measurement-v1", requested_profile={"CARGO_PROFILE_RELEASE_LTO":"thin"})
        row.pop("completion")
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            try:
                os.chdir(tmp)
                report_path = Path("report.json")
                path = Path(".work/target-diagnostic/bfp-trial.json")
                path.parent.mkdir(parents=True)
                report_path.write_text(json.dumps(report))
                for key in ("pub_packages", "vcpkg_packages", "rustc_observation", "zero", "wrong",
                            "flutter_missing", "image_missing"):
                    sample, package = copy.deepcopy(row), copy.deepcopy(report)
                    if key in sample["measurements"]:
                        del sample["measurements"][key]
                    elif key == "zero":
                        sample["measurements"]["rustc_observation"]["compilations"] = 0
                    elif key == "wrong":
                        sample["measurements"]["rustc_observation"]["rustdesk_bin"]["lto"] = "fat"
                    elif key == "flutter_missing":
                        package["native_completion"]["tools"]["flutter"] = None
                    else:
                        package["native_completion"]["image_version"] = None
                    report_path.write_text(json.dumps(package))
                    path.write_text(json.dumps(sample))
                    with self.subTest(missing=key), self.assertRaises(ValueError):
                        bfp_trial.sample(env, event, report_path)
                    self.assertEqual(json.loads(path.read_text())["schema"], "bfp-trial-measurement-v1")
                report_path.write_text(json.dumps(report))
                path.write_text(json.dumps(row))
                bfp_trial.sample(env, event, report_path)
                self.assertEqual(json.loads(path.read_text())["schema"], "bfp-trial-sample-v1")
            finally:
                os.chdir(previous)


class CompilerTreatmentTests(unittest.TestCase):
    def test_observed_single_factor(self):
        for profile, key, value in (("thin-lto", "lto", "thin"), ("codegen-16", "codegen_units", 16)):
            rows = [passing_sample("off", i) for i in range(1, 7)]
            for row in rows[3:]:
                row["profile"] = profile
                row["requested_profile"] = bfp_trial.FLAGS[profile]
                row["measurements"]["rustc_observation"]["rustdesk_bin"][key] = value
            result = compare(rows)
            self.assertFalse(result["release_eligible"])
            self.assertFalse(result["automatic_promotion"])
            for field, value in (("requested_profile", {}), ("recipe_digest", "f"*64),
                                 ("patchset", "v3"), ("package_sizes", [0])):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    compare(rows[:-1] + [dict(rows[-1], **{field: value})])
            rows[-1]["measurements"]["rustc_observation"]["rustdesk_bin"][key] = None
            with self.assertRaises(ValueError):
                compare(rows)
        rows[-1]["profile"] = "thin-lto"
        with self.assertRaisesRegex(ValueError, "one treatment"):
            compare(rows)
