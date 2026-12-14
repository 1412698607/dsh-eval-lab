# dsh-eval-lab

面向 DeepSeek Harness 的 Agent 行为回归评测项目，提供轨迹记录、受控工具环境、版本化用例、重复实验、离线报告和可迁移只读归档。

[当前能力与验证矩阵](docs/capabilities.md)汇总实现范围、最短复现入口、历史真实证据和未覆盖边界。

用 `npm.cmd run calibrate -- prepare --evidence <任务目录>/evidence.json --output-dir <新卡组目录>` 从已有录制准备[人工盲评卡组](docs/grader-calibration.md)。先查看不含程序评分的任务和轨迹，记录判断及理由后再揭晓该条结果。离线报告分别核对原判、当前重评和候选规则，未判样本不进入统计。卡片含原始任务与工具文本，请保存在本地。

用 `npm.cmd run check:grader-mutations` 检查测试能发现哪些评分缺陷。命令在隔离副本中分别引入十个固定错误，使用合成录制对照任务判定、关键断言和原因码。打开输出目录中的 `summary.md` 查看存活项和触发证据。详见[变异测试与退出码](docs/grader-mutations.md)。

在新 checkout 中运行可浏览的合成工作流，需要 Python 3.12+ 和 Node.js 22.8+，无需安装 Harness 或配置模型：

```powershell
npm.cmd run demo:workflow
# 自动化检查只生成、复验并退出：
npm.cmd run demo:workflow -- --generate-only
```

打开终端输出的完整 `url`，在“工作流演示”中依次查看完整重试、漏步反例、四样本规则影响。前台按 Ctrl+C 停止服务；Windows npm 包装若提示终止批处理，输入 Y。每次运行新建归档，全部为 synthetic / modelCalled=false。输出路径、复验和退出码见[工作流演示说明](docs/workflow-demo.md)。

运行 `npm.cmd run demo:recovery`，比较工单创建在提交前和提交后返回同一超时错误时的处理方式。[工单恢复演示](docs/ticket-recovery.md)用合成策略展示先查询再决定是否重试、盲目重试和重复建单等路径。命令返回 0 表示各场景的判定均符合预期，包括预设的失败反例。全程不调用模型。

用 `npm.cmd run candidate -- --evidence <任务目录>/evidence.json --output-dir <新目录>` 从一次失败中提取必需的失败断言和前置依赖。按[回归候选示例](docs/regression-candidates.md)选取盲重试反例，在同一轨迹上复验后交由人工审核。候选不会自动加入基线。

运行 `npm.cmd run demo:strategy`，在相同任务、故障和工具预算下比较五种工单恢复策略。默认执行 60 个合成任务，不调用模型。打开输出目录中的 `summary.md` 查看任务通过、可评覆盖、重复建单和工具接纳次数，再点开双方证据。用 `npm.cmd run demo:strategy -- --verify <实验目录>` 只读复验。详见[策略可靠性对照实验](docs/strategy-experiment.md)。

运行 `npm.cmd run demo:strategy-regression` 查看[策略版本回归与首次行为分歧](docs/strategy-regression.md)。从 `regression/summary.md` 可定位两份策略在第二次工具调用上的差异。用 `npm.cmd run strategy:regression -- capture` 分别采集版本，使用 `compare` 离线核对，或直接选取既有策略矩阵中的两组任务。门禁退出 0、1、2 分别表示可比且无退化、确认退化、覆盖不足或检查失败。

