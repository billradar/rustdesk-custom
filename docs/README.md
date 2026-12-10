# 文档入口

本文档集解释 RustDesk Custom 的**实现原理、运行边界和实际操作步骤**。历史阶段报告不再作为主文档保留；当前文档以代码、工作流和机器可读元数据为准。

## 按任务阅读

1. [系统架构与设计原则](architecture.md)：仓库解决什么问题、模块如何协作、哪些数据是事实来源。
2. [源码与补丁实现原理](source-and-patches.md)：如何锁定上游源码、选择补丁、生成可追溯的准备源码。
3. [构建与验证原理](build-and-validation.md)：平台矩阵、构建适配器、产物校验和资格验证。
4. [工作流与发布流程](workflows-and-release.md)：CI、上游兼容性检查和 Stable 发布各自负责什么，如何安全执行发布。
5. [日常操作手册](operations.md)：环境准备、修改、验证、提交流程，以及 Stable/Nightly 的 GitHub Actions 实际操作和安全重试步骤。
6. [Android 生产签名](android-production-signing.md)：生产签名的安全边界、授权条件和执行步骤。
7. [Actions Summary Dashboard](actions-summary.md)：真实运行数据、状态含义、折叠证据与模拟测试隔离。
8. [故障排查](troubleshooting.md)：按症状定位常见失败原因。
9. [客户端更新](client-updates.md)：latest 更新来源、版本比较、附件校验及系统安装流程。
10. [品牌文字定制](branding.md)：仓库变量、默认值、中英文覆盖及预留图片接口。

11. [CIF CI 框架](ci-framework.md)：统一入口、范围计划、并发与最终验证门。

## 阅读和修改规则

- 文档用于解释系统，不替代代码或机器可读配置。
- 当前行为以本分支实际代码和工作流为准；平台支持以 `metadata/platform/matrix.json` 为准，签名身份以 `metadata/signing/android-standard.json` 及签名工作流实际使用的身份元数据为准。
- 不得把“构建成功”写成“运行验证通过”，也不得把 Android 构建支持写成生产签名身份兼容已验证。
- 修改功能逻辑时同步检查对应文档；仅修改文档不应触发完整构建、生产签名或发布。
- 所有生产签名和发布操作必须遵循工作流授权门禁，不允许为了复现问题绕过门禁。

- [Wayland unattended build flow and gates](wayland-unattended.md)

- Nightly 同步、触发时间和构建门禁见 [工作流与发布流程](workflows-and-release.md#nightly-同步与构建)。

- [Release GitHub App authentication](release-app.md): exact-commit release permissions, one-time setup and credential boundaries.







- [Reviewed macOS ARM64 Flutter 3.44 migration](macos-arm64-flutter344.md)


- [Patchset content revision workflow](patchset-content-version.md)
- [Patchset release integration and immutable publication gates](patchset-release-integration.md)

- [Patch Profiles and candidate isolation](patch-profiles.md)

- [Release inventory and Sigstore attestation](release-attestation.md) — direct JSON integrity format, trusted workflows and client boundary.

- [Public RPM asset names](rpm-asset-naming.md) — all eight RPM names, matching client selectors and historical compatibility.

- [Manual Stable Draft publication and native Release proof](manual-stable-publication.md).

- [IPv6 API 主入口与 IPv4 备用策略及验证边界](api-failover.md)
- [v3 客户端 Deploy UI 隐藏范围与验证](audits/deploy-ui/report.md)

- [Unified diagnostic logs audit and acceptance status](audits/unified-logs/report.md)
