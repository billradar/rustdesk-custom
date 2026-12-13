# 工作流与发布流程

## 1. 工作流职责

| Workflow | 主要职责 |
| --- | --- |
| `.github/workflows/ci.yml` | 对 PR、push 和手动运行进行变更分类；文档专属变更走轻量路径，功能变更进入来源解析、兼容性和资格验证 |
| `.github/workflows/compat-check.yml` | 可复用的上游来源、补丁集、架构契约和兼容性检查流程 |
| `.github/workflows/prepare-source.yml` | 准备带有明确来源身份的 Standard / SOS 源码 |
| `.github/workflows/build.yml` / `build-platform.yml` | 规划构建目标、执行平台构建并传递产物身份 |
| `.github/workflows/build-stable-windows.yml` | Stable Windows 构建入口 |
| `.github/workflows/build-stable-platforms.yml` | Stable Linux / macOS 等平台构建入口 |
| `.github/workflows/build-stable-android.yml` | Stable Android 构建入口；可选生产签名在独立的受保护 Job 中执行 |
| `.github/workflows/tag.yml` | Stable 解析、revision 预检、构建、产物聚合、可选 Android 生产签名及 Dry-run / Draft / Release 决策 |
| `.github/workflows/upstream-main-compatibility.yml` | 统一定时入口，记录提交差异并调度 Nightly 和 Stable 私有草稿 |
| `.github/workflows/android-yubikey-signing-test.yml` | 需要手动触发并明确授权的 YubiKey 签名冒烟测试，不发布或提升 Release |

本表用于导航。触发器、输入、权限、条件、Job 依赖和发布语义均以当前工作流文件为准。不要引用仓库中不存在的旧工作流名。

## 2. 普通 CI

Pull Request、受支持的 push 或手动触发首先进行变更分类：

- 所有变更均明确属于文档时，执行轻量文档验证，不运行无关的完整构建、资格验证、生产签名或发布。
- 任何功能或有歧义的变更都进入功能性验证。
- `force_rebuild` 是 `ci.yml` 的输入，用于请求完整功能性路径；不能据此推断 Stable 工作流也有同名输入。
- 不得通过忽略错误、放宽契约或错误设置路径过滤，让必需检查变成永久 Pending。

## 3. 上游调度与变更记录

Main 锁定 rustdesk/rustdesk 默认分支并并行记录差异、调度 Nightly 和检查 Stable。历史任务独立于构建资格。首次显示最近 20 条提交，后续比较上一次快照，摘要给出作者、日期、提交链接、文件增删行数和完整比较链接。可下载 history.md 和 history.json，保留 90 天。每次最多记录 1000 个提交和 300 个文件，超出时显示提示。

Nightly 和 Stable 分别重建各自的私有 Draft。Main 通过 workflow_dispatch 调度签名，ANDROID_PRODUCTION_SIGNING_ENABLED 为 true 时由原有 YubiKey 任务完成。任何补测仅允许 dry-run。正式发布仍由所有者手动操作。

Stable 路由优先查找成功的 Stable Dry-run、Nightly Dry-run、Nightly Draft（验证同次尝试的签名证明与完整矩阵），以及可信手动/Formal DRF 完整矩阵证据，以上游官方 SHA 和版本为兼容性准入键。历史自定义仓库 SHA、补丁哈希和 Recipe Digest 用于核对原任务的证据完整性，不要求与新 Draft 相同；非 main 证据仍需可信 Git 来源。旧版 Nightly Compatibility 任务保留为后备验证。证明缺失时按官方 Stable 标签补测，通过后下次轮询进入 Stable。

手动选择 `draft` 时，`compatibility_proof` 可以留空，`upstream_ref` 留空则选择最新官方 Stable。受保护 main 上的 admission-only 任务自动检索并验证历史兼容性证据，冻结官方 tag 与 Proof 后派发真正的 Draft 构建。不需要手工填写 Proof，不会再次运行 dry-run。无有效证据则停止，定时路由负责补测。admission-only 不计入构建重试，也不会创建或发布 Draft。

## 4. Stable 资格验证与发布

历史 Stable 锁通过 `stable_router._historical_patchset` 校验记录中的精确版本映射；退役状态不应阻止读取旧记录。该历史解析器不提供未知版本回退，也不参与新构建准入。新发现、源码准备和 worker 准入仍使用 active-only Profile API，继续禁止 v1/v2；锁缺失、来源或身份不符仍停止路由；唯一例外是可从 GitHub API 核实的首次尝试 Source Resolver 失败、Source Lock 步骤及所有后续任务均跳过的记录，该记录未开始构建，不计入构建重试。

