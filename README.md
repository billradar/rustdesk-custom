# RustDesk Custom

> **Patchset lifecycle:** v1 and v2 are abandoned, immutable historical archives under `archive/abandoned-patchsets/`. New CI, Nightly and Stable builds using them are forbidden, including RustDesk 1.5.1. Only v3 is maintained. Existing Tags, Releases and signed artifacts remain untouched.

English · [中文](README.zh-CN.md)

[![Stable Release](https://img.shields.io/github/actions/workflow/status/billradar/rustdesk-custom/tag.yml?branch=main&style=flat-square&label=Stable%20Release)](https://github.com/billradar/rustdesk-custom/actions/workflows/tag.yml)
[![Nightly](https://img.shields.io/github/actions/workflow/status/billradar/rustdesk-custom/nightly.yml?branch=main&style=flat-square&label=Nightly)](https://github.com/billradar/rustdesk-custom/actions/workflows/nightly.yml)
[![Upstream Main Compatibility](https://img.shields.io/github/actions/workflow/status/billradar/rustdesk-custom/upstream-main-compatibility.yml?branch=main&style=flat-square&label=Upstream%20Main%20Compatibility)](https://github.com/billradar/rustdesk-custom/actions/workflows/upstream-main-compatibility.yml)
[![CI](https://img.shields.io/github/actions/workflow/status/billradar/rustdesk-custom/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/billradar/rustdesk-custom/actions/workflows/ci.yml)

RustDesk Custom is a maintained RustDesk distribution built from upstream RustDesk with a reviewed set of custom patches.

The repository provides the build, validation, packaging, signing, and release automation needed to maintain those changes without keeping a separate full copy of the upstream source tree.

## What this project does

- Maintains reviewed RustDesk patchsets.
- Resolves and records the exact upstream revision used for a build.
- Builds Standard and SOS variants for supported platforms.
- Validates packages, architectures, checksums, configuration, and provenance.
- Produces machine-readable build and release metadata.
- Keeps production Android signing separate from normal CI.
- Automates qualification and Stable release workflows.

The repository is a **maintenance and release repository**, not a full RustDesk source fork.

## Supported platforms

| Platform | Architecture | Standard | SOS |
| --- | --- | :---: | :---: |
| Windows | x86_64 | ✓ | ✓ |
| Windows | ARM64 (experimental) | ✓ | ✓ |
| Linux | x86_64 | ✓ | ✓ |
| Linux | ARM64 | ✓ | ✓ |
| macOS | x86_64 | ✓ | ✓ |
| macOS | ARM64 | ✓ | ✓ |
| Android | ARM64 | ✓ | — |
| Android | ARMv7 | ✓ | — |
| Android | x86_64 | ✓ | — |

Windows ARM64 is built experimentally by Tag and Nightly; its packages are included in those release assets. Runtime qualification is pending. iOS is planned. Web is currently blocked by the reviewed upstream build definition.

The authoritative platform matrix is [metadata/platform/matrix.json](metadata/platform/matrix.json).

## How it works

The normal build and release flow is:

~~~text
Upstream
   ↓
Patch selection
   ↓
Prepared source
   ↓
Platform builds
   ↓
Package & provenance validation
   ↓
Artifact aggregation
   ↓
Optional Android production signing
   ↓
Qualification
   ↓
Stable release
~~~

Each stage has a separate responsibility. Building an artifact does not automatically publish a release, and production Android signing is not part of ordinary CI.

## Repository structure

~~~text
.github/
├── actions/              Reusable GitHub Actions
└── workflows/            CI/CD workflows

metadata/
├── baselines/            Known upstream/build baselines
├── build/                Build adapter metadata
├── platform/             Platform support matrix and profiles
├── release/              Release identity and metadata
├── signing/              Signing identity metadata
└── upstream/             Upstream metadata

patchsets/                Reviewed custom patch generations

scripts/
├── build/                Build and compiler/configuration logic
├── platform/             Platform-specific build/package logic
├── release/              Release, channel, and qualification logic
├── signing/              Production signing logic
├── source/               Prepared-source handling
├── upstream/             Upstream resolution and patch selection
└── validation/           Repository and domain validation

docs/                    Implementation principles and operating procedures

tools/                    Development and maintenance utilities
requirements.txt          Python dependencies
README.md                 Project overview
~~~

For detailed architecture information, see [docs/README.md](docs/README.md).

## Requirements

Repository-level tooling currently requires:

- Python 3
- Git
- GitHub Actions for hosted CI workflows
- Platform-specific RustDesk, Flutter, and native build dependencies for local builds

Install the repository Python dependencies with:

~~~bash
python3 -m pip install -r requirements.txt
~~~

## Customize a cloned repository

After cloning this repository, configure its own values under **Settings → Secrets and variables → Actions**. The workflows read these settings at build time; values from the original repository are not copied automatically.

### Repository variables

| Name | Required | Purpose |
| --- | --- | --- |
| `RUSTDESK_API_SERVER` | Yes | HTTPS URL for the custom API server. Do not put credentials in the URL. |
| `RUSTDESK_ID_SERVER` | Yes | Host name or address of the custom ID/rendezvous server. |
| `RUSTDESK_RELAY_SERVER` | No | Relay override. Omit it when the relay uses the ID server's host and standard port; upstream discovery supplies the relay address, with a same-host fallback when needed. Set it only for a client-specific relay host or port. |
| `ANDROID_PRODUCTION_SIGNING_ENABLED` | No; defaults to `false` | Set to `true` only after configuring the clone's own production signing identity and runner. |

### Repository secrets

| Name | Required | Purpose |
| --- | --- | --- |
| `RUSTDESK_KEY` | Yes | Base64-encoded 32-byte public key for the custom RustDesk server. The workflows consume it as a repository secret. |
| `RUSTDESK_PASSWORD` | Yes | Default permanent password injected into built clients. It is embedded in the client, so users who obtain that build should be treated as able to recover this shared default; choose it accordingly. |

The server addresses and public key must belong to the same custom server deployment. Build validation checks the server configuration and its compiled presence without printing the configured values.

### Optional Android production signing

Production signing is separate from ordinary builds. To enable it in a clone:

1. Create a GitHub Environment named `android-production-signing` and add its `YUBIKEY_PIV_PIN` secret.
2. Provision a dedicated self-hosted Linux ARM64 runner with the labels `self-hosted`, `linux`, `arm64`, `rustdesk-signing`, `android-signing`, and `yubikey`, plus the reviewed signing bridge and attached YubiKey.
3. Set the repository variable `ANDROID_PRODUCTION_SIGNING_ENABLED` to `true`.
4. Configure the Environment's deployment protection and restrict signing workflows to the protected `main` branch.

This repository currently pins its own Android signing certificate fingerprint in `metadata/signing/android-standard.json`, `scripts/signing/android_yubikey_sign.py`, workflow checks, and contracts. A clone using a different certificate must update those identity checks and related contracts to its own certificate before enabling signing. The signer requires APK signature schemes v2 and v3. Do not copy the original PIN or signing identity.

Keep secrets out of source files, command-line arguments, logs, and artifacts. Repository secrets are not provided to workflows triggered from forks' pull requests; do not run trusted builds of unreviewed code with production credentials.

## Development

Clone the repository and work from the development branch:

~~~bash
git clone https://github.com/billradar/rustdesk-custom.git
cd rustdesk-custom
git checkout development
~~~

Before making a larger change, run the repository contract:

~~~bash
python3 scripts/validation/repository_contract.py
~~~

The validation scripts are designed to fail closed when repository structure, release metadata, platform definitions, or signing boundaries do not satisfy their contracts.

## CI

The main CI workflow validates a specific custom revision against an upstream RustDesk revision.

For a Stable build, the CI qualification must be generated for:

- the exact custom commit that will be released;
- the exact Stable upstream version;
- the corresponding upstream commit;
- the current reviewed patchset.

This qualification is later consumed by the Stable Release Pipeline.

### Manual Stable qualification

When dispatching the CI workflow manually:

1. Set **Stable upstream version** to the desired upstream version, for example 1.5.0.
2. Leave **Force rebuild** disabled unless a rebuild is specifically required.
3. Leave **Run Stable CD dry-run after qualification** disabled unless the release pipeline itself is being tested.
4. Wait for CI qualification to complete successfully.
5. Run the Stable Release Pipeline for the same custom revision.

A successful build alone is not a Stable qualification. The custom commit and upstream revision must match exactly.

## Release

The Stable release workflow is intentionally gated.

A Stable release proceeds only after the exact custom revision has a successful CI qualification for the requested upstream Stable version.

The release flow is roughly:

~~~text
Qualified CI result
       ↓
Stable preflight
       ↓
Platform artifact builds
       ↓
Artifact validation
       ↓
Android production signing (when authorized)
       ↓
Release aggregation
       ↓
Draft / publish
~~~

Release automation does not silently replace or overwrite an existing revision's artifacts.

## Android production signing

Android Standard production signing is isolated from ordinary CI.

Production signing requires:

- explicit authorization;
- the dedicated signing runner;
- the android-production-signing GitHub Environment;
- the protected YUBIKEY_PIV_PIN secret;
- the configured hardware-backed signing identity;
- post-signing certificate, package, ABI, and provenance verification.

Normal CI does **not** need access to the production signing environment, YubiKey, PKCS#11 credentials, or production PIN.

The canonical Android signing metadata is [metadata/signing/android-standard.json](metadata/signing/android-standard.json).

For implementation details and operational steps, see [the documentation index](docs/README.md), especially [Android production signing](docs/android-production-signing.md).

## Validation and contracts

The repository uses executable contracts to keep important boundaries explicit.

The repository-wide contract is:

~~~bash
python3 scripts/validation/repository_contract.py
~~~

Other contracts cover areas such as:

~~~text
scripts/release/production_contract.py
scripts/release/qualification_contract.py
scripts/release/channel_contract.py
scripts/build/config_mir_contract.py
scripts/validation/native_config_contract.py
scripts/signing/android_signing_contract.py
~~~

Run the contracts relevant to an area when changing that area.

## Documentation

Start at [docs/README.md](docs/README.md). The documentation is organized around implementation principles, source and patch handling, build validation, workflow/release operations, Android production signing, and troubleshooting.

## Upstream

This project is based on the upstream RustDesk project:

- Upstream repository: https://github.com/rustdesk/rustdesk
- Upstream project website: https://rustdesk.com/

Custom changes are maintained as reviewed patchsets rather than by continuously copying the complete upstream repository into this repository.

## Security

Security-sensitive operations are deliberately separated from normal development and CI.

In particular:

- Production signing credentials are not stored in the repository.
- Production signing is not performed by ordinary build jobs.
- Signing requires explicit workflow authorization.
- Release artifacts are validated before publication.
- Repository and signing contracts are checked automatically.

If you find a security issue, avoid publishing credentials, signing material, or other sensitive information in a public issue. Use the project's private security reporting process where available.

## License

Unless otherwise stated, original contributions to RustDesk Custom are licensed under the **GNU Affero General Public License, version 3 only** (`AGPL-3.0-only`). See [LICENSE](LICENSE) for the full terms and [NOTICE.md](NOTICE.md) for attribution and scope.

RustDesk-derived patches and customized clients remain subject to the applicable upstream AGPL terms. Upstream and third-party code, dependencies and assets retain their respective licenses and copyright notices. This repository does not claim ownership of those contributions.

When distributing customized binaries, provide access to their complete Corresponding Source as required by the license, including the exact upstream revision, custom modifications and necessary build scripts; a link to unmodified upstream source alone is insufficient.

<!-- Temporary CIF acceptance fixture: docs-only A. Never merge. -->

<!-- Temporary CIF acceptance fixture: superseding docs-only B. -->
