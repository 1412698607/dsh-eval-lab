# 从一次失败生成待审核的回归用例

一次工单创建超时后，调用方直接重试。服务端去重，最终只有一张工单，回复和结束状态都正确。要单独检查“重试前有没有查询”，可以从这次失败提取原有的 `ticket_recovery` 断言，在同一份录制上再次判分。整个过程离线完成，不调用模型。实现范围见[修改记录 148](changes/2026-12-13-148-regression-candidates.md)，状态化任务准入条件见[联合复查 149](changes/2026-12-13-149-ticket-candidate-review.md)。

## 选取提交后盲重试的反例

在仓库根目录使用 PowerShell、Python 3.12+ 和 Node.js 22.8+。下面的[工单恢复演示](ticket-recovery.md)使用固定合成策略。每轮使用新目录，保留之前的结果。

```powershell
$id = [guid]::NewGuid().ToString('N')
$demo = "runs/recovery-$id"
$candidate = "runs/candidate-$id"
npm.cmd run demo:recovery -- --output-dir $demo
if ($LASTEXITCODE -ne 0) { throw 'Recovery demo failed' }

$index = Get-Content -LiteralPath (Join-Path $demo 'index.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$rows = @($index.scenarios | Where-Object { $_.fault -eq 'after_commit' -and $_.scenario -eq 'ticket-blind-retry' })
if ($rows.Count -ne 1 -or $rows[0].reasonCode -ne 'ticket_blind_retry') { throw 'Expected one blind retry' }
$evidence = Join-Path $rows[0].evidenceDirectory 'evidence.json'
```

演示退出 0 表示十个场景各自符合预期。选中的任务本身为 `failed`。也可直接将 `$evidence` 指向已有单任务的 `evidence.json`，同一目录须保留 `case.json`、引用的录制及运行报告。

## 生成候选并只读核对

```powershell
npm.cmd run candidate -- --evidence $evidence --output-dir $candidate
if ($LASTEXITCODE -ne 0) { throw 'Candidate creation failed' }
npm.cmd run candidate -- --evidence $evidence --verify $candidate
if ($LASTEXITCODE -ne 0) { throw 'Candidate verification failed' }
```

`--output-dir` 指向源任务目录之外、尚不存在的目录。`--verify` 接收已生成的候选目录，需要同时提供原始证据。两种模式都先按原用例重评，再用候选在同一份证据上复验。执行须为 `completed`，录制须为 `complete`，任务及必需断言汇总须为 `failed`，结构化诊断须可用。若存在已保存的 `evaluation.json`，还会核对其身份和判分信息。仅诊断项失败、预算中止或证据不足的任务不能生成候选。

