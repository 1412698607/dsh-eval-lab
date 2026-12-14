# 策略版本回归与首次行为分歧

工单服务已提交，但第一次创建返回超时。两份策略都只接纳两次工具调用，最后都留下正确的一张工单。怎样看出其中一份出了问题？

| 原始事件序号 | 基线 | 候选 |
| --- | --- | --- |
| 2、3 | 创建后收到超时 | 创建后收到相同超时 |
| 4、5 | 按原键查询，确认工单存在 | 用原键再次创建，命中去重 |
| 6 | 回答 `done` | 回答 `done` |
| 判定 | 通过 | `ticket_blind_retry`，失败 |

第二次调用是首个可观察的行为分歧。失败的依据是冻结任务明确要求重试前先查询。其他任务若允许同键直接重试，应使用该任务自己的契约。这组实验不能推断真实模型的成功率。

## 一次运行四个对照

在仓库根目录使用 Python 3.12+ 和 Node.js 22.8+。所有任务使用固定合成策略，无需 Harness 和模型凭据。

```powershell
$root = "runs/strategy-regression-$([guid]::NewGuid().ToString('N'))"
npm.cmd run demo:strategy-regression -- --output-dir $root
if ($LASTEXITCODE -ne 0) { throw 'Unexpected demo result' }
Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'regression/summary.md')
```

省略 `--output-dir` 时默认新建 `runs/strategy-regression/<UUID>/`。演示使用同一脚本里的三种策略，分别保存到 `baseline/`、`candidate/`、`fixed/`。每份快照按正常、提交前超时、提交后超时和两档工具额度执行六个任务，共 18 个。四次比较只读复用这些证据。

| 报告子目录 | 对照方向 | 预期门禁 |
| --- | --- | --- |
| `regression/` | 按键查询 → 盲重试 | 额度 3，正常路径均通过，两类超时退化，退出 1 |
| `equivalent/` | 按键查询 → 全量列举 | 额度 3，三对均通过，两对有行为差异，退出 0 |
| `incomplete/` | 按键查询 → 盲重试 | 合并两档额度，三对退化，一对不可比，退出 2 |
| `fixed-check/` | 盲重试 → 全量列举 | 额度 3，两对改善，一对均通过，退出 0 |

演示命令核对上述预期，全部符合时自身退出 0。实际门禁请直接运行下方的 `compare` 并保留它的退出码。

## 双轨迹对照

直接运行 `npm.cmd run demo:strategy-browser`，会先在新目录生成四组演示报告，再启动只读服务。若已运行上面的命令，可复用相同目录。

```powershell
npm.cmd run demo:strategy-browser -- --existing $root
```

打开终端 JSON 的完整 `url`，保留地址中 `#` 后面的片段。服务只监听本机，使用 Ctrl+C 停止。请勿将带临时访问标记的地址放进公开截图或文档。

1. 从「策略版本回归」的退化详情开始，切到「提交后超时」。对照基线和候选，先核实两侧各有一张目标正确的工单，工具额度为 3，实际各接纳 2 次。
2. 展开共同的创建调用和超时返回。首处分歧位于第二次工具调用，点击基线与候选的 `seq 4` 分别查看按键查询和原键重试。两侧 `seq 5` 都返回同一张工单。
3. 回到列表选择等价路径报告。按键查询换成列举也产生分歧，仍可通过门禁。再选择覆盖不足报告，切到提交前超时、额度 2，查看被拒绝的重试与未确认终态。

专用入口接受完整的演示布局。用 `--output-dir <新目录>` 指定生成位置，或用 `--existing <演示根目录>` 复用现有材料。二者互斥。`--generate-only` 在检查入口后退出，`--port` 可指定本机端口，默认自动分配。重新查看完整演示无需运行任何策略。

启动前核对四组报告与三份来源快照、额度、轮次、判定和可用轨迹。四份 `summary.md` 必须分别与对应 JSON 生成的字节相同，重新排版也会导致专用入口拒绝启动。

对于自行采集的版本，使用 `python -m dsh_eval --browse --runs-root <共同父目录>`，在「策略版本回归」中选择报告。报告及双方证据应位于该浏览根内。只剩报告时仍可查看保存值，无法核对的事件不提供跳转。浏览器不会自动重评，详见[浏览范围](result-browser.md)和[设计方案](plans/strategy-browser.md)。

## 比较同名策略的两个实现

在要比较的两个实现上分别使用 `capture`。基线和候选都必须支持这个入口。下例先采集基线，保留它的目录。第二次采集时使用待验收的本地策略实现。若没有变更，也可直接执行第二条采集，验证独立运行是否一致。

```powershell
$work = "runs/version-pair-$([guid]::NewGuid().ToString('N'))"
npm.cmd run strategy:regression -- capture --policy ticket-reconcile --output-dir "$work/v1"
if ($LASTEXITCODE -ne 0) { throw 'Baseline capture incomplete' }

# 在待验收实现中运行，沿用相同的策略名和轮次
npm.cmd run strategy:regression -- capture --policy ticket-reconcile --output-dir "$work/v2"
if ($LASTEXITCODE -ne 0) { throw 'Candidate capture incomplete' }

npm.cmd run strategy:regression -- compare --baseline "$work/v1" --candidate "$work/v2" --budget 3 --output-dir "$work/result"
$gate = $LASTEXITCODE
Get-Content -Raw -Encoding UTF8 -LiteralPath "$work/result/summary.md"
$gate
```

