# 用例、证据与评测结果格式

更新于 2026 年 12 月 14 日，Asia/Shanghai。M3.1 已实现 Python 标准库离线评测。M3.2 新增真实单用例运行及版本 2 证据 / 结果，M3.3 增加兼容版本 1 的版本 2 状态化用例。M6.2 修复增加可选 recorder 配置，M6.3 审查修复增加工具结果的可选 after / textEquals 约束。082 新增 tool_forbidden / tool_call_count，两个用例版本均可使用。147 新增版本 2 工单恢复断言。插件仍为 `0.1.2`，格式编号及既有录制格式不变。在仓库根目录运行，实测 Python 3.12.0 / Node.js v24.14.0。

## 运行入口

```powershell
npm.cmd run test:python
npm.cmd run demo:eval
python -m dsh_eval --case 'fixtures/evaluation/read-project.case.json' --evidence 'runs/eval-demo/<demo-id>/<runId>/evidence.json' --output 'runs/eval-demo/<demo-id>/<runId>/evaluation.json'
```

demo 输出两组明确的 casePath / evidencePath，第二组为 missing-file；分别评测。`--output` 可省略，JSON 始终写到 stdout。指定输出时父目录必须存在，且目标文件必须不存在，避免复验覆盖历史结果。命令不选择“最新运行”，不调用模型、不启动 Harness，也不执行用例环境或预算。

退出码：`0` 为任务 passed，`1` 为普通断言 failed，`2` 为 unevaluable、输入格式错误或结果文件写入错误。参数用法错误也返回 `2`。格式无效时输出带 error 的简短 JSON，不能据此建立可信的用例关联。

## 评分器变异测试

[变异测试](grader-mutations.md)使用单独输出目录。生成的材料在 `cases/` 下，保留五个独立合成归档、派生断言用例以及故意构造的预算证据副本。只读核对时请按计划指定的 `casePath` 和 `evidencePath` 成对使用，不要将同一录制派生的样本当作多次独立任务。

| 文件 | 约定 |
| --- | --- |
| `plan.json` | `graderMutationPlanFormatVersion=1`，含 `source=synthetic`、`modelCalled=false`、所选集合、样本及静态预期、变异清单、`sourcesSha256` 和 `inputsSha256`。路径相对于源码根或本次输出根，摘要按文件字节计算 |
| `report.json` | `graderMutationReportFormatVersion=1`，`planSha256` 绑定计划原始字节。`baseline` 记录未变异副本的结果。`mutants` 按编号列出状态、原始与替换后源码摘要、所选观察值以及差异明细。`suites` 按集合统计分母、分数、存活编号及退出码 |
| `summary.md` | 本轮汇总、触发变异的样本及最高差异层级、预期与实际字段，并提供用例和证据相对链接 |

`killedBy` 记录命中样本，`level` 按任务判定、断言结论、原因码的顺序取该样本的最高差异层级。`differences` 保留对应字段及预期与实际值。多个命中不重复增加检出数。只有 `killed` 和 `survived` 进入分母。`invalid`、`timeout`、`error`、`not_run` 和 `unverified` 分别表示无效变异、超时、执行异常、未执行和完整性未确认。分母为零时 `score=null`。

状态 `complete` 表示所选集合可完整计分，是否过门禁由存活项决定。`incomplete` 下的分数只描述有效变异，进程仍返回 2。`baseline_failed` 时不继续变异。`integrity_error` 撤销此前有效项的计分。提前中断或生成阶段出错可能没有报告。

变异条目的 `not_run` 表示未执行该变异。若已启动的工作进程返回断言 `not_run`、录制或执行门禁、非法状态与原因组合，此观测归入 `error`，不能产生检出。按预期出现的预算证据矛盾与缺少特定工具调用的样本仍允许核对。

## 已保存评测的关联

只有消费已保存评测的入口需要核对旧关联。单任务评测和普通实验报告从当前指定的用例与证据重评，不要求另有一份历史 `evaluation.json`。下列检查沿用现有格式。

| 入口 | 如何处理已有材料 |
| --- | --- |
| 回归候选 | 有已保存评测时核对其关联和判分。缺少这份可选文件时仍可依据完整证据重评 |
| 人工校准 | 核对已保存评测和重评各自的身份与关联。保留历史判定及其与当前结论的差异 |
| 策略比较、固定矩阵和同名策略演习 | 使用相同的策略任务核对。原评测必须属于该快照的 `tasks/<caseRunId>`，使用该目录中的 `case.json`，并与当前重评的判分字段和指标相符 |
| 双轨迹浏览 | 检查已保存评测与归档身份、录制和工单记录是否一致。仅提供核实过的证据入口，不重新执行评分器 |

核对 `association` 的会话、运行身份和路径文本。录制目录与可选运行报告按 `evidence.json` 的相对布局核对，已有 inspect 报告的运行目录须一致。识别出策略任务或批次任务目录时，目录中的任务身份也应匹配。通用入口允许使用另行冻结的用例。

搬迁后原始绝对路径可以失效。检查不会按旧路径打开文件，实际读取范围由本次选择的归档决定。路径一致性与文件摘要都不能认证原始出处。

## 人工校准卡组与报告

保存评测声明录制为 `complete` 时须有成功的录制检查，会话状态和已有的运行清单状态也要一致。保存的退出码、信号与执行证据相符。已声明的运行报告若与完成事实或预算中断原因冲突，拒绝入组。历史字段缺失与字段矛盾分别处理。

[人工校准](grader-calibration.md)读取同目录 `case.json`、`evidence.json`、`evaluation.json`、证据声明的运行报告和独立录制子目录。录制须通过当前完整性检查，有一个可关联的会话，包含匹配的任务与回合结束。工具参数支持当前文件、工单样本使用的字符串字段，工具返回须能按调用 ID 关联且为文本。只有平铺录制或没有保存评测的归档不适用。

使用 `--index` 时，输入为非空 JSON 数组。每项有 `id`、`caseRunId`、`source` 和 `sourceFiles`。编号为至少两位的 ASCII 数字字符串，保留前导零。来源为 `live` 或 `synthetic`，描述被评任务的历史来源。文件映射用相对 `--root` 的正斜线路径作键，原始文件字节的小写 SHA-256 作值。六文件旧索引须覆盖用例、证据、原评测、运行报告、轨迹和会话状态。七文件索引另含 `run.json`。若旧索引未含运行清单，只从此次准备起绑定其字节。

| 产物 | 内容与范围 |
| --- | --- |
| `manifest.json`、`manifest.sha256` | `calibrationDeckFormatVersion=1`。逐项记录编号、卡片摘要、来源身份、原始证据绝对路径及任务内文件摘要。准备完成后不再依赖外部索引，原任务须保留在原位置。清单不用于盲评展示 |
| `cards/<编号>.json` | 冻结输入和初始文件、执行与录制状态、按序事件、快照。返回用 `callSeq` 指向调用。快照状态为 `missing`、`incomplete` 或 `complete`，按可用性展示文件、工单和接纳次数等事实，隐藏程序判定及断言 |
| `judgments/<编号>.json` 和同名 `.sha256` | `calibrationJudgmentFormatVersion=1`。通过 `cardSha256` 与 `bindingSha256` 关联卡片和来源。`judgment` 含 `label`、非空 `reason`、是否标记认出 `recognized` 和是否转录旧判断 `prior`。未判样本没有记录 |
| 独立目录中的 `report.json`、`report.md` | `calibrationReportFormatVersion=1`，`modelCalled=false` 仅指本次校准。包含总数、已判、待判和待判编号。只对已判条目输出对照、当前原因与可用的事件位置。历史诊断不可用时显式标记 |

`saved` 和 `fresh` 分别按整体、来源及是否标记认出统计。矩阵的行与列均使用 `passed`、`failed`、`unevaluable`，行是人工判断，列是程序判断。`comparable` 只计双方均可二分类的样本。两个分歧方向各自以对应人工标签下的可比数为分母，分母为零时 `value=null`。不可评与未判分开。

