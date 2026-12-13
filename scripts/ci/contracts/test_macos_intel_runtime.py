"""Tests for the narrow, fail-closed Intel runtime adaptation."""
import unittest

from scripts.build.macos_intel_runtime import SOURCE, RECIPE, applies, validate_recipe, xcode_recipe


class IntelRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(BUILD_CHANNEL="ci", FORMAL_VALIDATION="true",
                        UPSTREAM_EXPECTED_SHA=SOURCE)

    def test_only_exact_formal_intel_ci(self):
        self.assertTrue(applies(self.env, "x86_64"))
        self.assertFalse(applies(self.env, "aarch64"))
        for key, value in (("BUILD_CHANNEL", "stable"), ("BUILD_CHANNEL", "nightly"),
                           ("FORMAL_VALIDATION", "false"), ("UPSTREAM_EXPECTED_SHA", "other")):
            self.assertFalse(applies(dict(self.env, **{key: value}), "x86_64"))

    def test_exact_recipe_and_comments(self):
        validate_recipe("\n".join(RECIPE))
        validate_recipe("\n# comment\n" + "\n    ".join(RECIPE))

    def test_xcode_both_recipes(self):
        updated = xcode_recipe("\n".join(RECIPE))
        validate_recipe(updated)
        self.assertEqual(updated.splitlines(), ["brew install create-dmg", *RECIPE[1:]])
        self.assertEqual(xcode_recipe(updated), updated)

    def test_unknown_recipe_fails_closed(self):
        for changed in ("\n".join(RECIPE) + "\nbrew upgrade",
                        "\n".join(RECIPE).replace("llvm", "llvm@23"),
                        "\n".join(RECIPE[1:])):
            with self.assertRaisesRegex(ValueError, "official setup recipe changed"):
                validate_recipe(changed)


if __name__ == "__main__":
    unittest.main()