Stable 跨任务兼容性准入以**准确的官方上游 Stable 版本/SHA + 完整矩阵验证**为约束；进入 Draft 后独立生成 Source Lock，锁定当前自定义提交、当前补丁集和签名策略。历史兼容性任务仅提供兼容性证据，不复用历史二进制。

~~~text
发现官方 Stable Release
       ↓
Stable 路由 / 解析准确上游 SHA，并生成私有 Draft
       ↓
Draft / Revision 预检
       ↓
校验当前任务 Source Lock 及目标身份
       ↓
准备源码与平台构建
       ↓
产物验证和聚合
       ↓
Android 生产签名（仓库变量开启且所有授权门禁满足时）
       ↓
最终聚合与发布预检
       ↓
Dry-run / Draft / Release
~~~

重要规则：

1. 历史兼容性证据可跨自定义仓库提交复用，但必须匹配官方上游 SHA、完整矩阵及原任务证据；不得将原任务的资格记录或构建产物冒充当前 Draft 的产物验证结果。
2. 预检发现同版本/同 revision 的既有产物时，按门禁结果处理；不要手动覆盖或删除以绕过防重。
3. Dry-run 不代表 Release 已创建或发布。
4. Draft 和正式 Release 是不同操作；正式发布必须明确请求并通过完整聚合门禁。
5. Stable router 仅在官方版本高于最近一个已完成 Stable 版本时自动触发已签名的私有 Draft，不会公开发布。手动运行默认使用同一版本门槛；显式设置 `allow_same_version` 后才继续检查同版本身份。Stable 发布预检校验完整构建身份、资产清单和 SHA-256 摘要；相同完整构建已存在时跳过，活动构建时不重复派发。
6. Android 生产签名属于受保护的独立 Job，不是普通构建的一部分。

Stable 去重身份包括上游 SHA、按 Stable 版本边界选中的补丁集及其 Common/SOS 补丁哈希、
Wayland 开关和启用时的策略 SHA-256，以及 Android 签名策略。自定义仓库提交 SHA 仍记录为来源信息，
但普通仓库提交不改变构建身份。身份相同才复用版本修订号；修订号仍使用
`v版本-custom.v补丁集.序号`，不同身份会取得新的序号。复用前检查完成标记、身份字段、
准确资产清单、已上传状态、大小及 GitHub 提供的 SHA-256 摘要；不完整或不匹配时停止。
正式发布已有 Draft 时，会再次核对身份和资产，再执行 Draft 到正式 Release 的状态转换。
旧版 v3 记录会在核对其记录的来源 SHA、所选补丁内容哈希及其他构建策略后复用；不符合时不会复用。

## 5. 推荐的 Stable 操作顺序

1. 确认待验证的自定义提交、官方上游 ref 和解析后的 SHA。
2. 在 `ci.yml` 中对目标执行所需资格验证，并确认该记录对应准确的自定义提交和上游身份。
3. 等待所有必需目标、产物验证、聚合和资格 Job 成功。
4. 在 Stable Release Pipeline 中查看当前 `release_mode` 选项，选择准确上游 ref 和所需模式。
5. 首次验证使用 dry-run；确认门禁、revision 和产物身份正确后，才按实际需求创建 Draft 或发布。
6. 如涉及 Android 生产签名，额外确认专用 Runner、Environment、显式授权条件、证书身份以及 APK v2/v3 验证。
7. 记录最终 Workflow URL、自定义 commit SHA、上游 SHA、patchset、产物验证和真实发布结果。

修改工作流输入或触发方式后，应同步更新本文并核实所有引用；不得保留已经删除的工作流名或过期的输入说明。

## Wayland unattended build

Only legacy Nightly sources use the internal four-target [Wayland workflow](wayland-unattended.md). Stable and unified Nightly use ordinary Linux targets.

## Unknown-interface review automation

The upstream-main monitor provides patch/API, bridge and Flutter compatibility
signals only; it does not collect native platform fingerprints or propose
interface-review PRs. Its reviewed bridge/build recipe gate remains in place
before executing dependency or generator commands.

For Nightly HEAD, interface reports are diagnostic. Stable and Formal keep their separate approval policies. A successful Nightly does not qualify a Stable release.

