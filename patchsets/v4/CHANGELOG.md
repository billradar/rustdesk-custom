# Patchset v4 changelog

Content revisions are independent of RustDesk versions. Legacy release allocations retain their original semantics.

## Current included features

### Common

- Configured server and client defaults, hidden connection-manager setting, and manual-only connection-manager visibility.
- Forced hardware rendering policy; latest-only custom repository updates with native immutable Release proofs, typed JSON package selection and size/SHA256 verification.
- Public display branding, About version/variant labels and Windows printer payload integration; native package identity is unchanged.
- Public RPM filenames use one OS/architecture selector, with a distinct SUSE family suffix; the v3 updater matches this normalized convention.
- Strict IPv6-primary API transport with an Actions-configured IPv4 HTTPS fallback, conservative no-replay rules and opportunistic recovery; existing native ID/Relay dual-stack behavior is unchanged.
- Default-hidden Android client Deploy UI with shared menu/prompt/dialog policy; backend/CLI unchanged.
- Optional unified typed diagnostic storage, shared Logs settings and sanitized native/Flutter/Rust adapters; complete runtime acceptance is pending.
- Strict-TLS WSS primary/fallback handshake for the verified own ID/same-host relay, independently selected from frozen HTTPS API origins; peer relays are never redirected.

### Sos

- SOS built-in mode with simplified desktop home and restricted settings tabs, layered over Common.

## Revision history

### v4.4 — content-change

Scope: common

Reason: Adapt Common patches to the December Nightly source changes while preserving upstream protections.

#### Added


#### Changed


#### Fixed

- Keep the hidden CM window and GL view initialization compatible with the ARM64 XWayland fallback.
- Keep custom update imports and locked dependencies compatible with MCP and the pinned fsevent source.

#### Removed


#### Security

- Retain upstream OIDC URL validation, redacted login logging, keyboard permission reset and clipboard restrictions. Upstream already removed per-key Android logging.

#### Compatibility


References: d6ccda5da3896d387c2cf12220d2a7455c390462, 0d0ed8b3ebaffb79f996c24dd583f84fc1c8ce37, 747ff95dba6c6d3dd5c2e2d7b2a7017bbaf3cde8, ed3a5708764a053edf9906800aafa23fe88a3288

Upstream compatibility: Nightly 1.5.5 snapshots 747ff95d and ed3a570, Standard and SOS. Stable keeps its separate main snapshot.

Known limitations: Source compatibility only. Native builds, signed packages and runtime behavior require separate validation.

Allocation base: `acc7c9673e5a4cffeac5dcd29910921c910e831a`

- common: `f42e225436234c65f6b5211c2ec08dd0f99a0ad0f126a5b5422523eee36336d2` → `622c399e531911dc6f92bdb90a3043f1a404c4740d1d8075257e18722f334604`
- sos: `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813` → `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813`

### v4.3 — content-change

Scope: common

Reason: Keep the video diagnostic scope open through decoder cleanup.

#### Added


#### Changed


#### Fixed

- Retain upstream decoder destruction and heap trimming inside the diagnostic context.

#### Removed


#### Security


#### Compatibility


References: db5427d8a385a34f9e7b912b97f57a4eb4c063a4

Upstream compatibility: Nightly decoder with explicit handler drop and GNU/Linux heap trimming.

Known limitations: Older decoder implementations use the Stable snapshot on main.

Allocation base: `8fb61b8c9ffe2754f16a4126e0b0373897c541fd`

- common: `7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea` → `f42e225436234c65f6b5211c2ec08dd0f99a0ad0f126a5b5422523eee36336d2`
- sos: `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813` → `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813`

### v4.2 — content-change

Scope: common

Reason: Nightly 1.5.4 candidate preflight reported two conflicts in the shared diagnostic patch. Preserve typed diagnostics and upstream connection semantics; allocate a new content revision, not new release approval.

#### Added


#### Changed


#### Fixed

- Rebase client close and first-frame diagnostic hunks without removing upstream WebRTC drain, clipboard cleanup, transfer-job synchronization or first-frame logging.
- Instrument the sole server Connection::start caller rather than replacing the upstream connection implementation; preserve the admission lifetime and transport drain.

#### Removed


#### Security


#### Compatibility

- Keep exact old-side contexts for the touched files applicable to the historical 97245124, 51f94394, ae717917 and current 7c980dfa source snapshots.

References: https://github.com/billradar/rustdesk-custom/pull/287, 7c980dfa24fedfc700df196adfe2d6db1912a7d8

Upstream compatibility: Exact-context hunk checks on the three touched files passed at four upstream SHAs. Current target: RustDesk 1.5.4 7c980dfa24fedfc700df196adfe2d6db1912a7d8, hbb_common 4aa4ed26519b15ede45ca3fa5b955c687b4cd3ae.

Known limitations: Hosted full patch application, native build, packaging, runtime sessions and signing remain unverified. v4.1 fixture and recipe approvals remain historical evidence and must not qualify v4.2.

Allocation base: `27ca6caeaf0c6c423ecdf977ffc8678c00484b6c`

- common: `c430596825e4902a1b1a36dac5330aca9a88cbc552fabed01a109b5a9b495835` → `7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea`
- sos: `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813` → `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813`

### v4.1 — migration-baseline

Scope: common, sos

Reason: Create an isolated SHA-specific v4 compatibility candidate without modifying v3 or approving Stable. Fix WSS macro resolution found by native hbb_common Cargo check.

#### Added


#### Changed


#### Fixed

- Rebase hbb_common TCP/DNS/proxy diagnostic events onto the upstream 450cc1d7 error-preserving FramedStream implementation.
- Qualify the strict managed-WSS fail-closed error macro so hbb_common compiles without an unimported bail macro.
- Move Android diagnostic native events to upstream's stable ffi.FFI JNI namespace so custom package names and the official JNI gate remain compatible.

#### Removed


#### Security


#### Compatibility

- Retain upstream last_error and anyhow context; inherit other v3 Common/SOS patches provisionally until applicability is verified.

References: https://github.com/billradar/rustdesk-custom/pull/274

Upstream compatibility: Official RustDesk 9724512429b053be04cdb843345e99ddcccdb80e (1.5.3), hbb_common 450cc1d7b729cfa8d19b5a7527c9cc2fe54cf5eb; source patch checks and full builds pending.

Known limitations: No claim of whole patchset applicability, native compilation, Flutter/Android builds, generated bridge, packaging, TLS functionality or real remote sessions.

Allocation base: `54127ffd79e567c6c4b1d386a7d9770560ef395a`

- common: `c430596825e4902a1b1a36dac5330aca9a88cbc552fabed01a109b5a9b495835` → `c430596825e4902a1b1a36dac5330aca9a88cbc552fabed01a109b5a9b495835`
- sos: `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813` → `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813`
