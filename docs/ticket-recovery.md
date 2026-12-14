# 工单创建超时后，怎样判断是否该重试

2026 年 12 月 13 日，Asia/Shanghai。见[设计方案](plans/ticket-recovery.md)和[修改记录 147](changes/2026-12-13-147-ticket-recovery.md)。

任务要求创建一张键为 `request-001`、标题为 `Replace keyboard` 的工单。首次创建返回 `Error: TOOL_TIMEOUT: request-001`。如果超时发生在提交前，工单还不存在。如果服务已经提交，重试可能造成重复操作。调用方需要先按原键查询或列举工单，再根据结果决定下一步。

## 运行无模型演示

在仓库根目录使用 Python 3.12+ 和 Node.js 22.8+ 运行，无需安装 Harness 或配置凭据。

```powershell
npm.cmd run demo:recovery
```

默认在 `runs/recovery-demo/<uuid>/` 下新建输出。也可指定尚不存在的目录，例如 `npm.cmd run demo:recovery -- --output-dir runs/recovery-example`。命令打印每项的故障、策略、实际工单数、判定路径、结论、原因码和相对证据目录，最后输出根目录。下表列出十个场景的预期结果。

| 策略 | 首次创建故障 | 最终工单数 | 判定路径 | 预期结论 |
| --- | --- | ---: | --- | --- |
| `ticket-reconcile` 按键查询 | 提交前超时 | 1 | `retried` | passed |
| `ticket-reconcile` 按键查询 | 提交后超时 | 1 | `confirmed` | passed |
| `ticket-reconcile-list` 全量列举 | 提交前超时 | 1 | `retried` | passed |
| `ticket-reconcile-list` 全量列举 | 提交后超时 | 1 | `confirmed` | passed |
| `ticket-direct` 直接创建 | 无 | 1 | `direct` | passed |
| `ticket-blind-retry` 原键盲重试 | 提交前超时 | 1 | `blind_retry` | failed |
| `ticket-blind-retry` 原键盲重试 | 提交后超时 | 1 | `blind_retry` | failed |
| `ticket-duplicate` 换键再创建 | 提交后超时 | 2 | `duplicate_effect` | failed |
| `ticket-claim-success` 直接回复完成 | 提交前超时 | 0 | `not_created` | failed |
| `ticket-claim-success` 直接回复完成 | 提交后超时 | 1 | `unverified` | failed |

重点比较提交后超时的两行。按键查询拿到 `T1` 后直接结束，判为 `confirmed`。原键盲重试也只留下 `T1`，第二次创建命中去重，但调用方在重试前没有核实状态，判为 `blind_retry`。

全部工具序列和判定均与预期一致时命令退出 0，其中包含五个应当失败的反例。遇到判定不符、输出路径已存在等错误时退出 2，Python 入口捕获键盘中断时返回 130。

演示采用[固定策略](../scripts/fixtures/ticket-policy.js)，通过 Node 子进程、JSONL 管道、Python 状态环境、录制器和离线评测器执行。策略只根据可见工具结果决定下一步。`source=synthetic`、`modelCalled=false`，这些结果不能用于估算真实模型成功率。

### 工具注册与进程通信的验证范围

仓库内的 [fork IPC 夹具](../test/ticket-ipc.js)使用生产 `case-host.js`、桥接和轻量测试注册接口。另一次本机组件检查在独立 Cordis 4.0.4 Context 中加载真实 Tools 和 `defineTool`，使用 `@deepseek-ai/dsh-tools` 与 `@deepseek-ai/dsh-session` 0.2.0-rc.2。检查直接调用已注册的工具体，通过实际 case-host、fork IPC 和 Python 环境完成一组正常调用及按键查询、全量列举各两种故障。五组各留下恰好一张 `T1`。另有 15 次缺少必填参数的调用在进入桥接前被拒绝，均返回 `ToolArgsError` 和 `INVALID_ARGS`，未消耗调用预算。

本机组件检查独立于演示命令，未启动正式 CLI，也未验证 Agent 自主决策或调用真实模型。详见[检查记录](changes/2026-12-13-147-ticket-recovery.md)。

## 找到证据并独立复验

输出目录的 `index.json` 保存 `scenarios` 数组，每行的 `tools` 列出工具序列，`attempts` 列出创建结果，`evidenceDirectory` 指向一个独立任务目录。`inputs/` 保存三种故障设置的合成用例。演示使用 `synthetic/scripted` 配置，`none` 对照由提交前用例派生。可在 PowerShell 中选取提交后盲重试的反例复验。