## Nightly 同步与构建

自动和手动 Nightly 读取 rustdesk/rustdesk 默认分支的最新提交，用完整 SHA 读取版本、选择补丁并绑定产物。路由与下游解析的 SHA 必须一致。构建不依赖官方工作流结果或预审接口指纹。历史运行 ID 仅用于隔离试跑。

构建复用 Tag 的 `prepare-source.yml`、Windows/Linux/macOS/Android 构建核心，
从同批 Common 补丁源码分出 Standard/SOS；目标及 ARM64/amd64 范围来自同一平台矩阵。
Android 仍仅 Standard。Windows ARM64 作为实验性目标由平台矩阵默认加入 Tag/Nightly，安装包通过架构与来源校验后随发布资产附带；普通 CI 仍不自动构建它，运行时资格待补充。
只有旧版 Nightly 会单独验证四个 Wayland 目标。
构建接口变化由实际工具解析、补丁和构建结果验证。

自动路由和手动构建按上游 SHA 与 Common/SOS 补丁哈希去重。已成功或仍在执行的批次不会因 main 更新而重建。
HEAD 对同一 main 提交最多尝试三次，自动重试间隔至少六小时。耗尽后等待上游、补丁或 main 更新。取消或身份不明的运行仍需核查。
故障面板记录每个失败任务的首个失败步骤和编号。基础设施故障的单任务恢复继续使用独立的 BRF 规则。
旧运行标题和同运行 discovery 产物会用于迁移期识别；无法安全确认的历史身份不会用于复用产物。

全矩阵和同批来源验证通过后，安装包、SHA256SUMS 与验证报告出现在
`nightly-qualification-<run-id>` Actions 产物中；单目标失败不会发布完整批次。
Nightly 的 `release_mode` 默认 `draft`：仓库变量开启时，主分支的直接签名 job 绑定 Android
生产签名 Environment 与 YubiKey，全部构建和签名验证通过后创建 prerelease Draft。变量关闭或未设置时，跳过签名并在来源验证后附带未签名 APK。
普通构建 job 不接触 PIN，Draft job 也不接触 PIN；Nightly 公开发布已屏蔽，只保留 dry-run 和 Draft。
`dry-run` 跳过签名和草稿，汇总原始测试签名 APK，支持在 development 验证。
所有 Nightly 输出只使用固定的 `nightly` Git tag 和最新一份 Release，不为每天创建独立历史 Tag。
全矩阵、签名、来源和校验和验证通过后，首次创建 Draft 会明确创建真实的 `refs/tags/nightly`；
已有该 ref 时使用 GitHub 的 `PATCH force=true` 直接移动到本次自定义仓库提交，绝不采用先删除 Git Tag 再创建的方式。
只有经过归属和证明验证的旧私有 Draft 才能刷新；公开 Release 不会被隐藏或替换。新产物上传验证后仍保留 Draft。
刷新私有 Draft 时 Release ID 及 `untagged-*` 下载 URL 可以变化，不保证固定；构建或验证失败时不会开始替换；身份、tag 所有权或远端
资产校验不符合预期时停止。相同来源与构建配置仍按去重规则跳过，不重复构建。
运行时与真实远程连接状态保持未测试，构建成功不能证明锁屏兼容。

定时工作流需要合入 main 后才会生效；代码/契约检查通过与真实全平台构建成功应分别报告。

### Nightly signing and Draft contract

The user explicitly requested Tag-equivalent signing and Draft stages. The router
requests `release_mode=draft`; public Nightly publication is disabled. Signing and release writes are restricted to
repository main, the exact Nightly workflow reference and workflow_dispatch;
development must use dry-run. The direct Android signing job shares Tag's Environment, runner labels,
PIV identity, v2/v3 requirements and physical-key concurrency lock. The input APK
channel must match `SIGNING_CHANNEL`; Nightly receipts also record the channel.

