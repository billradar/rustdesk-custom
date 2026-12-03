#!/usr/bin/env python3
import json
import ast
import os
import re
import tempfile
from unittest.mock import patch
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]


class StableAndroidSigningContractTests(unittest.TestCase):
    def setUp(self):
        self.tag = yaml.safe_load((ROOT / ".github/workflows/tag.yml").read_text())
        self.build = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())
        self.action = (ROOT / ".github/actions/android-yubikey-sign/action.yml").read_text()
        self.script = (ROOT / "scripts/signing/android_yubikey_sign.py").read_text()
        self.hardware_signer = (ROOT / "tools/android-signing-bridge/src/main/java/com/billradar/rustdesk/signing/bridge/RealYubikeyApksigOneShot.java").read_text()
        self.bridge_launcher = (ROOT / "tools/android-signing-bridge/packaging/rustdesk-sign").read_text()
        self.bridge_deploy = (ROOT / "tools/android-signing-bridge/deploy_v3_runtime.sh").read_text()
        self.v3_preflight = (ROOT / ".github/workflows/test-android-v3-signing.yml").read_text()

    def test_nightly_signing_context_rejects_foreign_branches_and_events(self):
        module=ast.parse(self.script)
        nodes=[n for n in module.body if isinstance(n,ast.FunctionDef) and n.name in ['fail','validate_signing_context']]
        namespace={'re': re};exec(compile(ast.Module(body=nodes,type_ignores=[]),'context-test','exec'),namespace)
        env={'GITHUB_REPOSITORY':'billradar/rustdesk-custom','GITHUB_REF':'refs/heads/main',
             'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_WORKFLOW_REF':'billradar/rustdesk-custom/.github/workflows/nightly.yml@refs/heads/main'}
        namespace['validate_signing_context']('nightly',env)
        clone='example/rustdesk-custom'
        clone_env={'GITHUB_REPOSITORY':clone,'GITHUB_REF':'refs/heads/main',
                   'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_WORKFLOW_REF':clone+'/.github/workflows/nightly.yml@refs/heads/main'}
        namespace['validate_signing_context']('nightly',clone_env)
        for key,value in [('GITHUB_REF','refs/heads/development'),('GITHUB_EVENT_NAME','pull_request'),('GITHUB_REPOSITORY','foreign/repo'),('GITHUB_WORKFLOW_REF','foreign/workflow')]:
            with self.assertRaises(SystemExit):namespace['validate_signing_context']('nightly',dict(env,**{key:value}))
        self.assertIn('"channel": channel',self.script)
        self.assertIn('SIGNING_CHANNEL: ${{ inputs.channel }}',self.action)

    def test_signature_revalidation_requires_both_v2_and_v3(self):
        from scripts.signing import android_identity as identity
        info={'signed':True,'signing_identity_verified':True,'signing_method':'yubikey-piv-9c-pkcs11',
              'signing_run':'7','build_run':'7','architecture':'aarch64'}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'packages').mkdir();(root/'packages/client.apk').write_bytes(b'fixture')
            for schemes in [[2],[3],[]]:
                with patch.object(identity,'yubikey_expected',return_value={}),patch.object(identity,'identity_gate'),patch.object(identity,'public_identity',return_value={'signing_schemes':schemes}):
                    with self.assertRaisesRegex(ValueError,'both verified v2 and v3'):identity.verify_yubikey_signed(root,info)

    def test_stable_signing_is_a_direct_environment_bound_job(self):
        signing = self.tag["jobs"]["android-sign"]
        self.assertEqual(signing["runs-on"], ["self-hosted", "linux", "arm64", "rustdesk-signing", "android-signing", "yubikey"])
        self.assertEqual(signing["environment"]["name"], "android-production-signing")
        self.assertEqual(signing["concurrency"]["group"], "rustdesk-android-yubikey-signing")
        self.assertFalse(signing["concurrency"]["cancel-in-progress"])
        self.assertNotIn("queue", signing["concurrency"])
        for marker in ("github.event_name == 'workflow_dispatch'",
                       "needs.android-build.result == 'success'"):
            self.assertIn(marker, signing["if"])
        self.assertNotIn("production_android_signing", signing["if"])
        self.assertIn("release_mode != 'dry-run'", signing["if"])
        self.assertIn("vars.ANDROID_PRODUCTION_SIGNING_ENABLED == 'true'", signing["if"])

    def test_secret_is_bound_only_to_production_signing_action(self):
        signing = self.tag["jobs"]["android-sign"]
        expected = "$" + "{{ secrets.YUBIKEY_PIV_PIN }}"
        hardware = next(s for s in signing["steps"] if s.get("name") == "Production Android signing")
        self.assertEqual(hardware["env"]["YUBIKEY_PIV_PIN"], expected)
        self.assertNotIn("YUBIKEY_PIV_PIN", json.dumps(self.action))
        self.assertNotIn("YUBIKEY_PIV_PIN", json.dumps(self.build))
        self.assertNotIn("android-signing-preflight", self.build["jobs"])
        self.assertNotIn("production_android_signing", json.dumps(self.build))
        self.assertNotIn("direct_android_signing", json.dumps(self.build))

    def test_signing_action_and_script_keep_hardware_gates(self):
        self.assertIn("actions/download-artifact@", self.action)
        self.assertIn("actions/upload-artifact@", self.action)
        self.assertIn('"/usr/local/bin/rustdesk-sign"', self.script)
        self.assertIn('"--pin-source", "stdin"', self.script)
        self.assertIn("559c1ede0fbe3a01f29bcac9d0b34bd9691df3562c83e3019a930506fbc7b6f5", self.script)
        self.assertIn('EXPECTED_PACKAGE = "com.carriez.flutter_hbb"', self.script)
        self.assertIn('os.environ.pop("YUBIKEY_PIV_PIN", None)', self.script)
        self.assertIn('process.stdin.write(PIN_BUFFER)', self.script)
        self.assertIn('process.stdin.write(b"\\n")', self.script)
        self.assertTrue(self.script.rstrip().endswith("clear_pin()"))
        self.assertIn('case "stdin" -> new StandardInputPinSource();',
                      (ROOT / "tools/android-signing-bridge/src/main/java/com/billradar/rustdesk/signing/bridge/PinSources.java").read_text())
        self.assertIn(r'r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})$"', self.script)
        self.assertNotIn(r'r"^Signer #d+ certificate SHA-256 digest:', self.script)

    def test_signer_requires_all_three_arches_and_rejects_invalid_arch_lists(self):
        self.assertIn("def parse_arches(value):", self.script)
        self.assertIn('arches = parse_arches(os.environ["ARCHES"])', self.script)
        self.assertIn('if not entries or any(not item.strip() for item in entries):', self.script)
        self.assertIn('if len(arches) != len(set(arches)):', self.script)
        self.assertIn('unsupported = [arch for arch in arches if arch not in ABI_BY_ARCH]', self.script)
        self.assertIn('if set(arches) != set(ABI_BY_ARCH):', self.script)
        self.assertIn("expected exactly aarch64, armv7 and x86_64", self.script)
        # Keep the existing v2/v3 verification gate in place for every selected APK.
        self.assertIn("if not {2, 3}.issubset(set(schemes)):", self.script)

    def test_production_signer_enables_and_requires_both_v2_v3(self):
        self.assertIn("EXPECTED_HARDWARE_SIGNATURE_COUNT = 3", self.hardware_signer)
        self.assertIn("SIGNING SCHEMES: v1=YES, v2=YES, v3=YES", self.hardware_signer)
        self.assertIn('"setV2SigningEnabled", boolean.class, true', self.hardware_signer)
        self.assertIn('"setV3SigningEnabled", boolean.class, true', self.hardware_signer)
        self.assertNotIn('"setV3SigningEnabled", boolean.class, false', self.hardware_signer)
        self.assertIn("if not {2, 3}.issubset(set(schemes)):", self.script)
        self.assertIn("both v2 and v3 signatures verified", self.script)

    def test_v3_runtime_probe_and_deployment_are_explicit_and_read_only(self):
        probe = self.hardware_signer.index('"--capabilities".equals(args[0])')
        signer_init = self.hardware_signer.index('XiPkiAdaptiveBackend backend = new XiPkiAdaptiveBackend()')
        self.assertLess(probe, signer_init)
        self.assertIn('APK SIGNING SCHEMES: v1=YES, v2=YES, v3=YES, v3.1=NO, v4=NO', self.hardware_signer)
        self.assertIn('PRIVATE KEY OPERATION: NO', self.hardware_signer)
        self.assertIn('PIN REQUESTED: NO', self.hardware_signer)
        self.assertIn('--capabilities)', self.bridge_launcher)
        self.assertIn('AUTHORIZE_V3_RUNTIME_DEPLOY', self.bridge_deploy)
        self.assertIn('maven_fallback.py" maven mvn -q clean test package', self.bridge_deploy)
        self.assertIn('git -C "$REPO_ROOT" fetch --no-tags origin main', self.bridge_deploy)
        self.assertIn('REMOTE_HEAD=$(git -C "$REPO_ROOT" rev-parse FETCH_HEAD)', self.bridge_deploy)
        self.assertIn('ROLLBACK_REQUIRED=1', self.bridge_deploy)
        self.assertIn('RUNTIME ROLLBACK: FAIL; preserving privileged backup', self.bridge_deploy)
        self.assertIn('APK SIGNING PERFORMED: NO', self.bridge_deploy)
        self.assertIn('does not recognize --capabilities', self.v3_preflight)
        self.assertIn('AUTHORIZE_V3_RUNTIME_DEPLOY=YES', self.v3_preflight)
        self.assertNotIn('YUBIKEY_PIV_PIN', self.v3_preflight)
        self.assertIn('grep -Fq \'APK SIGNING SCHEMES: v1=YES, v2=YES, v3=YES, v3.1=NO, v4=NO\'', self.bridge_deploy)

    def test_runtime_v3_preflight_fails_before_pin_binding_or_hardware_signing(self):
        signing = self.tag["jobs"]["android-sign"]
        steps = signing["steps"]
        names = [step.get("name", "") for step in steps]
        probe_index = names.index("Read-only Android v2/v3 runtime preflight")
        sign_index = names.index("Production Android signing")
        self.assertLess(probe_index, sign_index)
        probe = steps[probe_index]
        self.assertNotIn("YUBIKEY_PIV_PIN", json.dumps(probe))
        command = probe["run"]
        self.assertIn("/usr/local/bin/rustdesk-sign --capabilities", command)
        self.assertIn("v2=YES, v3=YES, v3.1=NO, v4=NO", command)
        self.assertIn("PIN REQUESTED: NO", command)
        self.assertIn("PRIVATE KEY OPERATION: NO", command)
        self.assertIn("installed bridge is outdated or unavailable", command)

    def test_build_does_not_own_production_signer(self):
        self.assertNotIn("android-sign:", self.build["jobs"])
        aggregate = self.build["jobs"]["aggregate"]
        self.assertNotIn("android-sign", json.dumps(aggregate.get("needs", {})))
        self.assertNotIn("production_android_signing", aggregate.get("if", ""))
        android = self.build["jobs"]["android-platforms"]
        self.assertEqual(android["needs"], "plan")
        self.assertNotIn("production_android_signing", json.dumps(android))
        self.assertNotIn("direct_android_signing", json.dumps(self.build))

    def test_stable_build_split_and_sign_dependency(self):
        windows=self.tag["jobs"]["windows-build"]
        platforms=self.tag["jobs"]["platforms-build"]
        android=self.tag["jobs"]["android-build"]
        self.assertEqual(windows["uses"],"./.github/workflows/build-stable-windows.yml")
        self.assertEqual(platforms["uses"],"./.github/workflows/build-stable-platforms.yml")
        self.assertEqual(android["uses"],"./.github/workflows/build-stable-android.yml")
        for job in (windows,platforms,android):
            self.assertNotIn("windows_only",job.get("with",{}))
            self.assertNotIn("other_platforms_only",job.get("with",{}))
            self.assertNotIn("android_only",job.get("with",{}))
            self.assertNotIn("production_android_signing",json.dumps(job))
            self.assertNotIn("direct_android_signing",json.dumps(job))
        self.assertEqual(self.tag["jobs"]["android-sign"]["needs"],["resolve","android-build"])
        aggregate=self.tag["jobs"]["aggregate"]
        for name in ("windows-build","platforms-build","android-build","android-sign"):
            self.assertIn(name,json.dumps(aggregate["needs"]))
        draft=self.tag["jobs"]["draft"]
        self.assertEqual(draft["needs"],"aggregate")
        self.assertIn("needs.aggregate.result == 'success'",draft["if"])


    def test_android_artifact_name_contract_matches_build_and_sign_downloads(self):
        build_platform = (ROOT / ".github/workflows/build-platform.yml").read_text()
        self.assertIn("inputs.platform == 'android' && 'android-build-input'", build_platform)
        for arch in ("aarch64", "armv7", "x86_64"):
            expected = (
                "android-build-input-${{ inputs.channel }}-${{ inputs.upstream_version }}"
                "-${{ inputs.upstream_sha }}-standard-android-" + arch
            )
            self.assertIn(expected, self.action)
        self.assertNotIn("pattern: *.apk", self.action)
    def test_signing_identity_resolves_repository_root_for_canonical_metadata(self):
        source = (ROOT / "scripts/signing/android_identity.py").read_text()
        self.assertIn("ROOT = Path(__file__).resolve().parents[2]", source)
        self.assertTrue((ROOT / "metadata/signing/android-standard.json").is_file())

    def test_only_canonical_yubikey_signing_identity_is_recorded(self):
        metadata = json.loads((ROOT / "metadata/signing/android-standard.json").read_text())
        self.assertNotIn("legacy", metadata)
        self.assertNotIn("legacy_android_signing_identity", metadata["production"])
        self.assertEqual(
            metadata["production"]["certificate_sha256"],
            "559c1ede0fbe3a01f29bcac9d0b34bd9691df3562c83e3019a930506fbc7b6f5",
        )
        source = (ROOT / "scripts/signing/android_identity.py").read_text()
        for marker in (
            "ANDROID_SIGNING_KEY",
            "ANDROID_KEY_STORE_PASSWORD",
            "ANDROID_KEY_PASSWORD",
            "ANDROID_ALIAS",
            "legacy-production-apk",
            "legacy_apk",
            "legacy_android_signing_identity",
            "def expected(",
            "def preflight(",
            "def stage(",
            "def finalize(",
        ):
            self.assertNotIn(marker, source)

    def test_old_reusable_signer_is_gone(self):
        self.assertFalse((ROOT / ".github/workflows/sign-android.yml").exists())


    def test_signer_requires_all_three_architectures_and_rejects_invalid_lists(self):
        self.assertIn("def parse_arches(value):", self.script)
        self.assertIn('arches = parse_arches(os.environ["ARCHES"])', self.script)
        self.assertIn('if not entries or any(not item.strip() for item in entries):', self.script)
        self.assertIn('if len(arches) != len(set(arches)):', self.script)
        self.assertIn('unsupported = [arch for arch in arches if arch not in ABI_BY_ARCH]', self.script)
        self.assertIn('if set(arches) != set(ABI_BY_ARCH):', self.script)
        self.assertIn("expected exactly aarch64, armv7 and x86_64", self.script)
        self.assertIn("if not {2, 3}.issubset(set(schemes)):", self.script)

    def test_yubikey_smoke_workflow_is_fast_clear_and_fail_closed(self):
        smoke = yaml.safe_load((ROOT / ".github/workflows/android-yubikey-signing-test.yml").read_text())
        smoke_on = smoke.get("on", smoke.get(True))
        resolve = smoke["jobs"]["resolve"]
        self.assertIn("inputs.authorize_yubikey_test == true", resolve["if"])
        self.assertFalse(smoke_on["workflow_dispatch"]["inputs"]["authorize_yubikey_test"]["default"])
        resolve_command = next(step["run"] for step in resolve["steps"] if step.get("id") == "resolve")
        self.assertIn("python3 -m scripts.release.channel resolve", resolve_command)
        self.assertNotIn("python3 scripts/release/channel.py resolve", resolve_command)
        self.assertEqual(smoke["jobs"]["build"]["with"]["android_only"], True)
        self.assertEqual(smoke["jobs"]["build"]["with"]["signing_smoke_test"], True)
        sign_step = next(step for step in smoke["jobs"]["android-sign"]["steps"] if step.get("name") == "Sign and verify all three Android APKs")
        self.assertEqual(sign_step["with"]["arches"], "aarch64,armv7,x86_64")
        self.assertEqual(sign_step["env"]["YUBIKEY_PIV_PIN"], "$" + "{{ secrets.YUBIKEY_PIV_PIN }}")
        self.assertFalse(any(step.get("name") == "Environment Secret Binding Preflight"
                             for step in smoke["jobs"]["android-sign"]["steps"]))
        self.assertEqual(smoke["jobs"]["android-sign"]["environment"]["name"], "android-production-signing")
        build = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())
        build_on = build.get("on", build.get(True))
        self.assertIn("signing_smoke_test", build_on["workflow_call"]["inputs"])
        split = next(step for step in build["jobs"]["plan"]["steps"] if step.get("id") == "split")
        self.assertIn('.arch == "armv7"', split["run"])
        self.assertIn('.arch == "x86_64"', split["run"])
        self.assertIn('"$android_count" -ne 3', split["run"])
        self.assertNotIn("YUBIKEY_PIV_PIN", json.dumps(resolve))
        self.assertNotIn("YUBIKEY_PIV_PIN", json.dumps(smoke["jobs"]["build"]))

if __name__ == "__main__": unittest.main()