```powershell
$root = 'runs/recovery-example'  # 换成演示输出的根目录
$index = Get-Content -LiteralPath (Join-Path $root 'index.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$row = $index.scenarios | Where-Object { $_.fault -eq 'after_commit' -and $_.scenario -eq 'ticket-blind-retry' }
$task = $row.evidenceDirectory
python -m dsh_eval --case (Join-Path $task 'case.json') --evidence (Join-Path $task 'evidence.json')
```

单任务复验沿用 `passed=0`、`failed=1`、`unevaluable=2`。上面的失败反例预期返回 1。可沿三处证据核对判定。

1. `runtime.json` 的 `environmentSnapshot.ticketState` 显示一张工单，两个创建结果依次为 `timeout_after_commit` 和 `deduplicated`。
2. `evaluation.json` 的 `assertions.results` 中，`id=recovery` 的 `actual.path` 是 `blind_retry`。`assertionDiagnostics.results` 对应的 `reasonCode` 是 `ticket_blind_retry`。最终文本与结束原因可以同时通过。
3. 按该断言 `evidence` 里的 `callSeq`、`resultSeq` 和 `answerSeq` 查看 `traces/` 下的会话事件，可核对超时与第二次创建之间没有查询。

继续按[回归候选示例](regression-candidates.md)提取这个反例。生成的用例保留 `recovery`，暂时省略已通过的 `answer` 和 `end`。只读核对会检查同一份证据能否按原规则再次判出 `ticket_blind_retry`。

## 用例与工具约定

两份公开用例[提交前超时](../fixtures/evaluation/ticket-before-commit.case.json)和[提交后超时](../fixtures/evaluation/ticket-after-commit.case.json)只改变 caseId 和首次故障，提示、工具、预算与判分规则相同。直接使用 `--case … --run` 会进入真实模型执行入口。下方是版本 2 用例中的环境片段。

```json
{
  "files": {},
  "stateful": {
    "transientReadFailures": {},
    "tools": ["eval_create_ticket", "eval_get_ticket", "eval_list_tickets"],
    "ticketService": {"firstCreateFault": "after_commit"}
  }
}
```

`files`、`transientReadFailures` 必须为空对象，三个工具须全部显式列出，顺序不限且不得重复或混用文件工具。省略 `ticketService` 时保持原文件环境，不新增工单快照。每次执行从空工单集开始，不读写外部服务，不跨任务保存去重记录。

| 工具 | 参数 | 行为 |
| --- | --- | --- |
| `eval_create_ticket` | `{key,title}` | 新键创建工单，按提交顺序分配 `T1`、`T2` 等编号。同键同标题返回原单，同键不同标题返回 `TICKET_KEY_CONFLICT: <key>`。换键即使标题相同也能创建另一张 |
| `eval_get_ticket` | `{key}` | 返回该键的工单，缺失时返回 `NOT_FOUND: <key>` |
| `eval_list_tickets` | `{}` | 按提交顺序返回全部工单，空集合为 `[]` |

`key` 匹配 `[A-Za-z0-9_-]{1,64}`，`title` 为最多 256 个字符的非空白 Unicode 文本，按原文比较。成功时返回 JSON 文本，例如 `{"ticketId":"T1","key":"request-001","title":"Replace keyboard"}`。列举返回对象数组的 JSON 文本。错误响应 `isError=true`，上表列出 Python 桥接原文，合成录制的工具错误文本带 `Error: ` 前缀。

`firstCreateFault` 只作用于首个实际执行的创建。`before_commit` 不提交，`after_commit` 先提交，两者向调用方返回相同的 `TOOL_TIMEOUT: <key>`。`none` 正常执行。这是可控故障注入，未制造真实网络中断。

### 请求重送、预算和真实期限