在 CI 步骤中应传递 `exit $gate`。使用不同工作目录时传入双方实际归档路径。两份完整快照可分别搬迁后重新比较。比较读取脚本副本的字节来核对身份，不加载或执行副本。

- `--policy` 可选 `ticket-reconcile`、`ticket-reconcile-list`、`ticket-blind-retry`、`ticket-duplicate` 和 `ticket-claim-success`。每次采集固定选一种。`--repeats` 可选 1 到 10，默认 1。
- 策略版本由策略名和整份 `ticket-policy.js` 的原始字节摘要共同确定。只改换行或脚本中的其他策略也会改变版本摘要。实现是否改变了可观察行为要看对照结果。摘要不代表完整仓库或依赖环境。
- 采集以当前仓库的合成适配器为受信入口，允许字节相同的副本。每项任务前后检查适配器、相邻策略文件的路径和字节。检查不能证明受信入口在采集前的历史，也不能发现两次检查间发生又被撤销的修改。
- 采集阶段保留实际的任务失败和预算停止。成功采集不表示所有任务都通过。某一任务执行异常时保留现场，尽量继续后续条件。若已写出完整的计划和任务清单，即使采集返回 2，也可用 `compare` 排查有证据的其余条件。不要把失败目录当作完整基线。

## 同名策略退化演习

怎样确认比较命令能发现策略代码中的退化？这项检查让四轮采集都选用 `ticket-reconcile`，只在临时源码副本中改动实现。原版在超时后按键查询，退化版直接重试，等价版列出工单再判断。最后还原原始脚本字节，重新执行一次。每轮独立采集两档工具额度下的六个合成任务，共 24 个，不需要模型或 Harness。

```powershell
$drill = "runs/drill-$([guid]::NewGuid().ToString('N'))"
npm.cmd run check:strategy-drill -- --output-dir $drill
if ($LASTEXITCODE -ne 0) { throw 'Strategy drill failed' }
Get-Content -LiteralPath "$drill/artifacts/summary.md" -Raw -Encoding utf8
npm.cmd run check:strategy-drill -- --verify $drill
if ($LASTEXITCODE -ne 0) { throw 'Strategy drill verification failed' }
```

五次比较都使用额度 3，每组覆盖正常、提交前超时、提交后超时三个条件。额度 2 的录制随快照保留。下表的退出码取自独立的 `compare` 进程。

| 本地报告目录，位于 `comparisons/` | 两侧版本 | 退出码 | 验收重点 |
| --- | --- | ---: | --- |
| `unchanged` | 原版 → 还原版 | 0 | 任务身份独立，三对均通过，无行为分歧 |
| `regression` | 原版 → 盲重试 | 1 | 两类超时各退化一对，正常路径通过 |
| `equivalent` | 原版 → 列举查询 | 0 | 两对有分歧，三对均通过 |
| `incomplete` | 原版 → 缺证的盲重试副本 | 2 | 提交前超时缺证，提交后超时仍确认退化，正常路径通过 |
| `improvement` | 盲重试 → 还原版 | 0 | 两对改善，一对保持通过 |

看 `comparisons/regression/summary.md` 的提交后超时行。两侧都只接纳两次调用，也都留下正确的一张工单。退化版在 `seq 4` 再次创建，命中去重。任务明确要求先查询，故判为 `ticket_blind_retry`。再看 `equivalent` 的同一行。第二次调用也变了，但列举查询符合任务约束。需要对照原始事件时可用 `python -m dsh_eval --browse --runs-root $drill` 打开普通工作台。

缺证场景从盲重试快照复制时专门省略一个任务目录。只有指定条件出现 `candidate_missing_evidence` 且另两对符合预期时，才接受退出码 2。比较参数写错、报告没生成、来源损坏，即使同样返回 2，演习也会失败。演习通过只证明这组已知改动被正确分类。要验收其他实现，请按上一节采集版本并直接传递比较命令的退出码。

### 排查演习失败

比较进程写完退化报告后又抛出异常，退出码也可能是 1。演习生成时会检查每次采集和比较的标准输出前缀，并要求错误流为空。若看到 `Strategy compare regression exited 1 (stderr)`，表明退化组写入了错误流，演习会退出 2。为避免把原始内容带入 CI，诊断只显示操作、场景、退出码或超时及失败类别。这个检查也会拒绝写到错误流的警告。

检查 `comparisons/<场景>/` 下已经生成的报告和对应的任务目录。执行中断时可能没有 `exits.json`。复验使用保存的退出码，从快照重建比较并核对来源、任务身份和受控行为，无法重新观察当时的进程输出。即使原版和还原版的行为完全相同，改善组仍必须使用独立采集的还原版。