The complete parent aggregate requires all three production-signed Android ABIs
in Draft mode when signing is enabled. If it is disabled, the aggregate
uses validated unsigned Android build artifacts instead. A separate contents-write job downloads the exact
same-run Android packages and optional Wayland pair and revalidates them before any
write. It scans completed build logs, then refreshes the fixed `nightly` tag and
Release only after validation succeeds. Refreshing a private Draft first rechecks its
workflow ownership, unchanged metadata and Draft state, then deletes it and creates a
new Release ID; even an exact matching Draft is not reused in draft mode. The moving
Git tag is retained and moved to the validated custom build commit when needed.
New packages and both attested JSON files are uploaded and verified by name, size and digest.
Nightly refuses to hide/delete an already public canonical Release. Verified output remains a private Draft, with identity in attested JSON; no public mode or native proof generation is available. A release-write concurrency
lock prevents overlapping builds from replacing each other's assets. Windows/macOS
signing status remains the same as Tag (not enabled).

The Nightly discovery record stores the resolved selection. The
workflow serializes matching upstream/mode/Wayland batches, and the resolve job checks
prior runs before source preparation. A successful dry-run cannot suppress a signed
Draft batch. This workflow must be merged to main before production signing/Draft
can execute; unit and CI checks do not prove a hardware signing operation occurred.

### Android production signing switch

Stable Tag and Nightly read the GitHub Actions repository variable
`ANDROID_PRODUCTION_SIGNING_ENABLED`. Set it to the string `true` to request the
protected YubiKey signing job. Set it to `false`, or leave it undefined, to skip
that job and publish validated unsigned Android packages. The switch is part of
the Stable build identity, so a Draft made with one signing mode is not reused
after changing modes.

For a cloned repository, configure this variable under **Settings → Secrets and
variables → Actions → Variables**. Enabling the switch does not provision a key:
the clone also needs its own protected runner, Environment, PIN secret, and
reviewed Android signing identity. Never claim the original repository's
certificate identity for a different key.

Stable 手动和自动构建均自动计算并锁定构建身份，不提供身份输入框。自动路由读取同一运行生成的身份锁进行去重和重试计数；活动运行尚未生成锁时保守跳过，已结束运行缺少锁时停止并要求检查。锁文件绑定本次运行、仓库提交、上游版本/SHA、补丁哈希、Wayland 和签名策略，以下游必需的摘要校验防止漂移。强制重建/覆盖旧发布开关暂不恢复，旧发布保持不可覆盖。


## Stable 草稿与 Git tag

Stable Release 的 `tag_name` 与 Git 引用 `refs/tags/...` 是两件事。草稿页面的 `untagged-*` 是 GitHub 的内部地址，不表示仓库把版本名称设置成了 untagged。单独创建真实 Git tag 也不保证草稿页面 URL 立即变化；不要为改变地址而自动发布 Release。

Stable 自动化在完成产物、架构、来源和上传清单校验后，显式创建 `v{上游版本}-custom.{补丁修订}` 的不可变 Git tag，指向本批产物记录的 `custom_repository_sha`，而非上游仓库 SHA 或稍后变化的 main HEAD。草稿仍保持 `draft=true`。

已有轻量/附注 tag 只有在最终指向同一提交时才可复用；同名异提交立即失败，绝不强制更新或删除。引用创建失败时保留草稿并停止，不提升令牌权限。旧草稿在用户明确选择发布、且原有身份与远程校验全部通过后，也会检查/补建 tag，再进行原有发布动作。此修改不批量修复历史草稿，也不主动发布任何草稿。


Nightly 私有草稿刷新采用删除重建，当前草稿在本地产物、签名、清单和日志校验完成前不会删除。删除前再次检查草稿归属和完整状态快照；删除后确认旧 Release 不存在，才创建新 Release。保留同源成功构建去重，不为刷新日期强制重编译。删除重建存在窗口：若删除后创建或上传失败，该次可能暂时没有完整草稿；Actions 产物仍保留，可按原流程恢复。新草稿只有上传摘要全部匹配才标记 complete。

[GitHub 对 `created_at` 的说明](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)指出它可能表示关联 tag/commit 的日期，不能保证删除重建后页面 “drafted … ago” 一定刷新；不要伪造提交时间或创建空提交。说明末尾单独记录真实 UTC 产物校验完成时间和 Actions 运行链接。这个字段不参与源码/构建身份，也不代表 Runtime 测试或公开发布。