运行 `npm.cmd run check:strategy-drill`，在临时副本中改变同名策略，验证门禁能否拦住盲重试、放行等价查询，并在缺证时保留已确认的退化。[同名策略退化演习](docs/strategy-regression.md#同名策略退化演习)只用合成任务。五组比较的预期退出码为 `0 / 1 / 0 / 2 / 0`，进程正常完成、双方证据与各组预期都核对通过后，演习退出 0。使用 `-- --verify <完整演习目录>` 只读复验。验收实际候选时请直接传递 `compare` 的退出码。

运行 `npm.cmd run demo:strategy-browser`，按终端输出的完整本机地址打开[双轨迹对照](docs/strategy-regression.md#双轨迹对照)。默认定位到提交后超时的退化样本。两侧工单数、调用次数和回答都相同，第二次操作却不同。可展开相同事件，点击两侧序号核对原录制。已有完整演示目录时加 `-- --existing <目录>`，无需重新生成。

运行 `npm.cmd run check:strategy-ci` 可在本地复现[策略 CI 作业](docs/strategy-experiment.md#在-ci-中生成公开报告)的生成与核对流程。它固定运行两轮，重新检查原始证据，再将公开摘要、统计与校验清单写到独立的 `artifacts/`。用 `npm.cmd run check:strategy-ci -- --verify <输出根目录>` 可从完整实验只读重建这三份文件并比对。下载包仅含公开数据。

`demo:strategy -- --verify`、`check:strategy-ci` 和 `check:strategy-drill` 在各自的[离线复验阶段](docs/strategy-experiment.md#选择录制检查模式)默认复用一个 Node.js 检查进程。每次请求仍重读录制。要和逐次启动的方式对照，可在命令参数中加 `--inspect-mode single`。单任务评测及独立 `inspect` 命令维持原行为。

新评测的[结构化诊断](docs/evaluation-format.md#结构化原因与依赖诊断124)可在页面定位首个缺证步骤和后继阻断关系。漏步场景仍为六项通过、四项缺证；实际成功重试和最终读回可以单独查看，其前置条件未满足时不计为断言通过。旧结果可通过显式离线复验生成新诊断，原文件保留。

运行 `npm.cmd run demo:regression` 可生成四份独立合成实验，验证无退化、明确退化和覆盖不足三种门禁结果。演示核对比较进程、双方来源和两轮样本，从明细复算退出码 `0 / 1 / 2`。三组都符合预期时演示退出 0。CI 仅在检查成功且五份文件与本次生成值一致时发布。真实基线门禁仍应直接传递比较命令的退出码。详见 [CI 回归门禁示例](docs/ci-regression.md)。

运行 `npm.cmd run check:delivery`，检查固定合成流程、门禁、归档搬迁、包外重评及只读HTTP访问。B/C和[139复查修正](docs/changes/2026-11-11-139-baseline-delivery-review.md)已提交为42bc019，该版本345份公开源码的仓库外导出验收通过；最新CI与上传范围见[交付验收140](docs/changes/2026-11-11-140-baseline-delivery-acceptance.md)。138的旧已提交基线和修复前候选各保留原证据，命令不自行认证源码版本，摘要网页渲染仍未验证。用法与准确证据范围见[交付检查](docs/delivery-check.md)。

## 当前功能

- [任务内受控工具预算](docs/tool-call-budget.md)：case v2的stateful环境可声明`budget.maxToolCalls`，第N+1个合法新桥接请求在执行前拒绝，并取消未提交操作、记录独立预算停止原因；只覆盖自有受控工具，当前为合成与真实IPC验收范围。

- [基线回归比较浏览](docs/baseline-regression.md#比较浏览)：查看两个实验的保存门禁结论、可比覆盖、退化 / 改善 / 缺项及不可比原因，分别打开双方原评测、证据和轨迹。CI五文件包缺少原归档时保留结论并提示证据不可用，浏览不调用模型或重评。

- [可迁移只读归档包](docs/archive-bundles.md)：打包实验 / 续跑链与选定报告、预览和对照的必要文件，保留原字节及指纹；搬迁后可核验、重新生成报告并浏览原事件。

- [实验级结构化原因汇总](docs/configuration-reports.md#结构化原因汇总127)：独立统计源头、后继阻断与全局门禁，区分必需 / 诊断角色和来源覆盖；在报告页按原因筛选样本，再打开已有的逐项评测与事件证据。原任务判分保持。

- [新规则四任务验收](docs/changes/2026-11-04-117-live-confirmation-matrix.md) 验证目标占用和超时后重试。一次真实回复 `**done**` 通过确认词必需项，同时保留精确回复诊断失败；新报告和浏览器可定位该样本。

- 对只要求回复一个确认词的任务，版本 2 支持[确认词匹配](docs/evaluation-format.md#确认词匹配)。用例可接受 `done`、`Done.` 或 `**Done.**`，同时拒绝否定和附加说明。旧用例继续精确比较。

- 版本 2 用例支持[必需断言与诊断断言](docs/evaluation-format.md#断言角色)。例如将最终回复格式标为诊断后，任务可按工具操作和最终状态判分，报告仍保留原回复及格式失败。

- [单文件重命名真实验收](docs/changes/2026-11-04-109-live-rename-acceptance.md)：一次 DeepSeek Flash 任务中，工具顺序和最终快照符合用例；精确回复断言失败，总判定经离线复验保持 failed。

- [虚拟文件重命名](docs/stateful-tools.md)：用例可显式启用 `eval_rename`，移动单个文件并拒绝覆盖目标。运行 `python -m scripts.smoke_bridge --rename` 可验证真实工具注册和 IPC，无需调用模型。

- [工具控制组合与统一验收](docs/changes/2026-11-03-099-tool-control-unified-acceptance.md)：多请求并存时的期限、单独取消及迟到响应已有无模型回归和真实组件检查；修正后的三任务清单已在同一冻结实验中全部通过，普通模型任务与取消组合验证范围分开。

- [受控删除与精确文本编辑](docs/stateful-tools.md)：显式启用 eval_delete / eval_edit，支持单文件删除和唯一原文替换；缺失、歧义、超时及取消均有状态保持检查。096 提供三份独立用例；[097](docs/changes/2026-11-02-097-mutation-live-acceptance.md) 记录真实验收发现的错误前缀期望缺陷及修正，首轮失败保留，当前三个场景各有通过证据。

- [受控写入与工具级超时](docs/stateful-tools.md#写入工具超时与最终状态094)：显式启用 eval_write 创建 / 覆盖虚拟文件，配置默认及各工具的毫秒期限，用 environment_files 精确检查最终全部文件。已验证合成录制 / 续跑 / 报告和真实工具注册；[095](docs/changes/2026-11-02-095-live-write-timeout-acceptance.md) 另完成一个 DeepSeek Flash 写入 / 超时重试真实任务，七断言及独立复验通过。

- 作为 Cordis 插件订阅 `session/event`，保留原始事件，包括消息、工具调用、工具结果及轮次边界。
- 每次插件启动创建独立运行目录，每个会话写入独立 JSONL 文件。
- 使用异步写入队列保持同一会话的观察顺序，通过 `session/flush` 和插件卸载等待已排队写入完成。
- 写入失败时记录错误，后续 checkpoint 报错；失败会话停止继续录制，其他会话仍可写入。
- `0.1.2` 完成 M2.2：独立会话状态文件、计数和 SHA-256、待写入容量保护，以及离线 `inspect`；保留 M2.1 的 stderr 诊断和可移植配置。
- M2.3 已完成独立 Web / headless profile 的真实模型联调，新增固定 fixture 的 Python 证据检查；插件版本保持 `0.1.2`。
- M3.1 已实现 Python 版本化用例加载、离线证据断言及执行 / 录制 / 断言三维结果；两个公开合成用例通过，插件版本仍为 `0.1.2`。
- M3.2 已实现 Python 驱动单用例真实 headless 运行、独立文件环境和会话、实际路由采集、墙钟超时 / 取消及退出清理；证据 / 结果版本 2 兼容原版本 1。
- M4.1 已在状态化工具与顺序批次上增加重复试验、配置 / 重复编号关联、明确分母和已观测指标；缺失用量与费用保持 null。
- 实验支持独立 `--plan` 无模型预检与任务矩阵预览；预览 / 执行均可用 `--max-samples N` 限制任务总数，调用数 / token / 费用未知保留 null，见 [实验说明](docs/experiments.md)。
- 预览输出版本化计划指纹；实际执行可带 `--expected-plan-sha256` 重新检查清单、全部用例和任务上限，输入变化时在创建目录或启动任务前拒绝。
- 新实验保存参与指纹计算的原始计划输入快照，离线 JSON / Markdown 报告核对其与冻结用例、保存摘要的一致性；旧实验缺少快照时明确标为 unverified，见 [配置报告](docs/configuration-reports.md)。
- [四任务真实验收](docs/guarded-acceptance.md) 已验证现有 deepseek-flash 的读取 / 恢复各两次，以及上限、预期指纹、保存快照和离线报告链路；首轮深目录准备失败保留，短目录下 4 个真实任务均通过。
- [双配置八任务比较](docs/guarded-comparison.md) 保留空配置模板和无模型配对回归；065 已用 DeepSeek Flash / 百炼 Qwen3.7-Plus 新建 continue 实验，八项全部执行、七通过一失败，两个用例各形成两对 verified / matched / live 样本。失败保留原精确文本断言，不因正常执行或录制完整而判通过。
- 用例可通过 [modelProviders](docs/evaluation-format.md#可选外部模型路由两个用例版本通用) 声明外部文本模型路由，随输入冻结并计入计划指纹；密钥仅按名称引用。`npm.cmd run check:model-providers -- <case.json>` 检查本机真实宿主的路由 / 目录注册和凭据存在性，不调用模型、不验证远端端点。
- [批次级安全续跑](docs/batch-resume.md) 提供 `--resume-batch <batch-result.json> --plan` 无模型复核；显式执行仅安排已协调批次中明确未开始的任务，已完成项经重新 inspect / 评测后复用，未知项阻断。原结果不覆盖；实验层整合由独立续跑结果和版本2 / 3报告提供，原实验汇总仍不回填。
- [实验级安全续跑](docs/experiment-resume.md) 的 `--resume-experiment <result.json> --plan / --run` 接受原实验或已有实验续跑结果；每轮比较预检摘要，只为明确未开始项创建新批次，未知项阻断。保留原用例 / 配置 / 轮次及全部历史证据，与批次入口共用锁和单次领取保护。终态结果可交给 --report，首轮报告版本 2、连续续跑版本 3，分开历史复用与本轮新增用量。
- Windows 单用例、批次、实验及续跑执行在创建新身份与输出前检查完整宿主安装目录长度；路径过深时退出 2，提示缩短 `--runs-root`。续跑检查仍先于领取，保留源资格；`--plan` 不检查未来输出根，详见 [Windows 输出根预检](docs/output-paths.md)。
- 批次、实验与续跑的 `--run` 可用 `--stop-after N` 在本轮 N 项完成、清理及检查点保存后停止后续调度；保留完整矩阵和未开始项，支持重新预检续跑。参数是独立运行控制，不进入计划指纹，也不限制模型调用数或费用，见 [任务边界停止](docs/batch-runner.md#任务边界停止)。
- 同一批次 / 实验 / 续跑入口可用 `--stop-after-tokens N`，在任务边界按本轮新任务报告的 totalTokens 停止后续调度；用量不可用时同样停止，保存已观测 / 缺失覆盖。阈值不限制当前任务，续跑重新计量且需显式设置，详见 [已观测 token 停止](docs/batch-runner.md#按已观测-token-停止调度)。
- [完整十用例双配置比较](docs/changes/2026-11-01-072-full-core-two-config-comparison.md) 已以 DeepSeek Flash / 百炼 Qwen3.7-Plus 执行两轮共四十项，39 通过 / 1 失败，零跳过 / 基础设施错误；独立报告全部 verified / matched / live，各用例两对、零排除。失败保留原精确断言，完整矩阵只描述本次观测，不推断总体优胜、显著性或成本 / 性能改善。
- [四任务真实用量停止验收](docs/changes/2026-11-01-071-live-token-stop-acceptance.md) 已以现有 DeepSeek Flash 按 1 / 1 / 2 完成两用例各两轮，前两段 token 阈值 1、末段 100000。独立版本 3 报告四项 verified / matched / live，历史复用与末轮新增各两项；只验证当前短根及单配置，不提供任务内硬限额或总体模型优劣结论。
- [六任务真实连续续跑](docs/changes/2026-10-29-064-live-continuation-acceptance.md) 已使用 deepseek-flash 按原实验 2 项、两轮续跑各 2 项完成验收；最终六项 verified / matched / live，报告历史复用 4 / 本轮新增 2，147 份选定归档文件摘要不变。范围限于单配置与当前 Windows 宿主，没有双配置比较结论。
- M4.2 已实现保存实验的离线配置报告，重新 inspect 和断言，按实际配置、用例、重复编号及来源配对，独立保存 JSON / Markdown。
- M5 已实现本地只读结果浏览：用例、实验 / 批次、配置报告、三维结果与分页证据；续跑版本 2 / 3 报告可查看全部来源批次、续跑链及分开的历史 / 新增用量，基线回归比较可按保存变化定位双方证据。历史提交 `ca45099` 的独立 Windows 无模型 CI 验收见 [098](docs/changes/2026-11-03-098-mutation-delivery-ci.md)；当前实现与验证范围以[开发进度](docs/progress.md)为准。
- M6.1 已实现运行级会话清单：新 run.json 版本 2 登记应有会话，inspect 可发现整对会话文件缺失；旧日志保留片段检查结果并明确运行级覆盖未知。
- M6.2 已实现可配置的单条事件字节上限，超限拒绝且不截断证据；提供长文本、多会话、慢写入的独立进程资源测量入口。
- M6.3 新增 10 个固定用例，覆盖文件发现、引用链、缺失 / 空文件、中文和故障恢复；审查修复补齐必要步骤的 after 约束和空文本精确比较，复用既有实验、隔离环境及离线报告入口。
- M6.4 已增加独立真实 Web 采集与验收：Windows / deepseek-flash 累计五次任务，保留首次正常失败和旧取消样本；最新取消补验已核对实际工作区与 README 读取，三个最终场景均有工作区匹配的生命周期样本，取消 / 中断任务仍 unevaluable。
- M6.4 [审查 035](docs/changes/2026-10-24-035-m6-4-status-review.md) 的异常启动清理与普通退出时间关联两项 P2 已由 [修复 036](docs/changes/2026-10-24-036-m6-4-startup-cleanup-timeline.md) 处理；新增无模型回归及原生 ConPTY 复验，历史样本与原始证据保留。
- [复审 037](docs/changes/2026-10-24-037-m6-4-final-review-ci-status.md) 保留原云端失败与当时日志不可读的边界；[038](docs/changes/2026-10-24-038-m6-4-ci-capture-path-normalization.md) 修复共享验证函数的父目录规范化缺口并补真实别名 / 越界回归。035 至 038 已提交并推送为 `4b97120`，其云端 202 Python、85 Node、41 JS 语法、compileall 和无模型合成示例全部通过，见 [验收 039](docs/changes/2026-10-24-039-m6-4-push-cloud-ci-acceptance.md)。

接入验证使用本机安装缓存中的 **DSH 0.2.0-rc.2 / Cordis 4.0.4**。插件声明对应的可选 peer，以供 Harness 检查版本兼容性。无需构建，也无需安装依赖即可运行模拟演示和单元测试。

## 浏览已有结果

在项目根目录运行，需要 Python 3.12 或更高版本：

```powershell
python -m dsh_eval --browse
```

打开终端输出中的完整 `url`，即可查看本地结果，按名称、任务结论和来源声明筛选，再从逐次结果进入证据与事件轨迹。“实验续跑”和“批次续跑”有独立列表，无需先生成报告。批次、实验和续跑详情的“调度与停止”显示保存的停止原因、任务数 / token 阈值及本轮 token 观测与缺失覆盖，历史复用不计入本轮。默认读取 `fixtures/evaluation` 和 `runs`，仅在本机提供只读页面，不调用模型、不重新评测、不改写历史文件；终端按 Ctrl+C 停止。保存结论可能已过时，复验仍使用原来的 `--report` 或 `--case ... --evidence ...`。

目录、端口、读取限制及无模型 CI 范围见 [结果浏览](docs/result-browser.md)。[持续集成配置](.github/workflows/deterministic.yml) 将在 push、PR 和手动触发时运行确定性检查；真实模型任务仍需单独选择配置、预算并使用 `--run`。

续跑详情还分开展示启动计划、本轮实际尝试 / 跳过和已保存的合并汇总；新增与合并用量分别显示缺失覆盖，批次合并仅覆盖来源批次计划。旧版没有保存的汇总保持缺失，不从历史文件推算。外层结果尚未保存最终批次路径时，可通过已有执行批次绑定查看范围内的检查点并手动刷新；保存关联不是新的复验或实时一致快照。

逐次结果的“断言诊断”将失败项排在前面，对照本结果内嵌用例的期望与保存的实际值，文本差异保留 Markdown、空格和换行。点击卡片中的工具调用、工具返回或最终答案，可定位并高亮关联轨迹中的事件；缺失字段不补造，定位不代替离线复验。

## 固定评测集

用例现在可显式声明 `tool_forbidden`（禁止指定工具或参数对应的调用）与 `tool_call_count`（用 `min` / `max` 限制匹配调用次数）。正确答案不能抵消已观测的行为违规；失败返回、未返回及答案后的调用也计入任务范围。这是执行后的离线断言，不会在运行时拦截工具。格式与示例见 [行为约束断言](docs/evaluation-format.md#行为约束断言两个用例版本通用)；现有固定集与历史冻结输入保持不变。

先预览固定评测集，不调用模型、不创建运行目录：

```powershell
python -m dsh_eval --experiment fixtures/evaluation/core/core.experiment.json --plan --max-samples 10
```

输出 10 个用例条目、1 个配置、10 个计划任务，以及逐项请求配置 / 超时 / 录制覆盖。预览检查结构和 headless / 插件兼容性，不验证模型可用或任务成功，也不冻结后续执行输入。仅输出 JSON；参数与字段见 [实验预检](docs/experiments.md)。

`--max-samples` 是可选正整数，预览和实际 `--run` 都在读取用例、展开任务及创建目录前检查总数；等于上限允许，超过时返回 2。省略则保持无任务数上限，实际运行时需再次传入；该限制不约束模型调用数、token 或费用。

计划中的 `planFingerprint.sha256` 可作为实际 `--run --expected-plan-sha256 <指纹>` 的预期值。运行会重新读取 / 校验全部输入及上限，匹配后冻结同一组输入再执行；未传该参数保持原行为。指纹不包含文件空白、对象字段顺序或清单绝对路径；具体覆盖和运行示例见 [计划一致性检查](docs/experiments.md#计划指纹与执行前一致性检查)。

固定评测集的无模型测试与显式真实运行：

```powershell
python -m unittest discover -s test -p test_core_suite.py -v
# 以下命令会调用真实 deepseek-flash：10 个用例各一次
python -m dsh_eval --experiment fixtures/evaluation/core/core.experiment.json --run
```

一次任务可能含多次模型请求；该清单没有 token 或费用硬上限。用例范围、真实验收结果和离线复验方法见 [M6.3 固定评测集](docs/core-evaluation.md)。

## Web 生命周期检查

```powershell
npm.cmd run check:web-lifecycle
```

此无模型命令无需安装 Harness 或配置凭据，三个场景使用合成事件、真实子进程和原录制器；取消 / 中断保持任务 unevaluable。每次保存独立证据并重新 inspect，source 固定为 synthetic；其通过不表示真实 Web 验收。

中断验收明确核对受支持的录制版本和非空磁盘检查点；合成 fixture 在 flush 后停止追加，要求覆盖整个前缀。真实 Web 允许检查点之后的有效未确认尾部，但仍须覆盖操作序号，未知版本、空 / 落后检查点和未完成状态替换均拒绝通过。原修复见 [记录 032](docs/changes/2026-10-24-032-m6-4-interruption-gates.md)。

真实 Web 使用另一个显式入口，需要已有 CLI `0.2.0-rc.2`、宿主 `node-pty` 与模型配置：

```powershell
New-Item -ItemType Directory -Force runs/web-lifecycle-live | Out-Null
npm.cmd run live:web-lifecycle -- prepare runs/web-lifecycle-live/normal-new normal-exit
npm.cmd run live:web-lifecycle -- run runs/web-lifecycle-live/normal-new
# 只读复验，不调用模型
python -m scripts.verify_web_live runs/web-lifecycle-live/normal-new --output runs/web-lifecycle-live/normal-new/fresh.json
```

prepare 仅冻结环境并离线安装本地插件；run 启动独立 Web，CUA 在页面提交任务时才调用模型。仓库命令不自动完成浏览器步骤。正常任务完成后输入 `{"type":"shutdown"}` 经真实 ConPTY Ctrl+C 清理；取消必须实际点击页面按钮，中断由监督器终止自己的 PID。完整操作、采集协议、四次尝试及取消样本的覆盖局限见 [Web 生命周期](docs/web-lifecycle.md) 和 [记录 033](docs/changes/2026-10-24-033-m6-4-live-web-validation.md)。

[记录 034](docs/changes/2026-10-24-034-m6-4-cancel-workspace-validation.md) 另追加一个 deepseek-flash 取消任务：提交前注册表 / 原生 cwd 与隔离 fixture 一致，实际 README 读取成功后点击停止，结果 cancelled / complete / unevaluable，工作区两项观测均为 true。旧取消样本不改写，仍保留工作区未知；034 未改生产代码、协议或运行方式。

## 本地演示

在 PowerShell 中运行：

```powershell
Set-Location 'C:\work\dsh-eval-lab'
npm.cmd run check
npm.cmd test
npm.cmd run demo
```

`demo` 写入 8 条模拟事件，不调用模型、不产生模型费用。它只展示日志输出，不代表完成真实 Agent 评测。`test` 在同一进程运行，明确只选 `test/*.test.js`，避免递归执行忽略目录中的历史测试副本；测试内部的真实子进程仍需运行环境支持。041–044 复审修复及历史 CI 见 [045](docs/changes/2026-10-25-045-plan-review-fixes.md) / [046](docs/changes/2026-10-25-046-plan-guard-delivery-ci.md)。历史提交 `c7b627a` 的 CI 见 [070](docs/changes/2026-11-01-070-output-path-delivery-ci.md)。最新交付依据见[进度文档的当前基线](docs/progress.md#当前基线)。

真实组件接入检查：

```powershell
npm.cmd run smoke:host
npm.cmd run check:output
```

脚本自动寻找 Windows npm 缓存里的匹配版本，加载真实 Cordis 和 SessionStore，挂载插件，创建会话并提交工具调用及结果，然后验证导出的事件与原事件一致。它不启动 Web 服务、不执行真实文件工具、不调用模型，也不修改已有 Harness profile。

`check:output` 启动正常录制、真实磁盘写入失败、未关闭录制器直接退出、单条事件超限四个独立子进程，分别核对 `inspect` 的 0 / 1 / 2 / 1 结果及输出通道。只有直接退出场景运行独立录制器，其他场景加载真实宿主组件。超限场景还检查已写前缀保持原样及健康会话封存。父脚本的检查摘要正常写到 stdout。部分沙箱会以 `spawn EPERM` 禁止捕获子进程输出，此时需在获准环境或外部 PowerShell 执行同一命令，失败不能视为通过。

资源测量使用独立真实进程和文件，不调用模型，也不自动加入 CI：

145补充CPU时间、事件循环延迟 / ELU、固定20秒持续输入及严格前后对照；默认仍为原八场景，持续场景显式选择。同负载冻结与结果边界见[录制性能测量](docs/recorder-profiling.md)，逐次数据保留CPU上涨等不利结果，不宣称全面性能提升。

```powershell
npm.cmd run measure:recorder
# 默认 8 类场景各 3 次；可显式改为 1～10 次
npm.cmd run measure:recorder -- --repeats 1
```

结果保存在新的 `runs/recorder-resources/<UUID>/summary.json`，包含输入、实际计数、错误、inspect、内存采样与清单写入量；运行需要子进程权限。测量方法、已测数据和局限见 [录制资源边界](docs/recorder-resources.md)。

若 Harness 安装在其他位置，可以传入它的 `node_modules` 路径：

```powershell
npm.cmd run smoke:host -- 'D:\your-harness\node_modules'
npm.cmd run check:output -- 'D:\your-harness\node_modules'
```

## 安装到 Harness

日志目录按以下优先级选择：

1. Harness 插件配置中的 `config.outputDir`。
2. 宿主进程的环境变量 `DSH_EVAL_OUTPUT_DIR`。
3. 用户主目录下的 `.dsh-eval-lab/runs`；Windows PowerShell 下对应 `$HOME\.dsh-eval-lab\runs`。

显式配置和环境变量必须是非空绝对路径。选中的值无效时直接报错，不退回下一项。分发用 `cordis.patch.yml` 保持空配置，不再绑定开发机盘符；`demo` 与验证脚本仍显式写入项目内的 `runs/`。已有 profile 若保存了旧的显式 `outputDir`，它仍优先于环境变量，需要通过该 profile 的配置方式更改或移除。

插件配置还支持两个独立的正安全整数，单位均为 UTF-8 字节，不通过环境变量配置：

| 配置 | 默认值 | 计量范围 |
| --- | --- | --- |
| `maxEventBytes` | `1048576`（1 MiB） | 一整行 JSONL，包含包装字段、sessionId、序列化 event 及末尾换行；等于上限允许 |
| `maxPendingBytes` | `16777216`（16 MiB） | 全录制器排队及正在追加的 Buffer 总字节数；完成或跳过后释放 |

超限返回拒绝、上报 `EVENT_BYTES_LIMIT` 或 `PENDING_BYTES_LIMIT`，使受影响会话持续失败，flush / close 报错；其他健康会话可继续，但整个运行不能作为完整评测证据。不截断或另存大事件来伪装成功。M6.2 的新默认值可能拒绝以前能录制的大工具结果，需要时显式调高 `maxEventBytes`，同时考虑队列预算。例如插件的 config 对象可设为：

```json
{ "maxEventBytes": 4194304, "maxPendingBytes": 16777216 }
```

Python 的 `--case --run`、`--batch --run`、`--experiment --run` 会生成新的隔离 profile，不继承原用户 profile 的这些限制。请在所引用的用例顶层添加可选字段，例如 `"recorder": { "maxEventBytes": 4194304, "maxPendingBytes": 16777216 }`；允许省略或只设其中一项，未声明项仍用表中默认值。字段必须为正安全整数，不放入 configRef，没有新增 CLI 覆盖。完整用例在任务前冻结，实验只覆盖模型 configRef；准备阶段将有效录制配置写到隔离 eval-lab config 和 setup.json.recorder，可与实际 run.json 核对。详见 [用例格式](docs/evaluation-format.md) 与 [修复记录 026](docs/changes/2026-10-23-026-m6-2-recorder-config-propagation.md)。

`run.json` 保存这两个实际配置；旧日志无需迁移，inspect 不按新默认值拒绝历史大行。单条限制在 JSON 序列化之后、Buffer 分配和反解析之前检查，不能限制原始输入、序列化临时字符串、会话成员表或总内存。细节见 [录制资源边界](docs/recorder-resources.md)。

例如在启动 CLI 的同一个 PowerShell 窗口中，将真实任务日志写入本项目：

```powershell
$env:DSH_EVAL_OUTPUT_DIR = 'C:\work\dsh-eval-lab\runs'
```

该设置只影响当前窗口及其后续启动的进程，已运行的桌面应用不会因此改变环境。

以下命令适用于 CLI 的 **web profile**，需要安装版 CLI 所使用的 pnpm 可执行文件可用：

```powershell
Set-Location 'C:\work\dsh-eval-lab'
npx.cmd @deepseek-ai/dsh@0.2.0-rc.2 plugin --profile web add 'C:/work/dsh-eval-lab'
npx.cmd @deepseek-ai/dsh@0.2.0-rc.2 web
```

插件加载后，服务端终端的 stderr 会显示 `[eval-lab] 日志目录：...`。在 Harness 中创建新会话，提交一个需要读取文件的任务；完成后在该目录检查 JSONL 文件中的 `tool/call` 和 `tool/result`。模型凭据使用你已有的 Harness 配置。

如果你运行的是 Harness 桌面版，应使用它实际使用的版本和 **desktop profile**。这里尚未执行桌面版安装；M2.3 验证的是 CLI 的独立 Web / headless profile，`smoke:host` 仍只验证会话组件和插件事件接入。

## M2.3 真实任务联调

需要已安装的 DSH `0.2.0-rc.2`、可用的 pnpm、Node.js 和 Python（本次为 `3.12.0`）。准备命令通过实际 CLI 插件管理入口，离线安装两个独立 profile，不修改原有 profile，不升级宿主：

```powershell
npm.cmd run live:prepare
# 若无法自动找到匹配缓存：
# npm.cmd run live:prepare -- 'D:\your-harness\node_modules'
```

命令复制 [README fixture](fixtures/live-read/README.md) 到 `runs/live/<check-id>/workspace`，并打印联调目录。独立 home 的凭据配置只引用启动时原 `DSH_HOME`（未设置时为用户 `.dsh`）中的 `.credentials.yaml`，不复制密钥。测试使用宿主默认的 `deepseek-official / deepseek-flash`，不导入原 profile 的自定义模型配置；使用只读文件策略，关闭额外的模型标题请求与遥测。环境变量凭据仍按宿主规则生效。

把输出目录填入以下命令；真实任务会调用模型：

```powershell
$liveCheck = 'D:\your-project\runs\live\<check-id>'
npm.cmd run live:run -- $liveCheck read
npm.cmd run live:run -- $liveCheck missing
npm.cmd run live:run -- $liveCheck cancel
npm.cmd run live:run -- $liveCheck kill
npm.cmd run live:run -- $liveCheck web
```

`read` 要求实际文件工具读取 README 并返回 `projectName`；`missing` 要求读取不存在的文件并报告。`cancel` 收到首个模型流 chunk 后调用实际 Agent 取消接口；`kill` 在同一时点强制停止本次专用子进程。chunk 可以是块边界，不保证已生成正文或执行文件工具。headless 最长运行 120 秒，超时强停算检查失败。

`web` 打印本地认证 URL，在该页面的测试 workspace 提交以下任务。看到完成后，在启动命令的终端输入 `stop` 并回车。控制插件先取消活动 Agent、等待 idle 和 flush，再请求官方启动器关闭；15 秒未退出会强停并报告失败。本次没有验证普通 Web 进程直接信号关闭或页面手动点击停止。

```text
Read README.md using the actual filesystem tool. Return only the value of projectName. Do not modify any files or delegate.
```

每次启动都打印明确的 `<check-id>/<mode>/<launch-id>` 输出目录，保存 stdout、stderr、`result.json` 和 `traces/<run-id>/`。headless stdout 按 JSON 帧检查；Web stdout 为普通日志，可能包含本地认证 URL。原始输出均留在被忽略的 `runs/`，不作为公开样例。

`live:run` 退出 0 表示生命周期达到预期：正常任务退出 0 且录制可检查；取消任务退出 1、保留 `aborted/user` 且正常封存；强停收到 `SIGKILL` 且 inspect 非 0。它还不等于任务内容正确。对本次明确的启动目录检查任务证据：

```powershell
python scripts/verify_live.py 'D:\your-project\runs\live\<check-id>\read\<launch-id>'
npm.cmd run test:python
```

Python 检查器也支持其他四种模式：先重新调用 Node inspect，再核对用户输入、实际工具参数、callId 关联的结果、助手答案及结束原因；工具名不硬编码。它只处理 M2.3 的单会话固定 fixture，输出 `verified: true` 表示该场景证据通过。通用用例管理、状态化工具环境和批次评测由M3及后续独立入口提供，本固定fixture检查器不承担这些职责。

沙箱若以 EPERM 阻止真实子进程，应在获准环境或外部终端执行同一命令，不能将失败计为通过。实际结果见 [修改记录 008](docs/changes/2026-10-15-008-m2-3-live-integration.md)。

## 输出结构

插件统一生成 `<outputDir>/<runId>/`。以下是本地演示和检查使用的项目目录，检查脚本额外使用唯一的 `check-id` 隔离本次验证：

```text
runs/
  <run-id>/
    run.json
    <sha256(session-id)>.jsonl
    <sha256(session-id)>.status.json
  host-smoke/
    <check-id>/
      <run-id>/
        run.json
        <sha256(session-id)>.jsonl
        <sha256(session-id)>.status.json
  output-check/
    <check-id>/
      normal/<run-id>/...
      write-error/<run-id>/...
      abrupt-exit/<run-id>/...
```

新 `run.json` 使用 `formatVersion: 2`，包含原插件版本、运行 ID、启动时间及 `runManifestFormatVersion: 1` 的会话清单、运行状态。JSONL 每行仍使用 `formatVersion: 1`，包含 `runId`、`sessionId` 和完整 `event`。哈希文件名避免会话 ID 被当成路径，原始 ID 仍保存在每条记录和清单中。详细字段见 [运行会话清单](docs/run-manifest.md)。

状态文件使用独立的 `statusFormatVersion: 1`，包含 `recording` / `sealed` / `failed`、接收与写入计数、UTF-8 字节数、首尾序号及 SHA-256。首次会话文件写入必须等待清单登记成功；`flush()` 保存选中检查点但不封存运行，`close()` 停止接收、排空会话队列，最后封存运行清单。插件使用 Cordis 的 `ctx.effect()` 注册关闭清理。

新会话共用待执行登记批次，批次开始才生成完整清单，写入期间新增成员等待下一批。清单与状态替换只对 rename 的 EPERM / EACCES / EBUSY 最多尝试六次，计划退避合计 310 ms，不约束底层 I/O 耗时；持续错误仍使检查点 / 关闭失败。没有增加总内存硬上限，详见 [修复记录 024](docs/changes/2026-10-22-024-m6-1-registration-reliability.md)。

## 离线检查

显式指定一次运行目录，不自动选择最新批次：

```powershell
npm.cmd run inspect -- --run 'C:\work\dsh-eval-lab\runs\<run-id>'
```

命令输出 JSON 报告：

| 退出码 | outcome | 含义 |
| --- | --- | --- |
| `0` | `complete` | 找到的会话片段均已封存，身份、结构、计数、字节数、序号与摘要一致 |
| `1` | `invalid` | 存在明确失败或损坏，包括截断、空日志、摘要不匹配和非法序号 |
| `2` | `unverified` | 仍开放、旧日志缺少状态、版本不支持、无片段或文件无法读取 |

新格式还必须通过清单与目录对照；清单未封存时不能 complete，sealed 清单中登记的日志 / 状态缺失或出现未登记会话均为 invalid。旧版本 1 元信息仍按原片段规则检查，但报告新增 `runManifest.outcome=unverified`，明确其无法确认运行级会话覆盖。必须使用升级后的 inspect 读取新格式，旧 inspect 会拒绝版本 2。

序号必须是严格递增的非负安全整数，允许从非零开始；缺口显示在 `gaps` 中（最多 100 项，完整数量在 `gapCount`），不补造历史。未知事件类型保留可读。旧 JSONL 可以诊断，但不能自动变成已封存片段。开放状态仅复核已保存的检查点前缀，后续完整追加不会被误判为摘要损坏。

请在写入停止后或稳定副本上检查；工具不提供与在线写入并发的一致快照。退出码表示录制片段可校验程度，不代表 Agent 任务通过，也不证明完整会话历史或断电可靠。

日志包含原始会话及工具内容。`runs/` 已加入 `.gitignore`；作品集展示可使用 `demo` 的模拟数据。

## 通用用例离线评测（M3.1）

在仓库根目录运行，使用 Python 标准库及现有 Node inspect：

```powershell
npm.cmd run test:python
npm.cmd run demo:eval
python -m dsh_eval --case 'fixtures/evaluation/read-project.case.json' --evidence 'runs/eval-demo/<demo-id>/<runId>/evidence.json' --output 'runs/eval-demo/<demo-id>/<runId>/evaluation.json'
```

`demo:eval` 输出读取项目名称、报告缺失文件两组 casePath / evidencePath，分别代入评测命令。它用原有记录器生成合成日志，不调用模型，也不执行用例环境。评测先重新运行 Node inspect，再核对输入、工具参数、callId 结果关联、答案和结束顺序。结果文件必须不存在，复验请省略 `--output` 或使用新文件名。

退出码 `0` / `1` / `2` 分别对应任务 passed / failed / unevaluable（输入或输出错误也为 `2`）。仅执行正常且录制有效才判断任务通过或失败；缺工具证据、取消、超时、运行错误和录制损坏分别保留原因。完整字段、预算声明和单任务限制见 [评测格式](docs/evaluation-format.md) 与 [合成样例](fixtures/evaluation/README.md)。

### 在同一份轨迹上比较两套断言

上一节生成的合成证据和已有任务归档都可用于断言对照。取证据旁的 `case.json` 复制为候选用例，只修改 `assertions`，然后运行：

```powershell
python -m dsh_eval --compare-assertions 'runs/<任务目录>/evidence.json' --candidate 'runs/candidate.case.json' --output 'runs/assertion-comparison.json'
```

命令对同一份轨迹复评两次，按断言 ID 展示规则、顺序和判定差异。比较完成即退出 0，任务本身的 passed / failed 见报告两侧。保存为 `assertion-comparison.json` 可在只读浏览器中查看两侧明细与关联事件。详见[同轨迹断言对照](docs/evaluation-format.md#同轨迹断言对照)。

### 预览整份实验更改断言后的结果

准备按用例入口 ID 指定完整候选断言的规则映射，然后运行：

```powershell
python -m dsh_eval --compare-experiment-assertions 'runs/<实验目录>/experiment-result.json' --candidate 'runs/exact-rename-rules.json' --output 'runs/rule-impact.json'
```

命令只读复评已完成实验的同一批录制，按用例、配置和轮次列出翻转及触发变化的断言。报告保留全部计划样本和无法评测的数量。[规则映射示例与退出码](docs/evaluation-format.md#整份实验的规则影响预览)

## 单用例真实运行（M3.2）

以下命令会调用用例指定的真实模型，使用本机匹配版本宿主和已有凭据引用：

```powershell
python -m dsh_eval --case 'fixtures/evaluation/live-read.case.json' --run
python -m dsh_eval --case 'fixtures/evaluation/live-read.case.json' --run --cancel-after-stream
```

每次生成 `runs/evaluation/<caseRunId>/`，独立 home / workspace / 新会话，保存 case.json、evidence.json、evaluation.json 与私有运行证据。第二条是首个请求流 chunk 后程序化取消验收。任务预算包含宿主启动与任务执行，安装准备和清理另计；正常、启动 / 路由错误、两秒超时和取消已实际验证。预算、可空事实、参数和平台范围见 [单用例运行](docs/single-case-runner.md)。

## 状态化工具用例（M3.3）

写入 / 超时示例为 [write-retry.case.json](fixtures/evaluation/write-retry.case.json)。无模型验证可运行 `python -m scripts.smoke_bridge --writes`；显式运行模型使用 `python -m dsh_eval --case fixtures/evaluation/write-retry.case.json --run`。首次写入超时后重试，检查目标文件及其他文件未改，旧十用例固定集保持原样。

```powershell
python -m scripts.smoke_bridge
python -m dsh_eval --case fixtures/evaluation/stale-path.case.json --run
python -m dsh_eval --case fixtures/evaluation/retry-read.case.json --run
```

第一条验证实际 Cordis 工具注册、fork IPC 和 Python 状态，不调用模型；后两条调用真实模型。版本 2 用例通过 `environment.stateful.transientReadFailures` 声明每条路径的暂时读取失败次数；虚拟文件留在 Python 内存，工作区为空，默认工具为 `eval_read` / `eval_list`；094 可显式启用 `eval_write` 并配置工具期限、最终状态断言。详见 [状态化工具与桥接](docs/stateful-tools.md)。

## 顺序批次回归（M3.4）

```powershell
python -m dsh_eval --batch fixtures/evaluation/recovery.batch.json --run
```

会调用真实模型，顺序执行路径过时恢复、暂时读取失败恢复及同用例重置三项。每项新建 home / workspace / 会话和状态，输出 `runs/batches/<batchId>/batch-result.json` 及逐项证据。清单中的 failurePolicy 显式选择 continue / stop；人工中断或无法确认清理时停止后续任务。格式、状态与退出码见 [批次运行](docs/batch-runner.md)。

## M4.1 重复试验

```powershell
python -m dsh_eval --experiment fixtures/evaluation/recovery.experiment.json --run
```

该清单将暂时读取失败恢复用例执行两次真实模型任务，各自从初始状态开始。实验配置完整替换用例的 configRef；可在清单中显式增加配置或重复次数。新结果写入 `runs/experiments/<experimentId>/experiment-result.json`，保留逐次证据与分组统计。取消、无法评测和 skipped 分别计数；token 与计时只汇总有观测的样本。格式、分母、计时范围及限制见 [重复试验](docs/experiments.md)。

## M4.2 配置比较报告

实验清单可设置非负整数 `randomSeed`，以可复现顺序执行完整矩阵；省略时保留原顺序。种子随输入冻结并进入计划指纹，续跑保持原剩余顺序，不重新随机化。种子只控制任务调度，不控制模型采样，详见 [执行顺序随机化](docs/experiments.md#可复现的随机执行顺序)。

对已经结束的实验运行以下命令，不调用模型：

```powershell
python -m dsh_eval --report 'runs/experiments/<experimentId>/experiment-result.json'
```

新建 `runs/reports/<reportId>/report.json`、`report.md` 及逐项复验结果，原实验不覆写。报告先核对冻结任务 / 环境 / 预算 / 断言、身份、实际请求路由和来源，再按同用例与重复编号计算右侧减左侧的描述性差值。保留全部计划分母、匹配覆盖、缺失及溢出原因，不混用合成 / live 来源。只有一个配置也可生成报告，但没有配置间差值；不同 ID 指向同一 configRef 也不视为不同模型。

新报告的 JSON、Markdown 与浏览页面提供按用例 / 配置 / 来源拆分的重复结果分布，展示每轮结果、通过 / 失败次数及不可用覆盖。另支持可评测匹配通过率和配置配对差值的标称 95% 置信区间，显示实际纳入数、排除原因及小样本提示；缺失不补零，区间不代表统计假设已验证。详见 [重复结果分布](docs/configuration-reports.md#重复试验结果分布) 与 [置信区间及边界](docs/uncertainty.md)。

`--reports-root` 可指定新报告目录的父目录。命令行 JSON stdout 固定 UTF-8。退出码 0 只表示报告生成成功，任务分类在报告中分别保留；输入或输出错误为 2。当前支持一个实验或显式续跑链，不计算显著性或赢家；置信区间不改变基线回归门禁。格式、配对条件和不确定性范围见 [配置报告](docs/configuration-reports.md)。

## 基线回归比较

比较两个独立实验的选定配置，重新复验证据，不调用模型：

```powershell
python -m dsh_eval --compare-baseline 'runs/experiments/<baseline-id>/experiment-result.json' --candidate 'runs/experiments/<candidate-id>/experiment-result.json' --output 'runs/regression.json'
```

按用例 entryId 和重复编号列出通过变失败、失败变通过、保持通过 / 失败，以及缺失 / 不可比项。默认要求完整任务输入和配置一致；多配置时用 `--baseline-config` / `--candidate-config` 选择，配置字段变化须显式 `--allow-config-change model` 等放行。退出码 **0** 表示完整可比且无退化，**1** 表示完整可比且发现退化，**2** 表示缺失、不可比或输入错误；返回 2 时仍保留已确认的退化。现有 `--report` 退出规则不变。格式、续跑输入和边界见 [基线回归比较](docs/baseline-regression.md)。

## 当前边界

- 只录制插件观察到的新增事件；不会补齐加载前、恢复会话或 fork 继承的历史。`run.json` 明确标注 `live-events-only`，这些日志不能直接作为完整会话恢复文件。
- 已完成异步写入和封存不代表断电时绝对可靠；没有 fsync、跨进程恢复或日志轮转。状态替换使用同目录临时文件与 rename，当前 Windows 本地文件系统检查通过。
- SHA-256 用于一致性校验，不是签名。新版本 2 元信息可发现保留的清单中登记的整对会话文件缺失；旧格式仍无法检测这类删除。清单、版本、日志与摘要同时被改写，或整个运行目录被删除，均不在检测保证内。
- 已验证 M2.3 固定基线、M3.1 合成离线断言和 M3.2 受控真实单用例闭环；M3.3 状态化工具、M3.4 顺序批次、M4 重复试验 / 离线报告及 M5 本地浏览已完成当前范围。Windows无模型云端CI按各提交独立核对，B/C实现交付与验证范围见[140](docs/changes/2026-11-11-140-baseline-delivery-acceptance.md)；配置比较有合成回归及[072固定双配置矩阵](docs/changes/2026-11-01-072-full-core-two-config-comparison.md)的历史报告依据。四十项观测为39通过 / 1严格格式失败，不构成总体模型优胜、成本或性能改善结论，也不是本轮C新增模型验收。

## 下一阶段

M2 基线与 M3 至 M5 已完成当前实现范围、本地验证和 Windows 无模型云端 CI 验收：

后续语言分工：JavaScript 继续负责 Harness 插件、实时录制、宿主适配和现有 inspect；Python 已实现用例加载与离线断言、状态化环境、顺序批次、重复统计及配置报告。实时跨语言工具桥接已实现，具体边界见 [架构说明](docs/architecture.md) 与 [修改记录 007](docs/changes/2026-10-14-007-python-evaluation-plan.md)。

1. M3.1 已完成：版本化用例、caseRunId、三维结果与 Python 离线证据断言；验证为合成轨迹。
2. M3.2 已完成：Python 驱动受控真实 headless 用例，验证正常完成、启动 / 路由错误、超时 / 取消及专用进程退出。
3. M3.3 已完成：Python 状态化工具环境与 JavaScript 实时桥接，两个真实模型恢复用例通过。
4. M3.4 已完成：顺序批次、环境重置和逐项结果清单，真实恢复批次与异常策略验证通过。
5. M4.1 已完成：实验清单、配置与重复编号、明确统计分母及已观测指标；95 项 Python 检查与新实验两个真实恢复任务通过。
6. M4.2 已完成：冻结输入核对、独立复验、来源与路由匹配配对、JSON / Markdown；117 项 Python 检查及四个历史真实样本报告通过，本批没有新模型调用。
7. M5 已验收：本机只读结果与证据浏览、保存分母 / 配对覆盖、JSONL 分页及 Windows 无模型 CI；`e47de36` 的云端运行中 134 Python、44 Node、31 文件语法、compileall 与合成 demo 均通过，历史页面验证保留。

M1 至 M5 主路线保留原验收。[M6 扩展](docs/plans/m6-reliability-validation.md) 已完成 M6.1 / M6.2 本地实现与验证，以及 M6.3 单配置 10 个任务各一次的真实验收。M6.3 审查修复补齐顺序与空文件断言，首次模型结果保留在 [固定评测集验收](docs/core-evaluation.md)。M6.4 已完成 [合成检查与 Windows / 当前 CLI 的真实 Web 生命周期验收](docs/web-lifecycle.md)：三个最终场景均有工作区匹配样本，保留首次失败和旧取消工作区未知，取消 / 中断仍为 unevaluable。`103c090` 包含 030 至 034，`4b97120` 包含 035 至 038 及三项修复，并已通过新的无模型云端验收。[064](docs/changes/2026-10-29-064-live-continuation-acceptance.md) 增加单配置六任务连续续跑，[065](docs/changes/2026-10-29-065-live-two-config-comparison.md) 增加两用例 / 两配置 / 两轮的完整八任务比较；[072](docs/changes/2026-11-01-072-full-core-two-config-comparison.md)另已完成完整十用例 / 两配置 / 两轮四十项。更多任务与重复、其他平台 / CLI / desktop / SDK仍按需另定，历史失败与各批验证不合并成新实测。原交付范围见 [M3 与后续计划](docs/plans/m3-regression-evaluation.md)。

## 开发文档

- [设计总览](docs/design-overview.md)：架构图、组件职责、连续例子与关键取舍；[证据演示路线](docs/demo-walkthrough.md)从任务结论走到原始事件，[工程问题复盘](docs/engineering-case-studies.md)保留问题、修正和验证依据。

- [M2 开发方案](docs/plans/m2-reliable-recording.md)：M2.1、M2.2 和 M2.3 受控联调基线已完成。
- [M3 与后续计划](docs/plans/m3-regression-evaluation.md)：从固定 fixture 检查推进到用例、单次运行、实时工具环境和批次评测。
- [开发进度](docs/progress.md)：当前已实现和已验证的能力、限制及后续验收目标。
- [M6 方案](docs/plans/m6-reliability-validation.md)、[运行会话清单](docs/run-manifest.md) 与 [录制资源边界](docs/recorder-resources.md)：运行级成员、单条限制、单配置与 Web 当前验收范围。
- [架构与技术取舍](docs/architecture.md)：插件接入、日志格式、Promise 队列、错误和关闭逻辑。
- [Web 生命周期](docs/web-lifecycle.md)：M6.4 合成与真实采集、进程与操作事实、工作区核对及覆盖局限。
- [评测格式](docs/evaluation-format.md)：版本 1 / 2 用例、证据与结果、离线命令。
- [单用例运行](docs/single-case-runner.md)：真实 headless 入口、环境、预算、退出事实和验证边界。
- [批次运行](docs/batch-runner.md)：顺序执行、输入快照、状态重置、失败策略与结果清单。
- [重复试验](docs/experiments.md)：实验清单、样本与实际配置关联、统计分母及指标缺失口径。
- [配置报告](docs/configuration-reports.md)：冻结实验复验、实际配置 / 来源配对、差值、覆盖与不确定性。
- [修改记录](CHANGELOG.md)：按开发批次索引修改内容和验证依据。
- [修改记录模板](docs/templates/change-record.md)：后续改动使用的记录格式。

后续每批修改同步维护对应文档，规则见 [开发约定](AGENTS.md)。当前状态随开发更新，历史修改和验证结果保留在批次记录中。当前摘要的源码 / 资料复核日期为2026年11月11日（Asia/Shanghai）；形成时的合成与离线交付验收见[138](docs/changes/2026-11-11-138-synthetic-delivery-check.md)，后续复查和交付见139 / 140，各批不合并成新模型验收。

公开仓库保留源码、测试和技术文档。原始日志、依赖缓存、个人笔记及本地凭据由 `.gitignore` 排除；环境变量示例只包含占位值。

官方接口参考：[会话事件](https://deepseek-harness.github.io/deepseek-harness/en/reference/subsystems/session)、[扩展插件](https://deepseek-harness.github.io/deepseek-harness/en/reference/cookbook/extension-cookbook)。
