# GitHub Actions Summary Dashboard

Summary 是展示层，不参与补丁选择、构建成败、资格、恢复次数、签名授权或发布判定。公共渲染器位于 `scripts/validation/summary.py`；只读证据收集器位于 `summary_dashboard.py`。

## 展示结构与数据来源

- **总览**：读取 GitHub Run/Jobs API 的实际名称、结果、Run ID、Attempt、Commit、成功/失败/跳过/取消数量，以及创建至最后 Job 完成的墙钟耗时。耗时包含等待与部分重跑之间的间隔。运行中快照按采集时刻计算，并显示 RUNNING，不提前声明最终通过。
- **构建目标与上游**：目标来自真实 Job 名称；上游版本/SHA 来自同一运行的 discovery/Stable lock Artifact。锁文件须匹配运行 ID 和自定义仓库提交；不以当前最新上游版本替代该运行的固定来源。
- **兼容性**：按 Standard/SOS 合并同一 SHA、patchset 的实际 JSON 报告，分别列出 Patch Apply、Rust Compile、Flutter Analyze、Build System、SDK Preflight 和 Overall Compatibility。原有 JSON 字段继续保留，并补充实际失败的检查项。
- **恢复**：仅接收真实恢复控制器产生的决策，包括故障 Job、分类、选中的 Job、当前 Attempt、作出决策的 Attempt、既定最大次数及是否需要人工处理。发起重跑后，两种 Attempt 可能不同，因此分别显示。展示不额外派发重试。
- **契约测试**：模拟场景仅保留完整控制台日志。测试运行期间隔离 `GITHUB_STEP_SUMMARY`，测试结束后根据 unittest 的真实结果写入一张计数卡；失败原因折叠显示，不生成正式恢复卡片。

同一 Step 中，同一 section key 会替换旧内容，而不是重复追加。prepare 成功阶段等待后续实际 Rust/Flutter 阶段生成概要；prepare 失败仍立即展示失败。JSON、变更文件和诊断放在 `<details>` 中，超过显示大小限制时保留 Artifact 为完整证据来源。

## 状态含义

| 状态 | 含义 |
| --- | --- |
| PASS | 有实际成功执行证据 |
| FAIL | 有实际失败证据 |
| WARNING | 有明确告警，例如构建接口文件变化或 Flutter 非致命 warning |
| NOT RUN | 未执行或缺少足够证据；绝不推断为通过 |
| SKIPPED | 有明确跳过记录 |
| RUNNING | GitHub API 显示仍在执行 |

Rust Compile 指已有的真实配置 Rust probe，不代表完整客户端编译。桌面兼容性流程没有执行 Android SDK 预检时，该项为 NOT RUN；需要全部列出检查的 Overall Compatibility 不会因此显示为 PASS。原有 workflow gate 的结果单独列出，判定表达式保持不变。

CI 快照等待 CIF Required Gate 完成，门禁不依赖快照。CI 和发布观察器按构建任务显示 GitHub 结果、执行轮次和耗时。配对构建只显示一个任务，任务状态不能替代产物验收。

CI 原运行最后的 Dashboard Job 提供运行中快照。这个新增的纯展示 Job 是 advisory，失败仍可在日志中查看，但不改变已有构建和资格门禁；原有检查 Job 不使用该豁免。Workflow 完成后的最终 Dashboard 由 `build-reliability.yml` 的只读 `ci-dashboard` Job 展示；它从 main 检出代码，只有 contents/actions read，无恢复或签名权限。该 Job 不进入原有 Tag/Nightly 恢复路径。观察 Workflow 必须先存在于 main，新增后不会主动扫描历史运行。

Stable/Nightly 的实际恢复任务继续使用原来的受保护来源与权限。其原始 `report.json` 保持保留，补充的 dashboard evidence 单独保存。现有兼容性 JSON、MD、log 与诊断 Artifact 均保留。专用硬件签名 smoke Workflow 的授权、稀疏检出和签名执行边界不变。

## 安全与兼容性

渲染仅使用标题、表格、Unicode 图标和 GitHub 支持的 details/summary/pre 子集，无 CSS、JavaScript 或外部图片。动态单元格转义 Markdown 和 HTML 特殊字符，移除危险控制字符；详细 JSON 按 HTML 文本转义。下载的 Artifact 只读取 JSON 数据，限制大小、路径和固定文件名，不导入或执行其中代码。

API 不可用或缺少数据时展示缺失/NOT RUN 提示，不伪造 0 个失败或 PASS。渲染和 Summary 文件写入异常不覆盖原有命令退出码、JSON 或恢复判定。

验证入口：

```bash
PYTHONPATH=. python3 -m scripts.validation.summary_contract
PYTHONPATH=. python3 -m scripts.validation.build_reliability_contract
python3 scripts/validation/repository_contract.py
```

模拟隔离、真实字段合并、Markdown/HTML 转义、去重、缺失数据、UTF-8 路径、Flutter warning、原失败退出码保留及只读观察器权限均有契约测试；现有 CI 域契约继续执行。

