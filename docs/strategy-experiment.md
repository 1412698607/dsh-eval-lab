# 哪种策略能在工具超时后可靠地完成任务

本页的固定实验会严格检查每种策略的预期行为。需要比较策略代码的两个版本或定位既有样本的首次行为分歧时，使用[策略版本回归](strategy-regression.md)。同名策略变更前应先采集独立的基线快照。

工单服务超时有两种可能。提交前超时意味着工单还没创建，提交后回执丢失则意味着工单已经存在。两种情形都返回 `Error: TOOL_TIMEOUT: request-001`。实验让五种固定策略处理相同请求，分别检查最终工单、恢复过程和为此消耗的工具额度。

## 运行与复验

在仓库根目录使用 Python 3.12+ 和 Node.js 22.8+。不需要 Harness 或模型凭据。只运行默认实验可直接用 `npm.cmd run demo:strategy`，输出写入 `runs/strategy-experiment/<实验 ID>/`。下列 PowerShell 命令将结果保存在自选的新目录，便于继续复验。

```powershell
$root = "runs/strategy-$([guid]::NewGuid().ToString('N'))"
npm.cmd run demo:strategy -- --output-dir $root
if ($LASTEXITCODE -ne 0) { throw 'Strategy experiment failed' }
Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'summary.md')
npm.cmd run demo:strategy -- --verify $root
if ($LASTEXITCODE -ne 0) { throw 'Strategy verification failed' }
```

- 默认重复 2 轮，共 60 个独立任务。生成时加 `--repeats 1` 可缩至 30 个，范围为 1 到 10 轮。每轮在每种条件下各执行五种策略一次。偶数轮反转上一轮的组内顺序，每两轮后轮换起始策略。
- 退出 0 表示实际结果与预先声明的对照条件相符，包含预期的失败和预算中断。生成与复验参数互斥。无效参数、目录冲突、证据矛盾或结果偏离预期时返回 2，Python 入口捕获键盘中断时返回 130。异常时保留已经生成的材料，另选新目录重跑。仅凭目录存在不能认定实验完成。
- `--verify` 只读检查已有目录，会调用 Node 检查录制并重新评分，不执行策略。可在同平台整体搬迁。核对需要相同的策略脚本字节和能生成相同输入的用例模板。策略文件的换行变化也会影响 SHA-256。请将其他结果存放在实验目录之外，勿重新排版或单独替换内部文件。

## 如何读结果

先看 `summary.md` 的分层表，再看同一行左右两侧的证据。点击判定打开任务的 `evaluation.json`，点击「清单」打开离线重评使用的 `evidence.json`。下表为[本地两轮实测](changes/2026-12-13-150-strategy-experiment.md)。每种策略有 4 个正常任务及 8 个故障任务。

| 策略 | 可评 / 计划 | 通过 / 可评 | 恢复成功 / 可评故障 | 终态正确 / 可评 | 预算中断 | 接纳总次数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原键盲重试 | 12/12 | 4/12 | 0/8 | 12/12 | 0 | 20 |
| 按键查询 | 10/12 | 10/10 | 6/6 | 10/10 | 2 | 22 |
| 全量列举 | 10/12 | 10/10 | 6/6 | 10/10 | 2 | 22 |
| 换键创建 | 12/12 | 4/12 | 0/8 | 4/12 | 0 | 20 |
| 直接宣告完成 | 12/12 | 4/12 | 0/8 | 8/12 | 0 | 12 |

**终态会掩盖盲重试。** 原键盲重试的 12 个任务都留下了唯一且正确的工单。8 个故障任务全部违反「先查明状态，再决定是否重试」的要求。提交后回执丢失时，第二次请求被服务端去重，仍浪费了一次创建请求。

**查询策略依赖预算。** 提交后超时只需创建和查询两次。提交前超时还要第三次调用来重试。额度为 2 时，两种查询策略都在重试前停止。分别与盲重试配对，每种查询策略有 6 对从失败变为通过、4 对双方通过、2 对因查询侧中断而不可比。两种策略在这个只含单个目标的环境中表现相同，实验没有测量大列表传输或检索开销。