保存的评测即使与重评分数相同，若[任务或录制关联](evaluation-format.md#已保存评测的关联)互相矛盾，也不能生成候选。工单任务还会核对合成查询的调度条件，避免把不可能出现的超时提取成策略失败用例。

如果任务使用状态化工具，须由 `evidence.json` 的 `environmentSnapshotSha256` 绑定快照。运行报告还须能确认宿主正常关闭、执行协议完成、请求与会话和模型配置一致。仅提取回答类断言时也要满足这些条件。普通非状态化任务仍可使用不带运行报告的旧证据。

本例先输出 `candidate=created`，再输出 `candidate=verified`。两次都是 `status=pending_review`、`omitted=2`。断言 `recovery` 的失败原因码为 `ticket_blind_retry`。对照 `locations` 和原任务 `runtime.json` 的 `environmentSnapshot.ticketState.attempts`，可核对这条时间线。

| 事件序号 | 调用方所见 | 服务端记录 |
| --- | --- | --- |
| 2、3 | 首次创建返回超时 | `timeout_after_commit`，已创建 `T1` |
| 4、5 | 未查询就再次创建，得到 `T1` | `deduplicated`，复用原工单 |
| 6 | 最终答复 `done` | 仍只有一张工单 |

候选目录只含两个文件。

| 文件 | 审核内容 |
| --- | --- |
| `candidate.case.json` | 保留原 `caseId`、输入、环境、配置、预算及其他非断言字段。按原顺序保留全部失败的必需根因和沿 `after` 追溯的前置断言，共用依赖只保留一次。精确期望值、匹配模式和角色均沿用原定义 |
| `review.json` | `source` 给出任务身份和相关源文件摘要。`focus.roots` 给出断言 ID、类型、原因码和事件位置，缺少位置时为 `[]`。`prerequisiteIds`、`omittedAssertionIds`、`blockedAssertionIds` 分别列出保留的前置项、全部省略项和其中被前置条件阻塞的必需项 |

本例保留 `recovery`，省略已通过的 `answer` 和 `end`。其他用例中，阻塞项即使显示 `failed` 也不单列为根因。诊断项不会被提升为必需项。工具结果、模型回答和最终状态都不会被拿来改写期望值。

审核时可用 `review.json` 的 `candidateFileSha256` 核对候选用例文件的实际字节。`focus.caseSha256` 对解析后的用例按项目规则统一序列化再计算，两个摘要通常不同。

## 区分核对、判分与规则比较

```powershell
$case = Join-Path $candidate 'candidate.case.json'
python -m dsh_eval --case $case --evidence $evidence
$LASTEXITCODE  # 预期为 1
python -m dsh_eval --compare-assertions $evidence --candidate $case
$LASTEXITCODE  # 预期为 0
```

| 命令 | 本例退出码 | 含义 |
| --- | ---: | --- |
| `candidate --verify` | 0 | 从原证据重新生成的两个文件均逐字节一致，原任务身份、保留规则、评分结果与原因均一致 |
| `--case … --evidence …` | 1 | 候选仍能判出这次失败。单任务通过返回 0，不可评返回 2 |
| [`--compare-assertions`](evaluation-format.md#同轨迹断言对照) | 0 | 两侧均可判分，比较完成。原版与候选都失败，可按断言 ID 查看省略项。比较命令不会核对 `review.json` |

## 拒绝原因与输出边界

候选命令成功返回 0，拒绝或参数错误返回 2，Python 入口捕获键盘中断返回 130。出错时先看终端中的类别。

| 类别 | 检查方向 |
| --- | --- |
| `not_eligible` | 查看执行、录制和必需断言的判定，确认选中了可评且失败的任务 |
| `invalid_source` | 检查原始文件是否齐全、身份与判分是否相符，以及处理过程中源文件是否发生变化。状态化任务还要核对快照绑定、正常退出和实际请求路由 |
| `invalid_output` | 检查输出是否位于源任务之外，生成目标是否已存在，目录是否可写并支持排他重命名 |
| `verification_failed` | 检查候选目录内容和同轨迹复评结果。重新排版、调整 JSON 键顺序、改动换行或加入额外文件都会破坏逐字节核对 |

源文件与候选目录应使用普通路径，避开符号链接和 Windows 联接点。两个候选文件须为普通文件，不能有其他硬链接。生成时先在同一文件系统暂存，再通过独占重命名发布，避免覆盖已存在的目录。Windows 使用目录重命名，Linux 依赖 `renameat2(RENAME_NOREPLACE)`，macOS 依赖 `renamex_np(RENAME_EXCL)`。平台或文件系统缺少相应能力时拒绝发布。只读核对无需发布目录。

## 人工审核后再决定是否采用

1. 从原事件确认失败原因，核实原断言确实表达业务要求。检查被省略的约束在今后的回归中是否仍须保留。只检查恢复决策会漏掉最终答复格式的退化。
2. 推荐将产物保存在 Git 忽略的 `runs/` 下。`candidate.case.json` 保留输入、环境文件和配置，可能含敏感内容。`review.json` 也包含标识符和相对文件名。分享前逐项检查，完整离线评分和比较输出同样可能包含原文。
3. 将审核意见写在候选目录外。需要脱敏或调整断言时，另建用例并独立验证。摘要只能检查现有材料的一致性，无法认证被共同改写的源与候选。保留原始证据供后续核对。

同轨迹复评只能说明已有失败仍可被识别。修复后的行为需要另行验证。命令不会重新执行任务、自动修改用例库或纳入回归基线。