## 调度与历史耗时

共享面板列出从创建到启动等待最久的五个已执行任务。该间隔可能包含调度等待，不能直接归因于 Runner 不足。各任务的 BFP 缓存统计仅计入明确报告命中或未命中的资源。失败表展示首个失败步骤、任务日志链接和已记录的 BRF 分类。缺失分类保持为空，不影响重试决策。

历史查询最多读取一页 100 条记录，从相同仓库、工作流、分支和事件中选取最多二十次更早且首轮成功的运行。每个候选最多额外查询一页 100 个任务。排除跳过项后，仅保留任务名称集合相同且清单完整的样本。时间从创建算到最后更新，包含等待。只有本次也是首轮成功且基线非零时才显示相对中位数的变化。构建范围、发布模式和输入可能不同，不能据此直接推算加速比例。至少三个可比样本且耗时比中位数同时增加至少 25% 和 5 分钟时，面板显示提示，不改变门禁。无样本或历史查询失败时省略趋势表。

同一次运行内按任务全名对照较早失败和最新结果。恢复比例包含手动和自动重跑，不能作为 BRF 独立成功率。矩阵按任务标签分列，只有明确标注双变体的任务进入 Paired 列。签名、验收与草稿状态仅代表对应任务的 GitHub 结果。

## 发布优先与依赖复用

Stable 和 Nightly 草稿及 Stable 正式发布在整个运行期间持有同一并发组。CI 分类、原生矩阵规划和普通 dry-run 的来源解析仅在入口使用该组。GitHub 负责排队，等待时无需 Runner。队列最多容纳 100 个等待项，不能抢占已启动的任务，也不保证后到的发布插队。RELEASE_PRIORITY 设为 off 可让非发布入口绕过队列。草稿解析使用独立任务组以免等待自身。原有分支取消策略和签名锁保持独立。

快速检查对照 15 个基础目标的编译命令、共享依赖动作和频道入口。Linux 验证使用容器和 worker-pool，Wayland 保留独立发布路径。签名、发布、产物验收和恢复授权仍由各自流程控制。

桥接任务仅缓存 Cargo 下载归档。键按频道、执行环境、Rust 与生成工具版本隔离。CI 使用 CIF_BFP_CACHE，发布使用 CD_BFP_CACHE，设为 off 可关闭。不会复用编译结果或生成的桥接代码。

## macOS 配对编译试验

手动 CI 同时满足 CIF_BFP_DESKTOP_PAIR=on、CIF_PAIRED_SCCACHE=on、CIF_BFP_CACHE 未设为 off，且选中同架构两个变体时，才试用 sccache 0.12.0。安装时核对发行包 SHA256，失败时保持原编译路径。两个变体使用各自的源代码、依赖安装目录和验收报告。仅在这一台托管 Runner 上共享最多 2 GB 的本地 Rust 缓存，无远程上传。Standard 后重置计数，SOS 后停止服务并清理。关闭 CIF_PAIRED_SCCACHE 可回退。

对照试验需固定同一提交、上游及矩阵，分别执行关闭和开启缓存的配对构建，比较两次编译步骤总耗时和 SOS Rust 命中数。若无编译请求则没有加速证据。不得根据本地小样本或命中率调整发布策略。

## 重跑与产物对比

只读观察器在第二轮起，从仓库最近 300 个 Artifact 中查找前一轮在 main 上生成的 BRF 报告。仅在运行、提交、轮次、已接受的请求和唯一任务对全部匹配时展示后续结果。目标恢复与整轮成功分别显示。报告过期、手工重跑或信息不全时不推断发起人。此关联不能排除同一时刻的人工请求。

耗时策略集中在 scripts/validation/summary.py。对照查询约 30 秒后停止发起新请求。至少 10 个匹配样本时显示 P90，时间提示仅出现在 Summary 中。

使用 python3 -m scripts.release.compare_verified 依次传入两个独立构建的完整产物目录，须包含内部签名证明、清单和全部包。在独立的本地环境运行，需要 gh 和验证所需的访问权限。工具分别验证签名与文件内容，拒绝同一构建或不同来源与配置。输出列出文件名或内容有差异的产物。签名时间和封装元数据都可能导致差异，结果不授予发布权限。

## 依赖审计和全矩阵验收

运行 python3 -m scripts.ci.dag_audit 检查工作流与复用调用的依赖、输入、密钥声明、直接输出引用以及同名产物的生产顺序。动态产物通过调用参数、关键汇总依赖和实际运行回执核对。静态检查不模拟全部 GitHub 表达式或远程服务。

FULL 原生构建和普通 CD dry-run 分别在原生门禁和打包验收后核对回执。Summary 展示运行、轮次、提交、上游、目标总数和摘要。基础目标为 15 个，Nightly 单独启用旧 Wayland 构建时为 19 个。隔离构建不能替代普通发布流程的验收，也不能授权发布或复用产物。

快速检查使用内存中的工作流副本与合成回执注入错误。测试不取消真实任务，不发起重跑，不访问签名设备。