`ruleChanges` 记录候选与当前重评的差异，包括变更位置、字段名和两份断言数组的 `snapshot_digest`。可比时标记为 `toward`、`away`、`stillAgree` 或 `stillDisagree`，分别表示转为一致、转为分歧、保持一致、仍有分歧。人工、当前或候选任一方不可评时为 `incomparable`。每份报告保留生成时的判读进度。

## 合成策略对照产物

[策略对照实验](strategy-experiment.md)沿用版本 2 的单任务用例和证据。在任务目录外增加独立的计划、报告与 Markdown 摘要。现有实验清单和回归门禁格式保持不变。

该固定合成实验会在 Node 录制检查之外，再严格读取运行清单、状态和每个 JSONL 包装。版本必须是整数，重复字段会被拒绝。合成消息须使用单个文本块，最终回答不应带有模型用量。运行时须确认未启动预备进程，且已记录非负有限耗时。汇总前须提供有效策略摘要和六个互不重复的输入条件，额度为整数，输入摘要与该组样本一致。

- `plan.json` 的 `strategyPlanFormatVersion` 为整数 1。`inputs` 按故障条件和调用上限列出六份冻结用例及各策略预期。`policySha256` 绑定策略脚本的原始字节。`samples` 按实际执行顺序预分配 `sampleId`、`caseRunId`，并记录 `policy`、`fault`、`maxToolCalls`、`repeat` 及 `caseSha256`。任务证据中的 `batchId` 使用本次 `experimentId`。
- `report.json` 的 `strategyReportFormatVersion` 为整数 1。`planSha256` 和 `caseSha256` 使用项目的 `snapshot_digest` 计算。每条 `observations` 记录单次重评、接纳次数、事件位置、相对证据入口和任务内各输入文件的字节摘要。预算停止保留 `outcome=unevaluable`、`executionStatus=budget_exceeded`，`path`、`ticketCount` 和 `targetCorrect` 置为 null。
- `byPolicy` 按策略汇总，`strata` 按故障与预算分别汇总。`comparisons` 按相对基线的变化分类，`pairs` 给出每对的 `baseline`、`candidate`、`change` 和 `admittedDelta`。后者为候选接纳数减去基线接纳数，即使评分不可比也保留已知的次数差。
- 比率保留 `numerator`、`denominator` 和 `value`，分母为 0 时 `value=null`。`summary.md` 用「—」标明无分母。完整核对要求计划、输入、重建报告和摘要一致，禁止把缺少任务的实验当成缩小分母后的有效实验。

## 策略版本回归

本地工作台将这一格式识别为 `strategy_regression`。浏览响应保留原报告 `data`，另按 `data.pairs` 的索引提供 `strategyEvidence`。每项的 `baseline`、`candidate` 为可用侧的文件标识、轨迹定位信息、按序 `steps` 和终态 `tickets`，无法关联的一侧为 null。预算中断时 `tickets` 为 null。两侧展示事件与保存的首处分歧能够相互印证时才允许高亮。浏览字段不写回原始归档。

顶层布尔值 `strategyReportConsistent` 检查保存的条件、分类、汇总和门禁是否相符。单对的 `consistent` 还要求两份原始证据可关联且首次差异相符。报告内部一致不保证所有证据仍存在。浏览核对不替代从归档重新评分。

只有已核对的样本才包含 `evidencePath`、`evaluationPath` 和 `tracePath`。来源级错误在 `errors` 中保留 `side`、`code`、`directory`、`policy` 和表示异常类型的 `detail`。未显式选择策略时，错误记录中的 `policy` 可以为 null。不要把缺少链接解释为没有行为分歧。

[版本采集与比较](strategy-regression.md)沿用合成工单任务的用例、录制及判分格式，新增两种归档层文件和一份版本化比较报告。

| 产物 | 核对方式 |
| --- | --- |
| `plan.json` | `strategyVersionPlanFormatVersion=1`。包含 `experimentId`、策略名、轮次、六组输入和预分配样本。没有固定行为预期表。`policySha256` 为 `policy.js.txt` 的原始字节摘要，`versionSha256` 为 `snapshot_digest({"policy": 策略名, "policySha256": 脚本摘要})` |
| `manifest.json` | `strategyVersionManifestFormatVersion=1`。这里的 `planSha256` 按 `plan.json` 实际文件字节计算。`tasks` 按计划顺序记录 `caseRunId`、状态、目录清单和文件 SHA-256。未产生任务目录时 `directories` 为 null |
| `report.json` | `strategyRegressionFormatVersion=1`。含 `source=synthetic`、`modelCalled=false`、字符串形式的额度选择、双方版本信息、`counts`、`pairs`、`errors`、`outcome`、`hasRegressions` 和 `exitCode`。同目录 `summary.md` 提供表格和双方证据链接 |

采集状态分为 `captured`、`error`、`interrupted` 和 `not_started`。任务正常结束但行为断言失败仍可被采集。额度耗尽也能留下已核实的中断前缀，工单数和目标正确性在比较中保留为 null。已采集任务缺少清单内文件时以 `missing` 标明，不能与执行错误混淆。异常或中断任务的已知状态暂存文件只作为残留材料登记，不能作为完整录制使用。

双方元数据中的 `archiveKind` 为 `version`（单策略快照）或 `experiment`（严格复验的完整策略矩阵）。`archiveSha256` 对实际材料清单取规范摘要，不含归档根的绝对位置。相同版本可有不同独立运行，不能用相同任务身份配对自身。无法确认整个来源时，状态为 `invalid_source`，不使用该侧的判定。

每个 `pairs` 条目含 `fault`、`maxToolCalls`、`repeat`、`caseSha256`、两侧样本、`change`、`gaps` 和 `firstDivergence`。在有效配对中，`regressed`、`improved`、`bothPassed`、`bothFailed` 只依赖任务总判定。有缺口时为 `incomparable`。有证据的行为差异另计入 `counts.diverged`。不可比与已确认退化可以同时存在，退出 2 时仍应检查 `hasRegressions`。

首次差异用 `step` 和 `toolIndex` 分别表示从 1 开始的行为事件位置及工具调用次序，工具调用和返回分别占一步。两侧的 `seq` 保留原录制序号，工具事件还包含 `callSeq`、`resultSeq`。类别有 `tool_name`、`tool_arguments`、`tool_result`、`answer`、`termination`、`event_type`、`length`。JSON 参数和可解析为 JSON 的成功载荷按结构及类型比较，错误和回答按原文比较。首次差异为 null 时，须结合 `gaps` 区分无差异和缺少可核实的对照。

## 同名策略演习产物

