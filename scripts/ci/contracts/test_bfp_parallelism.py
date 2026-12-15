import unittest
from scripts.build.bfp_parallelism import plan, apply, KEYS

class ParallelismTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(BUILD_CHANNEL="ci", BUILD_CONFIGURATION="TEST ONLY",
                        FORMAL_VALIDATION="true", RUNNER_ENVIRONMENT="github-hosted",
                        PLATFORM="macos", PLATFORM_ARCH="x86_64", BFP_PARALLELISM="balanced")
        self.resources = dict(os="Darwin", logical_cpu=4, memory_mib=14336)

    def test_balanced_and_memory_cap(self):
        self.assertEqual(plan(self.resources, self.env), dict.fromkeys(KEYS, "4"))
        self.assertEqual(plan(dict(self.resources, memory_mib=5120), self.env),
                         dict.fromkeys(KEYS, "1"))
        self.assertEqual(plan(dict(self.resources, logical_cpu=None), self.env), {})

    def test_no_override_or_production_mutation(self):
        for changes in (dict(BUILD_CHANNEL="stable"), dict(BUILD_CHANNEL="nightly"),
                        dict(BFP_PARALLELISM="off"), dict(PLATFORM_ARCH="aarch64"),
                        dict(RUNNER_ENVIRONMENT="self-hosted"), dict(FORMAL_VALIDATION="false")):
            self.assertEqual(plan(self.resources, dict(self.env, **changes)), {})
        self.env["CARGO_BUILD_JOBS"] = "2"
        apply(self.resources, self.env)
        self.assertEqual(self.env["CARGO_BUILD_JOBS"], "2")
        self.assertEqual(self.env["VCPKG_MAX_CONCURRENCY"], "4")

    def test_cross_platform_only_in_explicit_trial(self):
        for platform, arch, host in (("macos", "aarch64", "Darwin"),
                                     ("windows", "x86_64", "Windows"),
                                     ("windows", "aarch64", "Windows"),
                                     ("android", "aarch64", "Linux")):
            env = dict(self.env, PLATFORM=platform, PLATFORM_ARCH=arch)
            resources = dict(self.resources, os=host, logical_cpu=4, memory_mib=7168)
            self.assertEqual(plan(resources, env), {})
            env.update(BFP_TRIAL="balanced", BFP_TRIAL_ACTIVE="true")
            self.assertEqual(plan(resources, env), dict.fromkeys(KEYS, "2"))
            self.assertEqual(plan(resources, dict(env, BUILD_CHANNEL="stable")), {})
            self.assertEqual(plan(resources, dict(env, PLATFORM="linux")), {})