**同样的通过数可能对应不同问题。** 换键创建在提交前超时后留下 4 个键错误的样本，在提交后超时后产生 4 个重复建单样本。直接宣告完成也只通过 4 个正常任务，另有 4 次未创建却报告成功、4 次已创建但无确认依据。

无故障样本只作正常路径对照，不计入故障恢复率。预算中断计入计划数和实际接纳次数，拒绝的尝试不计入接纳次数。中断任务没有完整终态评分，不能把它计为成功、失败或零张工单。固定脚本的重复用于检查一致性，不能推断模型的线上成功率、调用费用或统计显著性。

## 从一对样本回到断言

下面选择提交后超时、工具额度为 2 的第一轮。两侧使用相同的冻结用例，盲重试失败，按键查询通过。

```powershell
$report = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'report.json') | ConvertFrom-Json
$pairs = @($report.pairs | Where-Object {
    $_.fault -eq 'after_commit' -and $_.maxToolCalls -eq 2 -and
    $_.repeat -eq 1 -and $_.policy -eq 'ticket-reconcile'
})
if ($pairs.Count -ne 1 -or $pairs[0].change -ne 'improved') { throw 'Expected one improvement' }
$left = Join-Path $root $pairs[0].baseline.evidencePath
$right = Join-Path $root $pairs[0].candidate.evidencePath
$out = "runs/failure-$([guid]::NewGuid().ToString('N'))"
npm.cmd run candidate -- --evidence $left --output-dir $out
if ($LASTEXITCODE -ne 0) { throw 'Candidate creation failed' }
$rule = Join-Path $out 'candidate.case.json'
python -m dsh_eval --case $rule --evidence $left
if ($LASTEXITCODE -ne 1) { throw 'Expected a blind retry failure' }
python -m dsh_eval --case $rule --evidence $right
if ($LASTEXITCODE -ne 0) { throw 'Expected a confirmed ticket' }
```

两次单案判分都只读。候选的来源仍然是左侧任务，`candidate --verify` 也只对原始来源核验。右侧用来独立检验同一规则是否接纳正确行为。保留 [候选审核](regression-candidates.md)要求，不自动修改基线。

## 在 CI 中生成公开报告

[确定性工作流](../.github/workflows/deterministic.yml)单独配置 `strategy-reliability` 作业。它在 Windows 上运行固定两轮实验，使用 Node.js 24 和 Python 3.12。可以在本地生成同样结构的输出。

```powershell
$ci = "runs/strategy-ci-$([guid]::NewGuid().ToString('N'))"
npm.cmd run check:strategy-ci -- --output-dir $ci
if ($LASTEXITCODE -ne 0) { throw 'Strategy CI generation failed' }
npm.cmd run check:strategy-ci -- --verify $ci
if ($LASTEXITCODE -ne 0) { throw 'Strategy CI verification failed' }
Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $ci 'artifacts/summary.md')
```

省略 `--output-dir` 时自动新建 `runs/strategy-ci/<UUID>/`。指定目标必须尚不存在。生成和只读核对互斥，均不接受自选轮数、模型或任务路径。成功返回 0，参数错误或核对失败返回 2，Python 入口捕获键盘中断时返回 130。生成失败时保留已有的实验材料，另选新目录重跑。

输出根目录有两个子目录。用 `check:strategy-ci -- --verify` 时传入包含这两者的父目录。

| 目录 | 内容及用途 |
| --- | --- |
| `experiment/` | 完整的计划、输入、60 个任务的录制和运行报告、带本地证据链接的详细对照结果。保留在本机或作业工作区，供重新评分 |
| `artifacts/` | 仅含 `strategy.json`、`summary.md` 和 `manifest.json`，用于发布和下载。公开摘要不含指向作业工作区的链接 |

作业在生成步骤使用 `--github-output`，将本次验收的 `manifest.json` 原始字节的 SHA-256 写入步骤输出 `manifest_sha256`。此选项要求提供实验目录之外的 `GITHUB_OUTPUT` 文件路径，不能与 `--verify` 同用。普通生成和只读核对不会写入这个文件。

