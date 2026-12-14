# 无模型CI回归门禁示例

本示例复用[基线比较](baseline-regression.md)，从公开用例生成四份独立合成实验，调用真实CLI验证退出码，不调用模型、不安装Harness。需要Python3.12+、Node.js22.8+。

当前核验与发布规则见 [161](changes/2026-12-14-161-regression-evidence-checks.md)。[135](changes/2026-11-09-135-synthetic-ci-regression-gates.md) 和 [136](changes/2026-11-09-136-synthetic-regression-review.md) 保留早期实现和验收范围。

## 本地运行

在项目根目录执行：

```powershell
npm.cmd run demo:regression
# 自动化可指定一个尚不存在的目录：
npm.cmd run demo:regression -- --output-dir runs/ci-regression-demo
```

默认写入新的`runs/regression-demo/<uuid>/`。指定目录已存在（包括悬空链接）时退出2且不覆盖；再次运行默认命令生成新的实验和运行身份。完整源文件位于inputs / experiments，比较产物单独位于artifacts。生成器输出JSON索引并退出，不启动浏览服务。

冻结用例、配置、entryId和两轮重复在四个独立实验中相同，行为在运行前固定：

| 场景 | 基线 | 候选 | 比较结果与原退出码 |
| --- | --- | --- | --- |
| no-regression | 两项通过 | 两项通过 | 两项unchanged_passed，0 |
| regression | 两项通过 | 第一项回复WRONG，第二项通过 | 一项regression、一项unchanged_passed，1 |
| incomplete | 两项通过 | 第一项回复WRONG，完成一项后按stop_after=1停止 | 一项regression、一项unavailable，2；已确认退化保留 |

四个实验执行七次合成任务。每次比较都通过独立 CLI 进程重新检查双方证据。覆盖不足场景通过正常调度停止构造，保留第一轮已确认的退化和第二轮未执行的事实。

### 演示怎样判断比较成功

1. 核对进程退出码、标准输出中的完整 JSON 和落盘报告。比较进程写完有效报告后又抛异常，也可能退出 1。演示要求错误流为空，因此写入该流的警告也会导致验收失败。
2. 核对计划、实际实验文件、双方独立的执行身份、任务键和两轮次序。三组比较必须共用同一基线，并分别对应三个独立候选。核对时只打开生成器选定的源文件，不按报告中的路径寻找外部文件。
3. 逐项检查状态、判定和原因，再从明细复算统计、覆盖与退出码。版本、次数和退出码按 JSON 类型比较，布尔值 `true` 或浮点数 `1.0` 不能代替整数 `1`。汇总数字正确也不能弥补重复样本或相互矛盾的判定。
4. 确认源文件摘要在三次比较前后相同，并在返回成功前再次核对五份文件的清单和原始字节。失败时可能留下部分输出。请检查终端中报告的场景和失败阶段，保留该目录并用新目录重试。

演示退出0表示三种预设结果都符合预期，**不表示三个候选都通过门禁或模型任务全部通过**。输入 / 生成 / 预期核对错误退出2，中断退出130；发生错误时可能留下未完成目录。

## CI摘要与产物

本节说明 `deterministic` 作业的五文件门禁产物。`strategy-reliability` 作业生成[策略三文件产物](strategy-experiment.md#在-ci-中生成公开报告)，`strategy-regression-drill` 作业生成[同名策略演习的两文件产物](strategy-regression.md#同名策略退化演习)。各作业的发布条件与文件清单独立。

[确定性工作流](../.github/workflows/deterministic.yml)的生成步骤在上述命令中加上 `--github-output`。本地正常运行无需该选项。生成器将已核验的五份文件按[与策略演习相同的方法](evaluation-format.md#同名策略演习产物)计算组合摘要，在 `GITHUB_OUTPUT` 中追加 `bundle_sha256`。

| 文件 | 内容 |
| --- | --- |
| `no-regression.json`、`regression.json`、`incomplete.json` | 原比较器的三份完整 JSON 结果 |
| `summary.md` | 场景、退出码、覆盖和已确认退化 |
| `index.json` | 版本 1 演示索引及源文件摘要 |

只有前面的检查及交付验收都成功后，摘要步骤才会按清单重读五份普通文件，核对本次生成的组合摘要，再追加已核验的 Markdown。缺件、多件、内容不同或摘要值缺失都会阻止发布。步骤输出与作业摘要文件须位于演示目录外。上传步骤以此前步骤成功为条件，找不到上传文件时会报错。

产物名为 `synthetic-regression-gates-<run_id>-<run_attempt>`，配置保留 7 天。仅上传表中的五个固定路径。步骤间核对与 GitHub 的 ZIP 下载校验分别进行。失败时请查看作业日志，CI 不再上传未完成的演示包。

这些产物只包含固定合成数据的比较结论。保存路径指向原CI工作目录，下载后的五文件集合不包含完整证据，不能当作可独立重评的归档包；本地重新运行命令可生成一套新的完整输入。把下载目录设为浏览根后，可在[基线回归比较页面](baseline-regression.md#比较浏览)查看三份比较；缺少配置范围内的完整源时，双方证据提示不可用。需要搬迁既有证据时使用[只读归档包](archive-bundles.md)。

## 在真实门禁中使用

将已有稳定实验交给原比较命令，保持非零退出码，例如PowerShell步骤：

```powershell
python -m dsh_eval --compare-baseline 'runs/experiments/<baseline-id>/experiment-result.json' --candidate 'runs/experiments/<candidate-id>/experiment-result.json' --output 'runs/regression.json'
exit $LASTEXITCODE
```

输出父目录须存在，输出文件须尚不存在。这里0表示完整可比且无退化，1表示完整可比且有退化，2表示覆盖不足、不可比或输入错误。真实门禁不使用演示程序的“预期反例成功”语义，也不通过忽略错误或强制exit0绕过1 / 2。

该演示不自动选择真实实验、不调用模型、不配置分支保护，也不从固定合成样本推断模型可靠性、总体胜率或性能变化。浏览页面只显示保存结论及可访问关联，不自动生成新比较。
