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
