import unittest
from unittest.mock import patch
from scripts.build import bfp_resources as resources

class ResourceTests(unittest.TestCase):
    def test_positive(self):
        for value in ("max", "", "-1", "0", None, "1;bad"):
            self.assertIsNone(resources.positive(value))
        self.assertEqual(resources.positive("4"), 4)

    def test_darwin(self):
        with patch.object(resources.platform, "system", return_value="Darwin"), \
             patch.object(resources.os, "cpu_count", return_value=4), \
             patch.object(resources, "sysctl", side_effect=[2, 14 * 1024 * resources.MIB]):
            report = resources.observe()
        self.assertEqual(report["logical_cpu"], 4)
        self.assertEqual(report["physical_cpu"], 2)
        self.assertEqual(report["memory_mib"], 14336)
        self.assertIsNone(report["cgroup_cpu_quota"])

    def test_observation_failure_is_nonfatal(self):
        with patch.object(resources, "observe", side_effect=OSError):
            self.assertEqual(resources.report(), {})
