# 用人工盲评校准轨迹评测器

工具返回错误可以是任务要求的一部分。判读时先核对用户要求、调用顺序、实际返回和最终状态，再判断程序规则有没有表达这些要求。校准工具将原始保存结果、当前离线重评和候选规则分开，避免用新结果覆盖历史。设计与取舍见[校准方案](plans/grader-calibration.md)。

## 用已有归档开始

在仓库根目录运行，需要 Python 3.12+ 和 Node.js 22.8+。下例使用 PowerShell。所有子命令均离线工作，Node 仅用于检查已有录制。准备卡组和发布报告需要新的目录，建议放在 Git 忽略的 `runs/` 下。

```powershell
$deck = "runs/calibration-$([guid]::NewGuid().ToString('N'))"
$evidence = Read-Host '已有任务的 evidence.json 路径'
npm.cmd run calibrate -- prepare --evidence $evidence --output-dir $deck
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the deck' }
npm.cmd run calibrate -- show --deck $deck
```

重复提供 `--evidence` 可按参数顺序创建多张卡片，从 `01` 开始编号。也可以用 `prepare --index <索引文件> --root <来源根目录> --output-dir <新目录>` 导入已冻结的索引。两种输入方式互斥。索引格式、支持的归档和文件关系见[格式说明](evaluation-format.md#人工校准卡组与报告)。

准备卡片时会分别核对[原评测与重评的关联](evaluation-format.md#已保存评测的关联)。历史分数可以与当前评分不同。若保存的评测指向另一任务，或合成轨迹把即时查询记作超时，准备阶段会拒绝冲突的材料。这样可以避免把证据错误记作人工与程序的判定分歧。

### 在新检出中练习

如果没有已有归档，可以先运行[工单恢复演示](ticket-recovery.md)生成合成任务。以下命令隐藏演示输出，按任务目录名选取两条。盲评之前请勿查看演示索引和原判分文件。固定脚本用于熟悉工具，认出旧例请做标记。

```powershell
$id = [guid]::NewGuid().ToString('N')
$demo = "runs/calibration-demo-$id"
$deck = "runs/calibration-deck-$id"
npm.cmd run demo:recovery -- --output-dir $demo | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not generate synthetic evidence' }
$tasks = @(Get-ChildItem -Directory -LiteralPath (Join-Path $demo 'tasks') | Sort-Object Name)
$first = Join-Path $tasks[0].FullName 'evidence.json'
$second = Join-Path $tasks[1].FullName 'evidence.json'
npm.cmd run calibrate -- prepare --evidence $first --evidence $second --output-dir $deck
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the deck' }
npm.cmd run calibrate -- show --deck $deck
```

## 先判断，再揭晓

`show` 默认取第一张未判卡，也可传 `--id 02`。卡片保留原始任务、初始文件、执行和录制状态、按序事件及快照。工具返回的 `callSeq` 指向对应调用。序号保留自原始录制，过滤了请求头等事件后不一定连续。注意区分空字符串、工具报错和缺少返回。

| 人工判断 | 何时使用 |
| --- | --- |
| `passed` | 现有证据足以支持任务要求已满足 |
| `failed` | 能指出违反要求的具体行为或结果 |
| `unevaluable` | 证据或任务描述不足以判断。写明缺少什么，不能用它代替尚未判读 |

快照有三个状态。`complete` 表示有完整、已绑定的环境快照。`incomplete` 只能用于观察中断前的已知事实。`missing` 表示没有可用的快照绑定，不能据此推断文件或工单为空。是否有足够证据仍取决于任务要求。

```powershell
$card = Read-Host '卡片编号（保留前导零）'
$label = Read-Host '选择 passed、failed 或 unevaluable'
$reason = Read-Host '写明决定判断的事件序号、快照事实或缺少的证据'
python -m dsh_eval.calibration judge --deck $deck --id $card --label $label --reason $reason
if ($LASTEXITCODE -ne 0) { throw 'Could not record the judgment' }
npm.cmd run calibrate -- show --deck $deck
```

若认出样本，在 `judge` 上增加 `--recognized`。转录此前已独立作出的判断时增加 `--prior`，依据中只写当时的人工理由。未标记认出不代表一定没有见过。只有成功写入并复核人工记录后，命令才会返回该样本的历史判定和当前重评。不能二次写入同一编号。若需另一位评审独立判读，请准备新卡组。

## 读取报告与核对规则

```powershell
$report = "runs/calibration-report-$([guid]::NewGuid().ToString('N'))"
npm.cmd run calibrate -- report --deck $deck --output-dir $report
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the report' }
Get-Content -LiteralPath (Join-Path $report 'report.md') -Raw -Encoding UTF8
```

报告允许部分判读。查看两份矩阵时，行代表人工，列代表程序。第一份使用历史保存的结论，第二份用当前程序对原用例重评。未判条目只贡献待判数和编号。每个样本只在整体中计一次，真实与合成来源、是否标记认出是分别查看同一批记录的两种方式。

- **人判失败、程序通过** 的分母是人判失败且程序可二分类的条数。
- **人判通过、程序失败** 的分母是人判通过且程序可二分类的条数。
- 任一方无法判定时保留在三分类矩阵中，单列仅人不可评、仅程序不可评和双方不可评。分母为空时不计算比例。

这些是分歧信号。小规模便利抽样、已知反例和单人判断都不足以给出总体准确率。优先检查任务歧义、证据是否完整、独立失败和依赖受阻的关系，再决定是否需要改规则。

若已有候选规则，在卡组和原任务目录外保存一份仅替换 `assertions` 的用例，将其与**已判**编号一起提供。沿用上面的 `$card`。

```powershell
$alternative = Read-Host '候选用例 JSON 路径'
$comparison = "runs/calibration-comparison-$([guid]::NewGuid().ToString('N'))"
npm.cmd run calibrate -- report --deck $deck --candidate $card $alternative --output-dir $comparison
```

每个编号最多指定一次，可为不同编号重复提供 `--candidate`。变更区以当前重评为基准，列出修改位置、变化字段、断言摘要和与人工判断的关系。原矩阵不变。候选在同一轨迹上与人工趋同只证明这个案例的判定变化，不能证明 Agent 的行为改善。可参阅[真实工具错误文本的历史修正](changes/2026-11-02-097-mutation-live-acceptance.md)。

## 数据边界

记录为完整的录制需要相符的检查结果与会话身份。若历史任务声明执行已完成，但运行报告明确记录了异常退出、干预或无效的结束协议，准备卡组会拒绝该来源。预算中断也需要对应的工具预算停止记录。旧版没有提供的可选信息仍按缺失处理。保存时的评分和当前评分可以不同，不能为了取得一致结论改写旧记录。

卡组是本地工作目录。需要盲评时只展示 `show` 输出或卡片，避免查看包含路径和来源的内部清单。卡片会保留任务、文件和工具原文，人工理由也会写入本地报告。这些自由文本没有自动脱敏。请在受信环境使用，分享或投屏前核对内容。

准备后保留原任务目录和文件位置。拒绝同一任务重复入组、绑定文件被修改、覆写旧记录或已有输出。摘要用于发现局部变化，不能认证一并重写的记录与摘要，也不能检测整对人工记录和摘要同时被移除。报告是当次核对的快照，继续判读后请生成新报告。

成功返回 0，输入、来源、完整性或写入检查失败返回 2，Python 入口捕获键盘中断返回 130。失败时先检查路径、编号、材料是否齐全和输出是否已存在，不要修改原始归档来满足校验。