**Draft Tag 绑定校验（Stable 与 Nightly）：** 已创建的真实 Git Tag 与 GitHub Draft 页面 URL 是不同层次的对象。
Stable `qualification.py` / `channel.py` 会在通过产物校验并确认不可变 Git ref 后，显式更新
Release 的 `tag_name`、`target_commitish` 和 `draft=true`，并检查 API 回执。
Nightly 首次 Draft 也会创建真实 `nightly` Git ref，后续只移动该固定 ref；更新和上传失败不能标记
`automation_state=complete`。任何情况下都不得为了去除 GitHub 页面上的 `untagged-*`
而擅自将 Draft 公开发布。`untagged-*` 可能仍是 GitHub 的内部 Draft URL，即便 REST API
的 `tag_name` 和真实 Git ref 都正确。使用 `gh api repos/billradar/rustdesk-custom/git/ref/tags/<版本>`
和 `gh api repos/billradar/rustdesk-custom/releases` 分别验证真实 Git 引用和 Draft 元数据；
不要把浏览器 URL 当作 Git Tag 的唯一证据。

Nightly 维持**最新一份**策略：仅创建/移动 `nightly`，新草稿完成后清理同通道旧 Release；
替换草稿涉及多个非原子 API 操作。如果新产物上传中途失败，可能产生尚未完成的 Draft，
必须检查并重试，不能承诺在所有故障情况下旧附件始终可下载。

## Release names and rerun reports

Public package names are normalized once or repeatedly to the same name by
`scripts/release/naming.py`. Standard has no variant token; SOS has `-sos`.
Linux DEB normalization strips an existing OS/architecture prefix even when the
extension immediately follows it. v1/v2 RPM names retain their legacy architecture suffix for immutable client
selectors. v3.2+ emits `.rpm` or `-suse.rpm` after one OS/architecture prefix and
uses matching client selectors; see [RPM asset naming](rpm-asset-naming.md).
No historical asset is renamed by this change.

Aggregation reserves every public filename before copying packages into a fresh
asset directory. Duplicate normalized names, reserved checksum names, symlinks,
and an existing destination fail the aggregate gate; no payload is overwritten.
Wayland attachment retains its independent collision and provenance checks.

Rerunnable discovery, qualification and compatibility reports use
`<base>-<run_id>-attempt-<run_attempt>`. Readers select the newest available report
for the same run up to its current attempt, with legacy unsuffixed fallback.
A failed-jobs-only rerun can reuse an untouched job's prior report; a newer report
replaces that job's older failure. Missing or malformed evidence does not create
a successful gate. Immutable prepared-source, installer and signing payload names
remain unchanged. Run `python3 -m scripts.release.artifacts_contract` together
with qualification, Nightly and summary contracts after changing these handoffs.

## Public release integrity format

New Drafts upload installers and `update-manifest.json` only, without a custom
proof asset or public `SHA256SUMS`. Main-only aggregate jobs retain internal SLSA
build evidence for pre-publication qualification. Manual immutable Stable
publication generates GitHub's native Release proof, which v3.4 clients verify.
Nightly stays Draft-only. Legacy custom-proof inventories require a fresh Draft;
historical objects are never silently rewritten. See
[Release inventory and native attestation](release-attestation.md).

Stable Tag 创建 API 成功后，读取 API 可能短暂返回 404（运行 43146078797
的 Draft 作业在此失败，事后已确认 Tag 指向正确构建提交，33 个资产仍保留
在私有 Draft）。创建后的回读最多尝试 5 次，间隔 1、2、4、8 秒；只重试
“引用暂不可见”，不重复 POST、不移动引用。出现错误 SHA、无效响应、权限
或其他 API 错误立即失败；超过次数仍不可见也失败，不以 POST 成功代替验证。
已有 Draft/Tag 不应通过重跑整套 CD、删除或覆盖来恢复，必须先核对实际状态。

### Attested JSON and human release notes

New release automation uses schema-v2 `update-manifest.json` for build identity,
options and installer inventory. Internal registry build evidence binds its exact
bytes before publication; GitHub native Release evidence binds the published
manifest and installers. Stable preflight and Nightly reuse/ownership/cleanup
verify manifest/API digests and registry build evidence,
not Release body markers. Body contains upstream notes and human customization
changes only. Detailed patch hashes, audit limitations and compatibility records
remain in repository records and JSON. Legacy schema-v1/checksum/body-only objects
fail closed and require explicit review; existing historical Releases are not
silently rewritten. Current v3.4 clients verify native Release proofs and typed selectors;
historical clients need a manual upgrade. See [Client updates](client-updates.md).

Stable 的构建流同样只保留 dry-run/Draft。公开发布由手动触发的 [publish-stable.yml](manual-stable-publication.md) 完成；它核验并发布指定 Draft，不重新构建或上传附件。