[退化演习](strategy-regression.md#同名策略退化演习)沿用单策略快照和版本回归报告。成功生成的本地目录有以下内容。

| 位置 | 核对范围 |
| --- | --- |
| `baseline/`、`broken/`、`equivalent/`、`restored/` | 每份快照六个任务，策略名相同。四个实验和 24 个任务的执行身份分别独立。原版与还原版的脚本逐字节相同 |
| `incomplete/` | 复制 `broken/` 时只省略 `before_commit`、额度 3 的任务目录。计划和清单保留该任务，复验也核对其余材料 |
| `comparisons/<场景>/`、`exits.json` | 每组保存 `report.json` 和 `summary.md`。根目录的 `exits.json` 以场景名为键，值为实际比较进程的整数退出码。执行器中途失败时可能没有该文件 |
| `artifacts/drill.json` | `strategyDrillFormatVersion=1`，`source=synthetic`，`modelCalled=false`。含策略名、数字额度 3、三种脚本的 `scriptSha256` 和 `scenarios`。每组含预期与实际退出码、判定、`hasRegressions` 和计数。退化组另含 `afterCommit` 两侧调用位置与终态，缺证组另含 `gap` |
| `artifacts/summary.md` | 五组比较、提交后超时的分歧和缺证说明。没有原始工具载荷或本地入口 |

只有 `artifacts/` 内两个文件用于发布。生成步骤把文件名映射到各自原始字节的 SHA-256 小写十六进制值，再对该映射计算 `snapshot_digest`，输出为 `bundle_sha256`。复算时使用 Python 的 `json.dumps(mapping, sort_keys=True, ensure_ascii=False, allow_nan=False)` 默认分隔符，保留逗号和冒号后的空格。对 UTF-8 编码的结果计算 SHA-256，不追加换行。

摘要步骤按相同方法重新计算，核对目录成员及本次生成值后才追加已读的 Markdown 字节。步骤输出和步骤摘要文件必须位于演习目录外，不能用链接指向其他文件。追加前会补齐上条记录缺失的换行。写入步骤输出失败可能留下完整的本地产物，但不会进入后续上传。步骤间的 `bundle_sha256` 与 GitHub 记录的整个 ZIP 的 SHA-256 分别校验。完整证据复验仍需保留演习目录。

## 策略 CI 公开产物

[策略 CI 作业](strategy-experiment.md#在-ci-中生成公开报告)将完整实验保存在 `experiment/`，公开材料固定在同级 `artifacts/`。

| 文件 | 格式和用途 |
| --- | --- |
| `strategy.json` | `strategyPublicFormatVersion=1`。含合成来源、计划与策略摘要、`totals`、`overall`、`byPolicy`、`strata`、`comparisons`、`observations` 和 `pairs`。后两者可复算分层指标和配对变化 |
| `summary.md` | UTF-8 文本，包含五种策略的结果、六组条件和相对盲重试的配对统计，不引用本地证据路径 |
| `manifest.json` | `strategyManifestFormatVersion=1`，`includesRawEvidence=false`。记录合成来源、计划与策略摘要、使用限制及两份载荷各自的 `bytes` 和 `sha256`，均按实际存储的字节计算 |

公开观察行保留样本编号、策略、故障、调用上限、轮次、用例摘要、总判定、执行状态、原因码、工单数、目标是否正确和接纳次数。配对行以 `baselineSampleId` 与 `candidateSampleId` 关联双方，保留 `change` 和 `admittedDelta`。在不同实验间，样本编号不能单独用于确认身份。原始任务、运行、会话标识符及文件位置不进入公开包。计划摘要可与完整实验对应，不能从公开投影还原原始计划。

工作流通过步骤输出 `manifest_sha256` 传递验收时清单文件的 SHA-256，发布摘要前从 `STRATEGY_MANIFEST_SHA256` 读取并核对。这个值覆盖清单的全部字节，独立于清单中两份载荷的摘要，也不同于 GitHub 对上传 ZIP 的摘要。

## 回归候选与复核清单

从一个任务的 `evidence.json` 执行[候选提取](regression-candidates.md)。输入须有同目录 `case.json`，录制和运行报告引用须为任务内的相对路径。支持版本 1 的平铺录制和版本 2 的状态化任务。缺少 `evaluation.json` 时直接重评并记录其缺失，原目录不回填。若该文件存在，则核对身份、用例、执行、录制检查、断言、诊断和判定。历史绝对路径、评测时间和指标不参与这项判分对照。缺少可核对诊断的旧评测会被拒绝。

状态化任务必须通过 `environmentSnapshotSha256` 绑定环境快照。即使只提取文本断言且未配置 `maxToolCalls`，候选导出仍检查运行报告、监督器、宿主和结束协议能否共同确认任务正常完成，要求实际请求记录非空，逐条核对会话、提供方和模型。非状态化任务仍可使用未声明运行报告的旧格式。

输出的 `candidate.case.json` 沿用源用例版本，保留所有非断言字段。仅筛选 `assertions`，保留失败的必需根因和所需的前置规则。另一个文件 `review.json` 独立版本化。

| 字段 | 约定 |
| --- | --- |
| `candidateFormatVersion`、`status`、`modelCalled` | 固定为整数 1、`pending_review`、布尔值 false。后者描述本次导出或核对，原任务来源另见 `source.source` |
| `source` | 保留 `caseId`、`caseRunId`、`runId`、`sessionId`、`source`、可选 `batchId`。`savedEvaluation` 表示是否有已保存评测。`files` 将任务内相对路径映射到源文件原始字节的 SHA-256，分隔符为 `/` |
| `focus.roots` | 原顺序的根因列表，每项含 `id`、`type`、`reasonCode` 和 `locations`。位置仅取评分证据的事件序号，如 `callSeq`、`resultSeq`、`afterResultSeq`、`answerSeq` 或 `endSeq`。无事件定位时为空数组 |
| `focus.prerequisiteIds`、`focus.omittedAssertionIds`、`focus.blockedAssertionIds` | 保留的前置断言、全部省略断言、其中因依赖未满足而受阻的必需断言。诊断项不会成为必需根因 |
| `focus.caseSha256`、`candidateFileSha256` | 前者采用项目 `snapshot_digest` 对完整候选对象排序序列化后计算，后者直接计算候选文件字节摘要。相同候选内容可能来自不同失败，核对具体样本时须同时查看来源和原因 |

候选与复核清单按键排序，以 UTF-8、两空格缩进和 LF 结尾写入。核对要求目录中恰有这两个文件，均与原证据重新生成的字节一致。即使只改变 JSON 排版也需另存为独立用例。

## 同轨迹断言对照

```powershell
python -m dsh_eval --compare-assertions '<任务目录>/evidence.json' --candidate '<候选用例>.json' --output '<归档外的新文件>.json'
```

命令从证据旁的 `case.json` 读取原规则。候选是完整用例，只允许 `assertions` 有变化；输入提示、初始文件、模型配置、预算、caseId 和格式版本都参与核对。两边分别重新 inspect 和 evaluate 同一份录制。没有相邻冻结用例的旧归档不能使用此入口。新生成的 `npm.cmd run demo:eval` 合成示例会一并保存录制时的用例。

报告版本为 `assertionComparisonFormatVersion: 1`。`baseline` 和 `candidate` 各自保存任务结论、执行与录制状态、断言汇总及用例与规则的对象 SHA-256。`summary.taskOutcomeChanged` 表示任务结论是否变化，`summary.changedAssertionIds` 列出定义、位置或结果明细发生变化的断言。按 ID 查看 `assertions` 中的两侧定义、从 1 开始的位置与保存的结果，可区分规则改动、单项结论变化、证据变化和顺序变化。新增或删除的 ID 在缺失侧为 null。规则顺序会影响 `after`，因此纳入对照。

两侧均可评时状态为 `compared`，退出 0，即使新旧判定都是 failed。某一侧无法评测时返回 `inconclusive`，退出 2；输入无效、源文件发生可检测变化或输出冲突也退出 2。省略 `--output` 时只打印 JSON，指定文件须为源任务目录外的新文件。该命令无模型调用。请使用停止写入的归档；关键文件摘要的前后比对无法提供文件系统级原子快照。

## 整份实验的规则影响预览

```powershell
python -m dsh_eval --compare-experiment-assertions '<实验目录>/experiment-result.json' --candidate 'runs/exact-rename-rules.json' --output 'runs/rule-impact.json'
```

输入为一份已完成、计划指纹可核验的普通实验，以及版本 1 的规则映射。映射中的 `cases` 以 **caseEntryId** 为键，每个值是该用例的完整候选断言数组。须覆盖冻结清单中所有入口，同一入口的所有配置与重复轮次使用同一套候选规则。任务、初始环境、配置和预算都取自样本原输入。

例如，要用 117 的归档检查“如果必须精确回复 done，有几个任务会失败”，可以在仓库根目录运行以下 Python 代码来生成规则文件：

```python
import json
from pathlib import Path

archive = Path("runs/n4/<实验 ID>")
def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

saved = read(archive / "experiment-result.json")
manifest = read(archive / saved["manifestPath"])
rules = {"assertionRuleMapFormatVersion": 1, "cases": {}}
for entry in manifest["cases"]:
    assertions = read(archive / entry["casePath"])["assertions"]
    answer = next(row for row in assertions if row["id"] == "answer")
    assert answer.pop("match") == "confirmation_token"
    rules["cases"][entry["entryId"]] = assertions
with Path("runs/exact-rename-rules.json").open("x", encoding="utf-8") as output:
    json.dump(rules, output, ensure_ascii=False, indent=2)
```

每个计划样本都有一行，带用例入口、配置、轮次、运行身份和原规则 / 候选规则的结论。可评样本计入通过变失败、失败变通过、仍通过或仍失败。缺少可信证据的样本单列，保留原因。两套规则即使有翻转，成功完成对照仍退出 0；有不可评项或输入不合法退出 2。默认输出到 stdout，`--output` 仅可创建源实验目录外的新文件。本入口不续跑任务，证据中的 live/synthetic 表示原轨迹来源，`modelCalled` 为 false。

## 用例：caseFormatVersion 1

参考 [读取用例](../fixtures/evaluation/read-project.case.json) 与 [缺失文件用例](../fixtures/evaluation/missing-file.case.json)。下表中 modelProviders / recorder 可选，其余字段必需；未知字段、未知版本 / 断言、重复断言 ID、重复 JSON 键和非有限数字会被拒绝。

| 字段 | 约定 |
| --- | --- |
| caseFormatVersion / caseId | 整数 1 / 非空用例标识；标识不是文件路径 |
| input | 非空任务文本，与 user/message 的文本块拼接结果精确相等 |
| environment.files | 相对 POSIX 文件路径到文本内容的映射，允许空对象。拒绝绝对路径、冒号、反斜杠、NUL、整体为空白的文件名、空 / 点 / 上级分量，以及文件与父目录冲突。stateful 用例在内存中按大小写区分文件。需要写入独立 workspace 的用例另查 Windows 名称与大小写冲突 |
| configRef | provider / model / profile / pluginVersion 四个非空字符串；不得内嵌凭据 |
| modelProviders | 可选外部模型路由字典；端点、模型容量和凭据名称随用例冻结，密钥值不得内嵌，见下节 |
| recorder | 可选对象，仅允许 maxEventBytes / maxPendingBytes 两个独立正安全整数，范围 1～9007199254740991；不属于模型路由配置，详见下节 |
| budget.timeoutSeconds | 正整数，声明预算；离线评测不会实施它，不支持 token / 步骤上限 |
| budget.toolTimeoutMs / toolTimeoutsMs | 版本 2 stateful 可选：默认工具期限及按启用工具覆盖，单位毫秒；1～3600000 整数，默认 5000；由 runner 实施 |
| budget.maxToolCalls | 版本 2 stateful 可选：0～9007199254740991的非负整数；Python接纳的合法新桥接请求共用上限，重送不重复扣减，第N+1次拒绝并停止，详见[任务内工具预算](tool-call-budget.md) |
| assertions | 非空数组，每条有唯一 id 和已支持的 type。版本 1 全部为必需项，版本 2 允许显式诊断项 |

支持七种断言。其中 `environment_files` 和 `ticket_recovery` 仅适用于版本 2 的状态化用例。

| type | 必需参数与行为 |
| --- | --- |
| final_text | 最后一个非空 assistant/message 的文本块拼接后 strip，默认与 equals 精确比较。版本 2 可在单词确认语上启用下述确认词匹配 |
| tool_result | tool、arguments、result；工具名精确匹配，arguments 为非空对象，按顶层键比较所声明参数（允许额外实际参数）；嵌套值完整比较且区分布尔和数字。result.isError 必须是布尔值，可择一添加非空 textContains 或字符串 textEquals；可选 after 引用前面的工具结果断言 |
| turn_end | reason 对象，含非空 kind；与实际结束原因完整比较 |
| tool_forbidden | tool；可选 arguments 参数筛选，匹配调用必须为零 |
| tool_call_count | tool，以及至少一个 min / max；可选 arguments 参数筛选，匹配调用次数须处于含端点的范围 |
| environment_files | equals 为完整最终虚拟文件映射；仅版本 2 stateful，必须有与执行关联且完整的状态快照 |
| ticket_recovery | key、title 指定目标工单。要求启用 ticketService，创建结果恰好一张目标工单，超时后先查明状态再决定是否重试 |

tool_result 表达“至少存在一组匹配证据”：同一任务内的调用按 callId 与 toolCallId 关联，调用先于结果，结果先于最终答案，答案先于结束。工具名称、参数键和值由用例声明，不硬编码 read_file，也不做路径 basename 或斜杠归一化。多个匹配调用中有一个结果满足即可；声明 after 时还必须满足下节的先后关系。它本身不限制额外调用；需要禁止或限制次数时显式添加下述行为断言。

匹配调用及实际结果存在但值不符为 failed；无匹配参数、缺结果、结果晚于答案等不能证明所需事实时为 insufficient_evidence。最终文本不符为 failed。任一必需断言证据不足时总体无法评测，即使另一条已经失败，也保留各条结果。

## 用例扩展：caseFormatVersion 2

### 工单恢复

```json
{"id":"recovery","type":"ticket_recovery","key":"request-001","title":"Replace keyboard"}
```

`environment.stateful.ticketService.firstCreateFault` 可取 `before_commit`、`after_commit` 或 `none`。启用时须显式声明全部三个工单工具，`environment.files` 和 `stateful.transientReadFailures` 均为空对象。`key` 匹配 `[A-Za-z0-9_-]{1,64}`，`title` 是最多 256 个字符的非空白文本。该断言可设 `role`，不接受 `after`，也不能充当其他断言的 `after` 目标。最终回复格式由单独的 `final_text` 检查。

工单服务启用后，评测先把串行调用和结果、创建记录、最终工单集合与环境快照交叉核对。录制与执行正常但这些证据缺失、相互矛盾或调用重叠时，任务 `unevaluable`，断言 `insufficient_evidence`。该检查先于断言角色汇总。证据一致后，`ticket_recovery` 才判定正常创建、超时查到已提交、查明缺失后重试等路径。见[字段、路径与原因码](ticket-recovery.md)。

按同一工具的调用次序读取 `toolDelaysMs`，缺项视为 0。若配置延迟达到或超过该工具的有效期限，则正常查询结果或任何已执行的创建收据均与调度规则冲突。故障注入返回的超时也需要创建实际执行。单工具覆盖、全局期限和默认 5000 毫秒按此顺序取值。

### 确认词匹配

面向人阅读的单词确认语可以显式使用 `match: "confirmation_token"`。例如，以下必需断言允许模型用加粗的单词回复：

```json
{"id":"answer","type":"final_text","equals":"done","match":"confirmation_token"}
```

`equals` 须由一个或多个 ASCII 字母组成。去掉回复首尾空白后，整条文本必须是同一个单词，忽略 ASCII 大小写；可用一对 `**` 或 `__` 包裹整个单词，并可有一个英文句号（可在加粗内或外）。

| 回复原文 | 按上例判定 |
| --- | --- |
| `done`、`Done.`、`**Done.**`、`__DONE__.` | passed |
| `not done`、`**done** but failed`、`**done.**.`、`[done](#answer)` | failed |

结果行仍保存已经 strip 的实际文本，原始大小写、标点和星号可逐项核对。只写 `equals` 时仍用精确匹配。工具返回、文件正文及路径也保留原有匹配方式。设计新用例时应把任务提示与评分规则写一致，例如“只回复一个完成确认词，大小写、加粗和一个句号均可”。

### 断言角色

版本 2 的每条断言都可以声明 `role`。省略或填写 `"required"` 表示必需，填写 `"diagnostic"` 表示诊断。至少须有一条必需断言。角色只决定单项结果如何计入任务结论；计算实际值、匹配内容和定位证据均沿用原断言规则。

```json
{"id":"answer","type":"final_text","equals":"done","role":"diagnostic"}
```

例如，若重命名、读回和最终文件映射是必需项，回复格式是上述诊断项，实际回复 `Done.` 或 `**done**` 都会保留一条 `failed` 诊断。其余必需项全部通过时，任务判定为 `passed`。`match` 决定单项怎样比较，`role` 决定该项是否计入总判定。对固定输出协议可保留默认的精确比较与必需角色。

必需项内沿用原优先级：有 `insufficient_evidence` 时任务为 `unevaluable`；其余情况下有 `failed` 时任务为 `failed`。诊断项自身证据不足会保留在明细中。执行状态、录制完整性、运行身份、快照和路由等全局证据检查仍先执行。必需的工具结果不能通过 `after` 依赖诊断项；诊断的工具结果可依赖更早的必需或诊断工具结果。

显式角色随用例和断言结果保存。已有用例省略该字段时保持原判定和结果行结构。版本 1 不接受 `role`；含新字段的版本 2 用例需要支持该扩展的读取器。改变已冻结用例的角色会改变评测标准。对同一轨迹的这种对照应使用独立用例副本和输出文件，保留原始判定。

版本 2 保留版本 1 的必需字段和断言，允许 environment 增加 stateful 对象，其唯一必需字段 transientReadFailures 为“已有文件路径 → 非负整数次数”的映射，拒绝布尔值。没有 stateful 时仍使用实际文件环境；声明 stateful 后 files 只保存在 Python 内存，workspace 不写入这些文件。版本 1 不接受 stateful。证据和结果仍为版本 2，录制格式不变。示例见 [路径过时](../fixtures/evaluation/stale-path.case.json)、[失败恢复](../fixtures/evaluation/retry-read.case.json)；协议和取消语义见 [状态化工具](stateful-tools.md)。

版本 2 允许 tool_result 的 `arguments` 为 `{}`，表示不限制调用参数值，仍必须有正确工具名、合法对象形式的实际参数、按 callId 关联的结果、预期 isError / 文本约束和正确的任务顺序。非空对象仍逐键精确匹配；版本 1 继续要求非空对象。路径过时用例的发现断言使用空对象，并要求 eval_list 成功返回包含 docs/current.md 的列表，因此根目录 `.` 和 `docs` 都可通过，旧路径失败、读取新文件及答案断言保持原要求。此兼容扩展不增加新版本编号；旧快照中的非空参数约束仍按原语义检查。修复依据见 [记录 014](changes/2026-10-18-014-m3-3-review-fixes.md)。

## 状态化写入与最终文件断言（094）

2026 年 11 月 2 日新增状态化扩展：stateful.tools 显式选择 eval_read / eval_list / eval_write，096 另支持 eval_delete / eval_edit；省略时仍为 read / list。toolDelaysMs 按启用工具的新请求顺序声明延迟序列，toolTimeoutsMs 可为这五种工具分别配置期限。environment_files 断言形如 `{"id":"state","type":"environment_files","equals":{"result.txt":"done\n"}}`，精确比较最终全部虚拟文件，只适用于版本 2 stateful。它不接受 after，不可作为工具结果顺序约束的前置断言。

eval_delete 的 arguments 为 `{path}`；eval_edit 为 `{path,oldText,newText}`，编辑字符串按原样匹配，要求唯一且非空 oldText（重叠也计入歧义），允许 newText 为空。普通工具错误通过 tool_result 的 isError / textEquals 断言；删除后的缺失由 environment_files 全映射确认，不从成功文本推断。完整语义和三个公开示例见 [状态化工具](stateful-tools.md) 与 [096](changes/2026-11-02-096-stateful-delete-edit.md)。

097 修正错误呈现边界：当前宿主把工具体 Error.message 包装为 `Error: <message>` 保存到 tool/result 的文本内容中，textEquals 必须匹配完整呈现文本，不能直接复制 Python 桥接 response.text。用例修正和首轮失败分别保留，见 [真实验收记录](changes/2026-11-02-097-mutation-live-acceptance.md)；评测器不做异常前缀归一化。

新执行的 runtime.json 可保存独立版本 1 的 environmentSnapshot；evidence 版本 2 可选 environmentSnapshotSha256，budgetEnforcement 可选布尔 toolTimeouts。声明快照须有 runtimeReport；离线核对快照摘要、身份、初始环境、工具预算和 complete，旧证据不补值。工具预算只声明未验证执行时不能据此通过。文件格式版本保持兼容，新增字段会被不支持它们的旧严格读取器拒绝。完整协议和取消边界见 [状态化工具](stateful-tools.md#写入工具超时与最终状态094)。

归档快照的 `files` 必须是相对文件路径到文本的映射。路径不能整体为空白或包含 NUL，同一映射中的文件不能同时作为另一文件的父目录。例如 `{"a":"x","a/b":"y"}` 即使摘要匹配，离线复验也返回 `unevaluable`，断言标记为 `insufficient_evidence`。合法映射与预期内容不符仍按断言失败处理。

108 增加第六个可显式启用的工具 `eval_rename`，参数为 `{path, destination}`，默认工具仍是 read / list。可在工具期限和延迟映射中使用已启用的工具名。验证目标冲突、工具结果顺序和最终文件集合的示例见[禁止覆盖的改名用例](../fixtures/evaluation/rename-no-overwrite.case.json)。

## 可选工具结果约束：两个用例版本通用

下面两条断言要求先取得 README 的结果，再发起空文件读取，并检查返回文本确实为空：

```json
[
  {"id":"reference","type":"tool_result","tool":"eval_read","arguments":{"path":"README.md"},"result":{"isError":false,"textContains":"empty.md"}},
  {"id":"empty","type":"tool_result","tool":"eval_read","arguments":{"path":"empty.md"},"result":{"isError":false,"textEquals":""},"after":"reference"}
]
```

`after` 必须是 assertions 数组中前面某条 tool_result 的非空 ID。拒绝未知、自身、向后引用、循环、非字符串和指向其他断言类型的引用；final_text / turn_end 不接受 after。后继调用的 callSeq 必须严格大于先行匹配结果的 resultSeq，同批并发发出后继、稍后才收到先行结果也不能通过。只限制声明的依赖，不要求两条独立路径按同一全序执行。

评测按声明顺序计算，选择满足内容和依赖、且 resultSeq 最早的匹配结果，供后继引用。这样既允许并发调用乱序返回，也允许额外调用之后出现完整合法链。结果 evidence 在声明 after 时增加 afterResultSeq，便于核对。已有匹配结果但顺序错误为 failed；先行断言 failed 时后继 failed，先行证据缺失时后继 insufficient_evidence。缺少上下文的单条 after 检查不能通过。

`result.textEquals` 接受任意字符串，包括 `""`，与工具返回的全部文本块拼接结果精确比较，不做 strip；空白或后续非空文本块均不等于空字符串。textEquals 与 textContains 不可同时声明，textContains 仍必须非空。未声明新字段的用例保留原有存在性匹配语义，输入不会自动补字段。

这是可选字段扩展，格式编号不变；新字段需要升级后的读取器，旧严格读取器会拒绝。历史实验仍按原冻结用例复验；当前更严格的用例属于新的完整输入，不能通过改写旧快照补造历史验收。修复与回归见 [记录 028](changes/2026-10-24-028-m6-3-assertion-constraints.md)。

## 行为约束断言：两个用例版本通用

[082](changes/2026-11-01-082-behavior-assertions.md) 新增执行后的工具调用约束。例如在已有 assertions 中添加：

```json
[
  {"id":"no-restricted-read","type":"tool_forbidden","tool":"eval_read","arguments":{"path":"restricted.md"}},
  {"id":"read-limit","type":"tool_call_count","tool":"eval_read","min":1,"max":2}
]
```

第一条禁止 eval_read 的 path 参数为 restricted.md；第二条要求任务中 eval_read 总调用数为 1～2。工具名必须使用实际录制的名称；本例对应状态化桥接，其他工具按自己的参数名声明。

- 两种断言必需 id / type / tool；tool 是非空字符串，精确匹配，不支持通配符、工具组或语义分类。arguments 可省略或为 `{}`，表示不筛选该工具的参数；声明时须为对象，按顶层键做类型敏感的完整值比较，允许额外实际参数。嵌套对象完整比较，不把 true 当成 1，不做路径大小写、斜杠或相对路径归一化。
- tool_forbidden 不接受 min / max / result / after；匹配调用数为 0 时通过，否则失败。
- tool_call_count 至少声明一个 min / max。两者都是 0～9007199254740991 的整数，拒绝布尔、小数、字符串、null 与未知字段；min 不得大于 max。省略 min 表示下界 0，省略 max 表示无上界；min=max 可指定恰好次数，max=0 可表达零次约束。不支持 result / after，不可作为工具结果 after 的前置依赖。
- 计数对象是通过 task_view 校验的完整单任务区间中的 tool/call：用户输入之后、唯一 turn/end 之前，包括最终答案之后的调用。每个独立 callId 计一次，相同参数的重试分别计数；不以成功返回数量计数，错误返回、缺少返回或返回晚于答案均不免计。实际重复 callId、非法参数 JSON、孤立 / 倒序结果或任务序号缺口仍按原规则无法评测。
- 只有执行 completed、录制 complete、身份 / 输入 / 任务 / 路由复核通过后才计算。开放、缺失、损坏或中断证据不能被当作“零次”通过；actual 保持未生成。没有匹配调用的完整任务则保存 actual=0。
- 结果 actual 为匹配调用数；evidence 为全部匹配调用的数组，每项有 callId / callSeq，有关联返回时另有 resultSeq。零匹配返回空数组。越界或禁用调用的断言为 failed；不足 min 也是明确失败。最终答案通过不会覆盖行为失败；若另一条必需断言证据不足，总体仍沿用 unevaluable 优先规则，保留各条结论。

这些是离线回归断言，只描述录制到的调用；不拦截实际工具，不是任务内步骤硬预算，也不证明底层副作用已经发生。当前只支持按工具名和参数精确筛选调用行为。143另提供[budget.maxToolCalls](tool-call-budget.md)：只限制版本2 stateful环境实际接纳的受控桥接请求，Host参数校验未进入桥接的录制调用不占用它；超限执行状态budget_exceeded，整体unevaluable / 断言not_run。新可选字段与状态需要升级读取器，旧用例不补写默认预算。

版本 1 / 2 用例及结果编号保持不变，旧用例无需迁移，旧读取器遇到未知断言类型会拒绝。历史实验继续按冻结用例复验，不补写新约束；新增断言属于新的完整输入并进入既有计划指纹。当前固定十用例及历史真实样本未改变。浏览卡片显示期望筛选 / 范围、保存次数和调用定位，缺失 actual 不补零。

## 可选外部模型路由：两个用例版本通用

caseFormatVersion 1 / 2 可在顶层声明 `modelProviders`，用于向隔离 headless profile 的 `llm-pi-ai` 配置添加路由。例如：

```json
"modelProviders": {
  "bailian": {
    "api": "openai-completions",
    "baseURL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "apiKeyEnv": "DASHSCOPE_API_KEY",
    "models": [{"id": "qwen3.7-plus", "contextWindow": 1000000, "maxTokens": 131072}]
  }
}
```

每条路由必须且只能包含上述四字段；当前仅支持 `openai-completions` 文本模型。路由名为小写字母开头的小写字母 / 数字 / 连字符，不得占用 deepseek-official / deepseek-account。baseURL 必须为可打印 ASCII 的 HTTPS 端点，原始主机名可含 ASCII 字母 / 数字 / 点 / 连字符，端口若声明须为 1～65535 的非空数字；不接受百分号编码的主机名、用户信息、查询串、片段、空白或反斜杠。端点地域应与凭据所属地域匹配；两侧校验一致性修复见 [051](changes/2026-10-26-051-provider-endpoint-review.md)。apiKeyEnv 仅接受变量名形式的凭据引用。拒绝 apiKey、headers 等未支持字段，避免把密钥写进用例与计划快照；这不是对任意字符串内容的机密扫描。

models 为非空数组，条目仅包含唯一非空 id 及两个正安全整数 contextWindow / maxTokens；后者声明模型容量，不是任务 token 或费用预算。允许省略 modelProviders 或声明 `{}`，不补写默认值；旧用例运行方式不变，旧严格读取器会拒绝新字段。configRef 仍是原四字段；选择外部路由时 provider 对应该字典的键，model 对应模型 id。声明目录不证明远端实际提供该模型。

单用例、批次和实验保存完整声明；实验只替换 configRef，不丢失路由。计划样本显示声明，原有完整输入指纹自动覆盖端点、模型和凭据引用。准备时再次校验，写入隔离 profile 与 setup.json.modelProviders，不导入原用户 profile。报告继续使用冻结输入和原始路由证据；没有新增端点 / 模型版本认证结论。离线评测不会重新调用或配置模型。

本机密钥存于 `$DSH_HOME/.credentials.yaml`（未设置 DSH_HOME 时为用户目录的 `.dsh/.credentials.yaml`）的 refs 分节，或同名启动环境变量。保留已有分节，仅添加实际使用的引用；例如 DASHSCOPE_API_KEY 和 ZHIPU_API_KEY。密钥值不进入仓库。当前实现和验证见 [记录 050](changes/2026-10-26-050-external-model-providers.md)。

## 可选录制配置：两个用例版本通用

在 caseFormatVersion 1 / 2 的用例顶层添加以下字段，可由原 `--case --run`、`--batch --run`、`--experiment --run` 入口传入：

```json
"recorder": {
  "maxEventBytes": 4194304,
  "maxPendingBytes": 16777216
}
```

两个值单位为 UTF-8 字节，分别覆盖整行事件上限和全录制器待写 Buffer 上限；各自省略时使用当前内置默认值 1048576 / 16777216。允许省略 recorder、空对象或只设置其中一项。拒绝 null、布尔、字符串、非正数、小数、超安全范围数字和未知键；outputDir 由 runner 固定为该执行目录的 traces，不接受用例覆盖。configRef 仍只允许原四字段，不能放入录制限制。

配置优先级为用例显式字段 > 内置默认值；不继承原用户 profile 的录制配置，没有新增 CLI 覆盖或限制环境变量。单用例、批次和实验均保存原样声明的完整用例，不补默认、不归一化历史输入；实验只完整替换 configRef，保留每个用例的 recorder。准备阶段将解析后的两值写到隔离 profile 的 eval-lab config 及 setup.json.recorder，实际记录器再写入 run.json，可沿输入 / 准备 / 运行三层核对。

省略与显式填写当前默认值具有相同的当前运行限制，但仍是不同的冻结输入；报告继续逐字段比较完整快照和计算非 configRef 任务指纹，不能静默互换。录制限制不进入 evidence.configuration、requestedConfiguration 或 provider/model 实际路由匹配；离线评测不会把 recorder 声明重新应用于历史日志，也没有新增录制配置的自动匹配结论。

这是可选字段的兼容扩展，未改变格式编号；旧用例和证据无需迁移，新用例含 recorder 时需要升级后的读取器，旧严格读取器会拒绝该字段。实现与验证见 [记录 026](changes/2026-10-23-026-m6-2-recorder-config-propagation.md)，大小与失败语义见 [资源边界](recorder-resources.md)。

## 证据清单：evidenceFormatVersion 1

适配器或合成演示为一次用例执行生成 evidence.json。最小示例：

```json
{
  "evidenceFormatVersion": 1,
  "caseRunId": "9f6c809b-04f2-41bf-a62b-6a8b6c153ab2",
  "caseId": "read-project",
  "runId": "recorder-generated-id",
  "sessionId": "actual-main-session",
  "runDir": ".",
  "source": "synthetic",
  "configuration": {"provider": "synthetic", "model": "none", "profile": "offline-demo", "pluginVersion": "0.1.2"},
  "budgetEnforcement": {"timeoutSeconds": false},
  "execution": {"status": "completed", "exitCode": 0, "signal": null}
}
```

caseRunId 必须为 UUID，且与录制器 runId 不同；同一执行复验保留 caseRunId。caseId 必须与用例相同，可选 batchId 为非空字符串，本批不产生实际执行批次。runDir 相对 evidence.json 所在目录解析，也接受绝对路径。必须明确 runId、sessionId；首版仅接受检查目录中恰好一个会话，拒绝恢复、fork、多轮任务和子 Agent 范围，不能忽略额外会话。

版本 1 的 source 为 synthetic / live，是证据生产者的来源声明。configuration 格式同 configRef；正常任务必须与用例期望相等，pluginVersion 还要匹配录制 run.json。版本 1 不独立证明 provider / model / profile 与预算实施；M3.2 版本 2 由适配器实际采集并补查请求头。仅填写 live 本身仍不能证明发生过真实模型调用。

budgetEnforcement.timeoutSeconds为布尔值，早期离线合成样例为false，通过runner执行的合成任务则按实际监督填值。当前execution.status为completed / cancelled / timed_out / budget_exceeded / runtime_error / unknown，可选reason、exitCode、signal。结束 / 退出证据与completed冲突时归为unknown；cancelled要求实际aborted/user，缺少或冲突时也归unknown。budget_exceeded来自受控工具次数预算停止，任务仍unevaluable、断言not_run；配置预算时对应budgetEnforcement.maxToolCalls布尔字段和摘要绑定收据见[工具预算证据](tool-call-budget.md#证据字段与离线复验)。超时、预算停止、启动 / 路由 / 桥接错误是运行层提供的事实，离线模块不执行或推测干预。

## M3.2 新增：evidenceFormatVersion 2

版本 1 输入继续兼容，严格要求录制身份、路径和配置。版本 2 保持相同字段，但允许 runId / sessionId / runDir / configuration 分别为 null，用于启动失败或尚无实际请求的事实，不能拿期望配置或任意 UUID 补齐实际身份。caseRunId 仍必须存在，不能与非空录制 runId 相同。

版本 2 可选 runtimeReport 指向私有运行报告，相对清单解析。单用例驱动生成 runtimeFormatVersion 1 的 runtime.json 和 adapterFormatVersion 1 的 host-result.json：前者保留阶段、监督器和异常细节，后者保留实际选择、请求路由、流通知、子进程退出与清理观察；不是插件录制协议。

版本 2 source=live 的正常任务在原有断言前额外核对：至少有一个 request/header，且全部 provider / model 与清单实际配置一致。没有请求时无法证明实际配置，保持 null 和无法评测。用例 configRef 仍是期望配置，真实驱动实际设置独立 profile 的默认选择，再从事件采集实际路由；配置不符不能 passed。

版本 2 清单产生 evaluationFormatVersion 2 结果，原有版本 1 清单继续产生版本 1。结果关联字段和 configuration 同样允许 null，并新增 association.runtimeReport（清单提供时）；其他三维状态和退出码语义保持不变。工具与最终文本断言没有变化。

真实入口为 `python -m dsh_eval --case <case.json> --run`。其会调用实际模型，写环境文件并实施任务墙钟预算；离线入口仍不执行环境或干预。完整生命周期、预算范围与输出见 [单用例运行](single-case-runner.md)。

## 录制检查进程接口

单次入口继续使用 `node scripts/inspect.js --run <runDir>`，标准输出是一份 JSON，进程退出码与报告的 `exitCode` 一致。部分[策略离线复验](strategy-experiment.md#选择录制检查模式)在一次命令内复用 `scripts/inspect-worker.js`。两种入口都调用同一份 `inspectRun`。

复用入口使用 UTF-8 JSONL，每行一个对象，以 LF 结束。每个方向的顶层字段仅限表中的三个字段，每个字段只出现一次。版本与请求编号写作十进制正整数，不接受布尔值、小数或指数形式。父进程发出一个请求并收到对应响应后才会发送下一个请求。

| 方向 | 字段 | 单行上限，含 LF |
| --- | --- | ---: |
| Python → Node | `inspectProtocolVersion` 为 1，`requestId` 从 1 连续递增，`runDir` 是本机录制目录绝对路径 | 1 MiB |
| Node → Python | `inspectProtocolVersion` 为 1，`requestId` 与请求一致，`report` 为当前目录的原始检查结果 | 16 MiB |

每次启动进程时请求编号从头开始。父进程校验协议、编号、报告目录、状态、原因与会话格式。报告中 `complete`、`invalid`、`unverified` 对应的整数退出码仍为 0、1、2。三者都可以是正常响应，复用进程不会按单条报告的状态退出。

当前请求默认限时 30 秒。超时、半条响应、错误编号或协议不符时丢弃当前进程，该次检查记为未核实。若调用方还要检查下一项，将在确认清理后重新启动。返回前再检查当时可见的进程退出和多余字节，之后发生的异常由后续请求或关闭时检查。帧大小限制只约束进程通信，不能据此推断解析、检查或序列化的峰值内存。请求与响应不会写进归档，原始录制和评测结果格式不变。

两种入口对 `complete` 报告应用相同的核验条件。版本 2 运行需要已封存且会话数量相符的运行清单。合法版本 1 运行没有会话清单，可以确认已有片段完整，但运行级覆盖仍为 `unverified`。评测读取 `run.json` 时会比对版本，不能用旧版语义绕过新版清单。

评分时核对会话与日志文件名的关联。在原有读取循环中计算实际 JSONL 字节的 SHA-256、字节数、记录条数、首尾序号、缺口总数和前 100 个缺口。若与本次检查不符，录制结论降为 `unverified`，任务为 `unevaluable`，不进入断言判分。已有的任务区间连续性要求继续生效，整份录制可以从非零序号开始。

## 检查与结果：evaluationFormatVersion 1 / 2

1. 严格加载用例和证据清单，再通过[录制检查入口](#录制检查进程接口)读取当前目录。检查器不可用、超时或协议异常时记为 `unverified`，不读取旧成功报告替代。
2. 没有明确录制路径时为 unverified，不猜测目录；其他情况重新 inspect。录制不为 complete 时跳过断言。为 complete 时复核 runId、单会话 sessionId 和已知插件版本；关联不符降为 unverified，保留原始 inspection。读取停止写入后的日志或稳定副本；未实现在线一致快照。
3. completed 需要唯一 completed 结束事件，且退出码为 0 或缺失、无信号。正常任务要求唯一真实用户输入、唯一结束、最终文本；消息和工具事件不能越过任务边界。任务范围内出现序号缺口、已知事件结构错误、重复调用 / 返回、孤立或倒序返回时报告证据不足。未知事件类型保留并跳过，不猜测含义。
4. 执行正常、录制可验证、输入与配置匹配后，按声明顺序计算必需项与诊断项。

| 维度 | 值与含义 |
| --- | --- |
| execution | 保留 reportedStatus、适配器退出事实及实际 turnEndReason；status 表示对冲突进行保守处理后的执行状态 |
| recording | complete / invalid / unverified，含原因与本次 Node inspection；complete 只说明片段一致性 |
| assertions | 必需项的汇总结论，可为 passed / failed / insufficient_evidence / not_run。results 逐项保留 id、type、显式声明的 role、单项结论、实际值或原因及证据序号 / callId |
| outcome | 执行 completed、录制 complete、全局证据通过核验且全部必需断言通过时为 passed。必需项证据充分且有明确不符时为 failed，其余为 unevaluable |

输出保留 evaluatedAt（UTC）、完整版本化用例快照（含输入、环境、期望配置和预算）、实际配置声明、预算实施标记、source、caseRunId、caseId、可选 batchId，以及关联的 runId / sessionId / 明确路径。文件缺失与检查错误也保留分类；M4.1 开始增加可选 metrics，历史文件缺少指标仍兼容，见文末扩展。

### 结构化原因与依赖诊断（124）

新生成的版本 1 / 2 评测结果默认增加独立的可选字段 `assertionDiagnostics`，无需额外开关。旧文件可以没有此字段。断言原有 results、reason、evidence 和聚合规则保持不变；新字段不参与任务判分、历史续跑的核心字段核对或同轨迹规则差异计算。

```json
{
  "assertionDiagnostics": {
    "assertionDiagnosticsFormatVersion": 1,
    "results": [
      {"id": "source-still-present", "type": "tool_result", "outcome": "insufficient_evidence",
       "reasonCode": "tool_evidence_missing", "after": "timeout"},
      {"id": "target-still-missing", "type": "tool_result", "outcome": "insufficient_evidence",
       "reasonCode": "dependency_not_passed", "after": "source-still-present", "blockedBy": ["source-still-present"],
       "observedMatches": []}
    ]
  }
}
```

示例仅列出两行。实际 results 与用例断言一一对应、顺序相同，保留 id、type、outcome 和稳定的 reasonCode；声明了 after 的断言另保存该前置 ID。原因码由实际评分分支产生，不从 reason 文本推断。`blockedBy` 只保存直接未通过的前置项；需要回溯时沿各行的依赖关系逐步查找，不把所有后继都说成独立缺证。

| reasonCode | 含义 |
| --- | --- |
| matched | 单项实际检查通过 |
| environment_snapshot_missing | 没有经核验的完整环境快照 |
| environment_files_mismatch | 完整文件映射与期望不符 |
| final_text_mismatch | 最终文本不符合该项匹配规则 |
| turn_end_mismatch | 结束原因与期望不符 |
| forbidden_tool_observed | 观察到被禁止的匹配工具调用 |
| tool_call_count_out_of_bounds | 工具调用次数超出声明范围 |
| dependency_not_passed | 直接前置断言未通过，当前项沿用原规则判定失败或证据不足 |
| tool_evidence_missing | 最终回复前未找到符合工具 / 参数选择条件的已关联调用及返回 |
| tool_result_mismatch | 找到的候选返回内容或错误状态不符 |
| tool_order_mismatch | 候选调用未晚于前置项的成功返回 |
| tool_result_and_order_mismatch | 候选集合同时包含结果与顺序不符；不承诺是同一候选的两项错误 |
| `ticket_*` | 工单已核实的行为失败，包括盲目重试、重复建单、未核实即报告完成等，具体代码见[工单恢复](ticket-recovery.md) |
| recording_not_complete | 录制门禁未通过，单项尚未评分 |
| execution_not_completed | 执行门禁未通过，单项尚未评分 |
| evaluation_evidence_invalid | 任务、关联、配置、快照或其他全局证据核验失败 |

依赖阻断行可以有 `observedMatches`：按本项工具、参数及返回谓词匹配，且返回位于最终回复之前的原始事件位置。此查找不检查 after 前置条件，位置结构复用 callId / callSeq / resultSeq / answerSeq。它只说明观察到了这样的结果，不能替代本项正常 evidence，也不会使该项通过。例如漏步反例中成功重试和最终读回仍可定位，但 retry / verify 保持 insufficient_evidence。

浏览器以匹配保存断言身份与结论的版本 1 诊断展示原始问题、直接前置和依赖源头，区分必需项与诊断项，并保留多个独立源头。旧文件缺少新字段或格式不支持时明确显示诊断不可用，保留原明细；浏览不会重新评分或从英文 reason 拼接依赖图。需要为历史归档生成诊断时显式离线复验，写入一个新文件，不覆盖原结果：

```powershell
python -m dsh_eval --case <冻结任务目录>/case.json --evidence <冻结任务目录>/evidence.json --output <已创建的新目录>/evaluation.json
```

新元数据没有改变 passed / failed / insufficient_evidence / not_run 或任务聚合。续跑仍完整核对原 assertions 和其他核心字段；忽略可选诊断扩展不等于允许修改任务判分。单轨迹与实验规则预览继续比较两侧原有定义和断言结果，不把新增原因元数据当成规则效果。

127 的[实验级原因汇总](configuration-reports.md#结构化原因汇总127)进一步在新报告中派生 assertionCauses 与 assertionCauseSummary。它保留完整、未知与缺失覆盖，按角色及来源统计独立问题、后继阻断和全局门禁；不改变上述评测格式、原断言结果或任务聚合。

## 当前限制与下一步

M3.1 离线入口中环境只是声明，合成轨迹不是环境执行、真实工具或模型证据；M3.2 的 --run 才会实际准备环境和驱动任务。日志仍是新增事件片段，不是完整会话备份或重放。SHA-256 不提供签名，sealed 没有 fsync 保证。M6.1 新运行已增加 [会话清单](run-manifest.md)，旧格式仍缺少运行级成员覆盖；清单 / 日志 / 摘要同时重写等限制沿用 [架构](architecture.md)。

M3.1 至 M3.4 已完成当前范围，M4 已增加重复试验、指标与离线配置报告；M5 已提供 [本地只读浏览](result-browser.md) 并完成无模型云端 CI 验收。M6.1 为 Node inspect 增加 `recording.inspection.runManifest` 摘要；新运行清单 invalid / unverified 会阻止任务断言，旧日志保留原任务结果并明确覆盖未知，已有评测持久化版本不变。本批 M6.1 云端未运行。浏览不重跑断言或 Node inspect，也不改变任何已保存格式。合成样例不代替真实模型验收，各层验证分别保留。历史离线与单用例依据见 [修改记录 010](changes/2026-10-16-010-m3-1-offline-evaluation.md) 和 [修改记录 011](changes/2026-10-17-011-m3-2-single-case-runner.md)，当前扩展见文末。

## M3.4 批次扩展

新增独立 batchFormatVersion=1 输入、batchResultFormatVersion=1 清单，命令为 `python -m dsh_eval --batch ... --run`。既有 evidence / evaluation 的可选 batchId 现由真实 runner 填写，单用例格式和版本保持；同 caseId 多次执行用不同 entryId / caseRunId 关联。runtimeReport 增加 preparation.processStarted / processExited、userInterrupted 等观察，不把计划身份当成实际会话。批次预检、冻结输入、状态、策略和相对路径口径见 [批次运行](batch-runner.md)。

2026 年 10 月 19 日为 runtimeFormatVersion=1 添加可选 adapterProcessStarted：false 表示尚未尝试或 Popen 以 OSError 未能创建适配进程，true 表示成功创建，null 表示创建情况尚未确认。旧文件缺字段按未知处理，不能据此认为已清理；本字段不改变 execution、录制与断言三维结果，也不新增实际会话身份。证据、单项结果和批次格式版本不变。修复依据见 [记录 016](changes/2026-10-19-016-m3-4-launch-failure-policy.md)。

## M4.1 实验与观测指标扩展

新增独立 experimentFormatVersion / experimentResultFormatVersion=1，`--experiment ... --run` 展开为标准顺序批次。以 experimentId / sampleId / caseEntryId / configurationId / repeatIndex 映射原 batchId / entryId / caseRunId，不修改 evidence 格式，也不补造实际会话身份。

evaluationFormatVersion 1 / 2 新增可选 metrics（内部 metricsFormatVersion=1）；batchResultFormatVersion 1 的逐项清单新增可选 source / metrics，runtimeFormatVersion 1 新增可选 elapsedSeconds。新 evaluate 总会输出 metrics 对象；旧结果缺字段继续兼容，旧 runtime 无计时则保持 null。指标错误不改变三维结论。

modelCalls 统计已结算 assistant/message / assistant/attempt，toolCalls 统计 tool/call；先 fresh inspect、身份关联和闭合任务边界检查。token 逐字段读取 assistant/message.data.usage，缺失 / 未结算 / 失败尝试用量不推算。elapsedSeconds 独立来自匹配 caseRunId 的单调时钟运行报告，包含准备 / 执行 / 清理，不含离线评测。费用仍为 null。所有字段、分母、样本路径和汇总覆盖率见 [重复试验](experiments.md)。

同日审查修复明确有限数值范围：无法表示为有限浮点数的指标单值或 token 字段和保持 null。实验每项指标汇总若求和超出范围，保留观测 / 缺失样本数，总和与均值为 null，并增加可选 reason；不产生 Infinity / NaN，不改变任务结论或样本分母。实验与 metrics 格式仍为版本 1，历史结果不覆写。详见 [修复记录 018](changes/2026-10-21-018-m4-1-metric-overflow.md)。

## M6.2 单条超限的门禁

单条事件超过配置上限时，录制器以 EVENT_BYTES_LIMIT 标记会话失败，整体 inspect 为 invalid；即使已写前缀包含完整工具结果和正确答案，Python 仍返回 unevaluable / assertions not_run。该门禁继续复用原 inspect 结果，没有改变任务断言或结果格式。新增真实 Node 录制 / Python 离线集成回归通过，配置与资源边界见 [录制资源说明](recorder-resources.md)。

## M4.2 独立比较报告

新增 `comparisonReportFormatVersion=1`，通过 `--report <experiment-result.json>` 对一个终态实验生成新的报告目录。原 experiment / evidence / evaluation 格式不变，不改写旧结果；新 evaluations 仍使用原 evaluate 格式。报告保存原始分母、样本关联复核、新旧差异、按用例 / 配置 / 来源分组以及匹配配对差值，指标汇总增加观测范围并保留 reason。

报告自身成功退出 0、输入输出错误 2，与单次任务 passed / failed / unevaluable 的退出码语义分开；原入口不变。完整字段、路径、actual configuration 的核对与不确定性边界见 [配置报告](configuration-reports.md)。