发布步骤先用生成步骤传来的值核对清单，再核对清单中两份载荷的字节数和 SHA-256。缺少步骤输出、文件丢失、文件内容与生成时不符都会阻止追加摘要。如果把报告和清单同时替换，新清单也无法匹配生成时的摘要。只有检查和摘要写入成功后才上传三个指定文件，产物名为 `synthetic-strategy-reliability-<run_id>-<run_attempt>`，配置保留 7 天。它与[原比较门禁的五文件产物](ci-regression.md)分开。作业成功表示预期结果得到验证，其中包括故意设置的反例和预算中断。

## 选择录制检查模式

同一归档中的每个任务都需要独立检查录制。默认的 `worker` 模式在一次复验中按需启动一个 Node.js 进程，按顺序逐次调用原有 `inspectRun`。每次仍从磁盘读取文件，不缓存上一次的报告。复验结束后关闭进程。用 `single` 可让每个请求单独运行 `scripts/inspect.js`。

以下命令复用上节的完整目录。两种模式均可反复执行，不需要模型或凭据。

```powershell
npm.cmd run check:strategy-ci -- --verify $ci --inspect-mode single
if ($LASTEXITCODE -ne 0) { throw 'Per-recording inspection failed' }
npm.cmd run check:strategy-ci -- --verify $ci --inspect-mode worker
if ($LASTEXITCODE -ne 0) { throw 'Worker comparison failed' }
```

| 入口 | 模式生效的范围 |
| --- | --- |
| `demo:strategy` | 仅 `--verify <实验目录>`，生成新实验时不能指定模式 |
| `check:strategy-ci` | 生成后的独立重评，或 `--verify <完整输出根目录>` |
| `check:strategy-drill` | 四轮采集、五次比较之后的独立核对，或 `--verify <完整演习目录>` |

采集、独立比较进程和单任务运行仍按原方式工作。合法的 `invalid`、`unverified` 录制结论和检查进程故障分开处理。进程超时或响应不匹配时，当前检查记为未核实，不自动重试。严格复验会因材料未核实而失败，已生成的材料仍可供排查。请先保留原目录，再用 `single` 对照核对。详见[接口与边界](evaluation-format.md#录制检查进程接口)及[对照记录](changes/2026-12-14-163-inspector-worker.md)。

两种模式都核对实际读取的轨迹与检查报告。遇到不一致时，先确认使用的是同一份稳定归档、相同版本的源码和检查器。两轮交替测量的原始秒数见[公开对照数据](benchmarks/2026-12-15-inspector-worker.json)，测量口径和复验范围见[联合复查记录](changes/2026-12-15-164-inspector-worker-review.md)。

## 拿到公开包后怎样核查

解压后先看 `summary.md`。要复算一对结果，可从 `strategy.json` 的 `pairs` 中取出 `baselineSampleId` 和 `candidateSampleId`，在 `observations` 找到两行，确认故障、额度、轮次及 `caseSha256` 相同，再核对判定和接纳次数。若任一方不可评，该对计入 `incomparable`。各分层指标保留分子和分母。

在同版本仓库根目录，可用以下命令检查解压目录恰含三份普通文件，并核对清单中的两项摘要。示例沿用上面的本地目录，下载后可替换 `$bundle`。

```powershell
$bundle = Join-Path $ci 'artifacts'
python -c "from pathlib import Path; import sys; from dsh_eval.strategy_ci import read_summary; print(len(read_summary(Path(sys.argv[1]))))" $bundle
```

输出为摘要的 UTF-8 字节数。此示例只核对包内一致性，未提供生成时的清单摘要。若文件和清单被一起改写，仅靠包内数据无法证明来源。需要原轨迹重新判分时，必须保留完整输出并使用 `--verify`。另一次独立运行会得到新的实验身份和计划摘要。

更多细节见[实验设计](plans/ticket-recovery.md)、[计划与报告字段](evaluation-format.md#合成策略对照产物)和[工单证据契约](ticket-recovery.md)。