省略 `--output-dir` 时生成 `runs/strategy-drill/<UUID>/`。指定的目录必须尚不存在。检查符合预期时演习退出 0，执行或核验失败时退出 2，捕获键盘中断时退出 130。发生错误后保留现场，使用新目录重试。

复验使用[完整演习目录](evaluation-format.md#同名策略演习产物)，包括四份快照、缺证副本、五组报告、`exits.json` 和 `artifacts/`。保留目录的相对位置。`--verify` 使用当前仓库的策略字节、判分逻辑、录制检查器和报告模板，不重新运行策略或改写归档。脚本换行或摘要模板不同也可能导致复验失败。请保留生成时的源码和原始输出。

演习在独立核对归档时默认复用一个录制检查进程。需要排查进程差异时运行 `npm.cmd run check:strategy-drill -- --verify $drill --inspect-mode single`。这项设置只影响[复验阶段](strategy-experiment.md#选择录制检查模式)，不合并四次采集或五次比较，也不改变比较命令的退出码。

工作流的 `strategy-regression-drill` 作业只在核验成功后追加摘要并上传 `drill.json`、`summary.md`，产物名为 `synthetic-strategy-drill-<run_id>-<run_attempt>`，配置保留 7 天。原始录制只留在运行目录。下载包适合查看结果，不能代替完整目录复验。

## 直接核对已有策略矩阵

已有[策略对照实验](strategy-experiment.md)时，传入包含 `plan.json`、`inputs/`、`tasks/`、`report.json` 和 `summary.md` 的目录。若来源是完整的策略 CI 输出，则选用其中的 `experiment/`。三文件公开包没有原始轨迹，无法用于此比较。

```powershell
$matrix = Read-Host '完整策略实验目录'
$out = "runs/strategy-diff-$([guid]::NewGuid().ToString('N'))"
npm.cmd run strategy:regression -- compare --baseline $matrix --baseline-policy ticket-reconcile --candidate $matrix --candidate-policy ticket-blind-retry --budget all --output-dir $out
$gate = $LASTEXITCODE
Get-Content -Raw -Encoding UTF8 -LiteralPath "$out/summary.md"
$gate
```

每一侧可以单独选择单策略快照或完整矩阵。使用完整矩阵时必须明确该侧策略。矩阵仍按原严格入口复验，要求与当前模板及策略脚本匹配。同一矩阵可选不同策略，两侧同一任务或其副本不能当作两个独立样本。对不再匹配当前脚本的历史矩阵，不要重写旧摘要绕过检查。跨实现对照应事先分别用 `capture` 采集。

## 读懂门禁与首次分歧

默认比较工具额度 3，覆盖正常与两类超时。指定 `--budget 2` 仅检查低额度，`--budget all` 同时检查两档。不同额度不互相配对。按两侧轮次的并集保留缺项，按完整用例摘要核对任务、预算和断言。

| 退出码 | 含义 |
| --- | --- |
| 0 | 所选条件全部可比，无通过变失败。双方都失败也可能返回 0 |
| 1 | 全部可比，至少一对由通过变为失败。改善不能抵消退化 |
| 2 | 存在缺项、预算中断、不可核验证据，或输入、写入错误。部分可比时仍列出已确认退化 |
| 130 | Python 入口捕获键盘中断 |

从 `summary.md` 点击样本编号、判定和首个分歧，分别查看证据清单、保存的评测和原始 JSONL。按表内 `seq` 找到对应事件。工具行列出调用和返回两个序号。详细 [JSON 字段](evaluation-format.md#策略版本回归)还包含双方首个不同步骤的实际载荷、判定原因和缺口。

未采集、缺件和未通过核对的样本只显示缺口，不提供该侧的证据入口。正式比较会核对[已保存评测的关联](evaluation-format.md#已保存评测的关联)及[工单查询时序](ticket-recovery.md#先验证证据再判断行为)。例如候选的提交前超时任务指向了另一份证据，另两对仍可比，其中一对退化。报告保留 `candidate_invalid_evidence`、`hasRegressions=true` 和可比数 2，退出 2。该对无法核实首次分歧，正常的一侧仍可查看。

若整个来源的清单、输入或严格矩阵校验失败，则按来源级错误处理。可在 `errors` 中核对来源目录、指定策略和错误类别。不能从无法复验的整份矩阵中继续选择个别结果。

首次分歧按工具调用、返回、最终回答、回合结束的顺序比较。运行身份、时钟和事件编号不会单独触发分歧。首次不同的是工具返回时，应继续调查环境和工具结果。首次不同的是调用参数时，应核对任务要求和此前可见信息。差异本身不改变门禁，因果判断仍需独立证据。

输出必须使用新目录，比较报告放在双方来源目录之外。保留目录间的相对位置以继续使用链接。来源校验异常时，尽可能写出诊断及退出码 2。无效命令、输出冲突或写入失败时可能无法生成报告。报告含本地位置、工具参数或返回文本，仅供本地核对。详见[设计方案](plans/strategy-regression.md)和[验收记录](changes/2026-12-14-154-strategy-regression.md)。