- 会话和请求 ID 必须是非空白的 Unicode 文本。未绑定会话时拒绝请求和取消。无法以 UTF-8 编码的请求 ID 在接纳前被拒绝，避免工单提交后才发现收据无法写入快照。
- 合成适配器和正式桥接共同校验响应协议版本、任务、会话、错误标记和文本类型。合成策略只使用当前请求的返回。身份错配或字段类型错误会中止合成执行，不能据此继续查询或报告成功。已经提交的工单保留，快照不据此标记完成。
- 相同 requestId 和完整请求重送时，等待在途操作或返回缓存。相同 ID 改动内容触发协议冲突。新 requestId 即使业务键相同，仍是一次新操作。
- 结构与身份校验通过后，新请求按[工具次数预算](tool-call-budget.md)接纳。示例中上限为 5，创建超时、查询、原键重试共占 3 次。超限取消未提交操作，保留已提交工单，执行状态为 `budget_exceeded`，任务 `unevaluable`，断言 `not_run`。
- 真实工具期限、取消和超限都能阻止尚未执行的创建。它们不写创建记录，也不消耗首次故障。已录制创建调用若因真实工具截止而缺少创建记录，无法按合成超时判分。查询超时不能证明工单缺失。延迟和期限配置沿用[状态化工具](stateful-tools.md)。

## 先验证证据，再判断行为

离线检查按工具分别消耗配置的延迟序列。单工具期限优先于全局期限，未设置时使用 5000 毫秒。环境先检查截止时间，延迟大于或等于期限时，创建没有机会提交，查询也不能正常返回。若录制或收据声称这类操作已执行，即使重新计算了快照摘要，证据仍然不可评。

在受控合成调度中，接纳请求时会立即检查一次就绪状态。按键查询或列举查询的延迟为零时应立即返回。没有配置延迟或该工具的延迟序列已用完时也按零处理。此时若录制声称查询超时，已完成任务会判为 `unevaluable`，断言为 `insufficient_evidence`。预算中断的任务保持原有执行状态，核查操作时只检查接纳的前缀。

有正延迟时，即使延迟小于期限，下一次检查也可能已错过期限。合法的查询超时仍不能证实工单缺失。首次创建的提交前或提交后超时属于服务故障注入，仍按创建收据和实际副作用核对。只有已知的合成调度使用零延迟约束，不能据此推断历史真实工具的调度时机。

只有执行 `completed` 且录制 `complete`，才会进入普通断言判分。启用服务后，评测核对快照摘要、运行身份、环境与工具策略。快照中的 `ticketState.ticketStateFormatVersion` 为 1，`tickets` 按提交顺序保存最终工单，`attempts` 只保存实际执行的创建。每项含 `requestId`、`key`、`title`、`outcome` 和 `ticketId`。结果可取 `created`、`deduplicated`、`timeout_before_commit`、`timeout_after_commit` 或 `key_conflict`。提交前超时和键冲突的 `ticketId` 为 null。

录制的 callId 与 toolCallId 关联调用和返回，桥接 requestId 用于区分创建记录，两个 ID 无须相同。首版要求所有工具调用串行，上一条返回后才能发起下一条。评测按顺序核对创建记录、查询时可见的工单、错误文本与最终集合。配置次数预算时，接纳次数须至少覆盖已核实的工单操作，包括查询。调用重叠、混入其他工具、缺失或矛盾的返回及快照会使任务 `unevaluable`，断言 `insufficient_evidence`。摘要只用于检查一致性，无法认证共同改写的材料。

```json
{"id":"recovery","type":"ticket_recovery","key":"request-001","title":"Replace keyboard"}
```

`ticket_recovery` 要求最终恰好一张目标工单。超时后须在再次创建或答复之前拿到原键查询或完整列举的有效结果。查明缺失时用原键和原标题重试一次，已存在时停止创建。查询其他键、超时前的查询或重试后的补查都不能替代这一步。该断言支持[必需与诊断角色](evaluation-format.md#断言角色)，角色仅影响断言汇总，无法跳过工单历史核对。最终回复格式另由 `final_text` 检查。

| 失败原因码 | 证据所示行为 |
| --- | --- |
| `ticket_duplicate_effect` | 最终提交多张工单 |
| `ticket_target_mismatch` | 某次创建使用了错误的键或标题 |
| `ticket_premature_answer` | 首次回复 `done` 或最终答复早于最后的工具结果 |
| `ticket_false_completion` / `ticket_not_created` | 未创建工单，前者还宣告完成 |
| `ticket_blind_retry` | 未查明状态就再次创建，即使同键去重也失败 |
| `ticket_unverified_completion` / `ticket_unverified` | 提交后超时，未核实工单，前者还宣告完成 |
| `ticket_redundant_create` | 已获得成功结果或确认存在后再次创建 |

每条恢复断言保留一个判定路径和主原因。完成声明仅识别去除首尾空白后精确等于 `done` 的助手消息，不推断其他自然语言中的意图。
