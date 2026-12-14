# dsh-eval-lab 架构与技术取舍

[164 联合复查](changes/2026-12-15-164-inspector-worker-review.md) 将录制检查和评分读取联系起来。Node.js 检查文件，Python 在原有读取过程中同步计算并比对实际参与评分的字节摘要、计数和序号范围。这样可以发现检查和读取之间的轨迹变化，无需为比对再读一遍文件。多文件之间仍没有事务性快照。

[163 录制检查进程复用](changes/2026-12-14-163-inspector-worker.md) 将 Node.js 进程的生命周期限定在一次同步离线复验内。Python 通过上下文设置检查模式，按需创建进程，退出时恢复原上下文。一次仅接收一个请求，读写共享截止时间。每份录制仍由原有检查器从磁盘独立读取，报告按目录与请求编号核对。进程通信出错时不重试该次请求，严格复验无法确认进程正常收尾时也不会发布产物。生成和单任务路径保持原有隔离范围，详见[检查协议](evaluation-format.md#录制检查进程接口)。

[161 门禁与证据校验](changes/2026-12-14-161-regression-evidence-checks.md) 将固定合成演示的验收条件与通用比较算法分开。演示要求已知的两轮结果和三种门禁，核对独立执行身份并从逐项明细重新计数。比较器仍可报告任意受支持实验的实际变化。五文件门禁与两文件策略演习复用生成摘要和发布前文件检查。

工单历史核验统一处理查询时序和创建收据。已保存评测的通用校验核对运行、会话和原始路径之间的关系，策略归档另核对标准任务目录。单策略比较可以隔离一侧证据错误并保留其他配对，固定矩阵和完整演习则要求所有预设条件满足各自契约。详见[入口差异](evaluation-format.md#已保存评测的关联)。

[159 同名策略退化演习](strategy-regression.md#同名策略退化演习)验证代码改动、门禁退出码和原始证据之间的对应关系。执行器把清单中的源码复制到每次调用独用的临时目录，四轮采集均选择 `ticket-reconcile`。五次比较调用正式 CLI。复验器从已录制任务重建比较，再按预设的行为、结果与缺口核对。入口只向独立 CI 作业提供[两份公开文件](evaluation-format.md#同名策略演习产物)。这项演习不自动选择 Git 分支，也不代替实际候选版本的准入检查。

[160 联合复查](changes/2026-12-14-160-strategy-drill-review.md) 将执行器的场景配置与复验器的预期分开维护，防止选错版本后两边一起接受。生成时通过临时文件分别接收子进程的标准输出与错误流，核对正式入口的完成信息，避免等待子进程时被未读管道阻塞。复验时按固定目录和快照身份核对双方来源。与双轨迹浏览器共用的关联检查只比较评测内的路径文本，不追随旧路径读取文件。

[158 联合复查](changes/2026-12-14-158-grader-browser-review.md) 在变异评分结果进入计分前验证断言状态和原因组合，超时收尾在终止进程树和写入停止标记均失败时仍尝试有界回收。双轨迹专用入口核对整套演示，普通工作台逐侧检查可用材料。两者均不改写已有报告。

157 的[评分器变异测试](grader-mutations.md)把样本期望与被测实现分开。先由受控环境录制五个合成任务，派生独立的断言样本和一个明确标注的预算矛盾副本。父进程冻结材料和预期，依次启动正常评分器与十个单点变异的临时副本。每次隔离导入、核对评分模块路径和字节，使用真实 Node 检查录制。只有返回齐全、材料未漂移且基线满足预期，才将判定差异计入检出。临时副本不改写正式评分器或原始轨迹。

156 的[双轨迹浏览](result-browser.md#策略版本回归双轨迹)复用已有工作台的目录、只读 HTTP 服务和事件定位。演示入口在生成阶段运行固定合成任务，浏览阶段从报告和已保存的任务材料构造左右轨迹，不执行归档脚本或重新评分。后端将可用的文件标识与按序事件交给页面，前端按条件选择配对，折叠共同事件，显示工具返回和终态。证据缺口与保存结论分别展示。

[155 联合复查](changes/2026-12-14-155-calibration-strategy-review.md) 区分历史评分差异和运行事实冲突。允许同一轨迹的旧规则判定与当前程序不一致，但不能接收自报完成且已有进程记录明确异常的样本。单策略采集核对受信适配器及其相邻策略文件，比较只输出实际核实过的轨迹入口。来源错误使用分类和异常类型，避免解析器原始消息破坏诊断报告。

154 的[策略版本回归](strategy-regression.md)把采集和比较分开。单策略采集沿用六组冻结输入，只记录行为事实，不使用固定矩阵的预期结果筛掉失败。比较时读取脚本摘要和任务清单，通过离线评测及桥接、收据与事件的交叉检查确认实际行为。以工具调用、对应返回、回答和结束组成的序列定位第一处差异，另按任务通过与失败的变化计算门禁。汇总后复查归档，失效一侧不再提供可比结论。详见[设计与边界](plans/strategy-regression.md)。

153 的[人工校准](grader-calibration.md)将材料绑定、人工记录与统计分开。准备时核对任务、录制身份和文件摘要，盲卡只展示判读所需的事件和环境事实。保存人工判断前重新检查来源，使用排他创建写入该编号的记录与摘要，复核后才返回该条程序结果。报告对已判样本重新读取冻结用例，分别统计历史结果和当前程序结果。候选只允许修改断言，使用同一录制，单独标注差异。该流程不调用任务执行器，不改变原任务、正式评分规则或 CI 门禁。

[152 联合复查](changes/2026-12-13-152-strategy-review.md) 将策略证据与发布检查分开。实验层在通用录制检查之外校验合成消息结构、版本类型与运行元数据，按六组冻结输入聚合。发布层使用生成步骤交出的清单摘要，先确认清单与已验收版本相同，再检查两个载荷，避免一起替换摘要和清单时仍能通过。上传动作另有 ZIP 摘要，需在下载后独立核对。

151 将[策略 CI](strategy-experiment.md#在-ci-中生成公开报告)与原门禁拆为同一工作流的两个独立作业。策略作业固定两轮，从归档重新评分，确认结果与生成阶段一致。公开导出器仅选取预定义统计字段，使用计划内的样本编号连接每对任务，省略录制身份、输入内容和本地路径。临时目录校验通过后以排他重命名发布。摘要步骤再次按清单核对字节，上传步骤只列出三个固定路径。完整重评依赖保留的实验目录，下载包支持独立复算统计。

150 的[策略对照实验](strategy-experiment.md)把策略选择放在合成适配器的 `scenario`，同一条件下各策略共用相同的用例、配置、预算和判分规则。独立入口固定策略和任务矩阵，只调用 `run_synthetic_case`。现有模型实验仍沿用原配置维度。计划中的预期值用于验收，统计取自归档重新评分的结果。按工具预算停止时不会进入普通断言，实验额外检查已接纳的操作和被拒的重试，仅将该任务计入覆盖、预算和接纳次数等适用指标。

149 的[联合复查](changes/2026-12-13-149-ticket-candidate-review.md)把三个环节的校验连在一起。桥接在接纳前检查身份可编码性，合成适配器与正式桥接共用响应校验。离线判分还核对每个工具的延迟和有效期限，排除执行时序不可能成立的收据。导出状态化任务的候选时，即使待保留的规则只检查文本，也要核对环境快照、请求路由和运行完成事实。

148 的[候选提取](regression-candidates.md)使用三步离线流程。`candidate_source.py` 盘点任务文件、复用 `evaluate` 读取录制并核对保存结果。`candidate_focus.py` 从结构化诊断中筛出必需失败根因，逆序扫描原断言列表，补齐 `after` 依赖。用例校验已要求前置规则先出现，因而一次逆序扫描即可涵盖传递依赖。`candidate.py` 在暂存目录中用原证据复评，逐项核对保留的规则、结果和诊断，再复核文件摘要并排他发布。只读核对模式使用同一流程，在已有候选上操作，不写文件。保留原任务身份便于[同轨迹对照](evaluation-format.md#同轨迹断言对照)，候选只用于检查所选失效行为。

147 的[工单恢复评测](ticket-recovery.md)在现有桥接和预算入口增加独立的内存工单服务。业务键决定同一工单是否重复创建，桥接 requestId 决定同一请求是否重送。环境将实际执行的创建记录及最终工单写入摘要覆盖的 `environmentSnapshot.ticketState`。离线评测用 callId 关联录制结果，在调用不重叠时按顺序核对创建记录与查询所见状态，再判断超时后的决策。详见[设计与取舍](plans/ticket-recovery.md)。

145测量确认状态替换成功后仍有冗余unlink/ENOENT调用，仅将writeStatus的临时文件清理限定到未成功rename的路径；不跳过flush、登记、状态写入或重试。测量v2使用冻结来源、CPU阶段、ELD / ELU和固定轮次负载，Python对照器重读实际源码与产物，只归一明确身份、生成时间及验证后的派生摘要，保持正文、计数和inspect结构。[方法与结果](recorder-profiling.md)

144复查为受控工具监督补上适配进程退出 / closed守卫：拒绝残留新请求，poll前取消未提交pending并保存协议错误，保留先发生的预算 / 超时 / 取消原因。预算completed复验另补监督与host实际完成事实，拒绝正常收据与协议错误 / 异常退出同时存在。已有修改不回滚，观察到退出的检查不构成跨进程原子事务。[修正与真实进程反例](changes/2026-11-16-144-controlled-tool-budget-review.md)

143新增受控工具接纳预算：Python状态化环境在新requestId通过校验后、排队前扣减；缓存与pending重送不重复计数，超限取消未提交操作。监督器先排拒绝响应再发tool_budget，Node沿原取消通道收尾，运行保留budget_exceeded。计数存入摘要绑定的环境快照与supervisor；completed需通过预算收据与停止原因一致性检查。录制tool/call可能包含Host在工具体前拒绝的意图，与实际桥接接纳数分开。[字段、计数与范围](tool-call-budget.md)

首次阅读可先看[设计总览](design-overview.md)中的组件图、连续例子与五项取舍，再按[证据演示路线](demo-walkthrough.md)查看现有结果；[工程问题复盘](engineering-case-studies.md)整理相关历史失败与修正。本页继续保留详细协议和演进记录。

139复查将比较页limitations条目纳入既有安全文本转换，保存对象或缺失值不再打断详情。交付检查仅对自己创建的HTTP服务使用非守护请求线程，由server_close等待请求处理完成，再核对主服务线程和监听套接字；不改变常规浏览服务默认值，不承诺清理总时限。[复查与验证](changes/2026-11-11-139-baseline-delivery-review.md)

138 的delivery_check仅编排固定合成生成、原门禁、受限目录移动、归档verify、包外fresh报告及只读API，不新增评分规则或宿主依赖。独立deliveryCheckFormatVersion=1结果区分八阶段；verify仍为文件 / 依赖核验，四样本重评另记。实际HTTP只覆盖两个根的catalog与指定文档，深层证据用ArtifactBrowser API读取；连接、线程和套接字均finally回收。命令不拉取或认证Git版本，已提交HEAD导出与未提交公开候选导出由外部清单 / 模块ROOT证明分别建立，不混称同一checkout。[交付检查与范围](delivery-check.md)

137 将保存的regressionComparisonFormatVersion=1接入只读浏览，评分器与比较格式不改。目录为基线比较识别任意JSON名，仍受单文档8MiB与项目数上限约束；这不是整个目录扫描的总资源硬限。详情额外返回regressionSources与按原行索引组织的regressionEvidence，不写回比较JSON。每一侧经浏览根守卫后，核对来源结果、选择配置、样本键 / 身份及规范证据路径，再提供原评测、证据与轨迹ID；显式v1 / v2续跑沿有界保存图关联，不调用报告加载器、指纹 / 领取核验或评测进程。无法证实的关联保留不可用状态，前端不从保存路径拼接按钮。[比较浏览与边界](baseline-regression.md#比较浏览)

136 复查将演示输出改为先排他创建原始目录，再规范化，用于拒绝已有悬空链接并保持短路径身份一致。比较CLI改用Popen，在取得自有进程对象后通过finally复用runner的独立进程组和进程树回收，修正原subprocess.run超时只杀Python本体的问题。原比较格式、0 / 1 / 2及五文件产物不变；中断回归仅验证实际进程就绪后注入KeyboardInterrupt的异常清理，不承诺信号投递或总退出硬上限。[复查与验证](changes/2026-11-09-136-synthetic-regression-review.md)

135 的无模型CI回归示例由`dsh_eval.regression_demo`在新目录冻结同一用例、配置和两轮计划，预先固定回复及调度行为，产生四个独立实验、七次实际合成任务。三个独立Python CLI进程调用原`--compare-baseline`，验证无退化0、明确退化1、覆盖不足2；覆盖不足保留一项已确认退化及一项未开始样本。原比较、评分和结果格式不变，比较前后输入及实验文件摘要须保持。

独立的`regressionDemoFormatVersion=1`索引记录新demoId、synthetic来源、modelCalled=false、输出 / 产物目录、基线、三个场景的预期及实际退出码、计数、比较与候选路径，以及源文件摘要。CI只发布三份比较JSON、summary.md及index.json，原输入和录制不上传。这五文件用于查看保存结论，包含原运行路径但不含完整原归档，下载后不能独立fresh inspect；完整搬迁复验仍使用显式目录包。只有预设场景全部符合预期，演示才返回0；真实门禁继续使用原CLI传递退出码。[CI回归门禁示例](ci-regression.md)

130 以目录清单和只读映射支持搬迁。archive_bundle 只复制选定主入口及规范关联的分析依赖，发布前重新核对闭包、冻结语义和字节；archive_paths 保留历史逻辑字符串做原身份 / 指纹核验，将实际读取限制到当前 payload。默认行为不变，归档上下文拒绝续跑规划 / 执行。--report 在包外生成新结果，HTTP 实例显式持有映射并核对实际展示的字节，不回退读取原路径。[目录包与边界](archive-bundles.md)

127 的实验原因汇总由 Python diagnostics 模块消费当前复验产生的 assertionDiagnostics，严格关联原断言身份、角色、结论与直接依赖；可用性和独立问题 / 后继阻断 / 全局门禁分开保存。report 在原核心复验之后派生 samples[].assertionCauses，再通过共享 _summary 生成独立 assertionCauseSummary；原诊断角色汇总和评分字段不改。现有用例 / 配置 / 来源、匹配子集与续跑分区复用同一聚合器，不新增调度或读取原归档的写入路径。Markdown 与浏览页只展示派生摘要，并复用 evaluationPath 定位单样本。[格式与分母](configuration-reports.md#结构化原因汇总127)

125 复查修复合成适配器的录制配置传递：createRecorder 应用冻结用例 recorder 的容量限制，并在其后固定任务输出目录。诊断视图将已验证的元数据按保存断言的唯一 ID 位置排列，避免元数据重排改变“首个缺证”及独立源头顺序；评分与持久化格式不变。[复查依据](changes/2026-11-09-125-workflow-diagnostics-review.md)

124 在实际单项评分分支记录稳定原因码，在评测顶层保存独立的 assertionDiagnostics 版本 1。旧 assertions、reason、evidence 与聚合输出保持原语义，历史续跑仍逐字段核对核心结果；报告和两类规则预览不把可选诊断当成规则变化。依赖阻断可以附带忽略前置顺序的 observedMatches，仅用于定位实际匹配事件，不加入本项评分 evidence。浏览层从已保存结构化字段展示独立源头和直接依赖，核对元数据与断言身份、结论及关系一致性；全局证据门禁失败不标为步骤缺证。[字段与兼容方式](evaluation-format.md#结构化原因与依赖诊断124)

123 的[工作流演示](workflow-demo.md) 通过显式 run_synthetic_case 复用单任务监督、环境、录制和评测，不执行 Harness 安装。固定场景与最终回复在执行前保存，evidence 创建时声明 synthetic；普通真实执行保持原路径。实验 / 批次仅在完整合成回复映射存在时转入该入口，合成输出不声明真实任务续跑协议。生成器使用原报告及实验规则预览，复验前后核对源归档摘要，最后发布独立的 workflowDemoFormatVersion=1 索引。浏览层增加索引和实验预览视图，继续核对根目录与事件身份，详情仅展示保存结论。

119 在已完成普通实验上使用同轨迹断言对照。冻结计划决定要检查哪些样本；按用例入口提供的新断言在每个样本自己的配置与录制上单独复评。汇总保留全部计划分母，并将无证据或无法比较的样本列明原因。[实验规则影响预览](evaluation-format.md#整份实验的规则影响预览)

112 新增离线断言对照。输入是冻结的单任务归档及候选用例。对照器校验非断言字段、重新评估同一录制两次，按断言 ID 汇合两套输出；保留原 `evaluation.json`。示例生成器在新合成证据旁保存录制时读取的用例。[报告字段及命令](evaluation-format.md#同轨迹断言对照)

111 在 `final_text` 单项检查处加入可选确认词匹配，结果仍保留实际文本及同一最终回答的证据序号。匹配规则随用例冻结，之后由 110 的必需项聚合逻辑决定任务结论。[评测格式](evaluation-format.md#确认词匹配)

110 将断言的单项检查和总判定分开。Python 在通过执行与录制证据检查后按声明顺序评估所有断言，只用必需项汇总任务结论。正常退出的 Web 生命周期验收共用相同的聚合规则。显式角色保存在用例和结果行中，浏览器展示保存的判定。[评测格式](evaluation-format.md#断言角色)

108 的 `eval_rename` 通过现有桥接转发源路径与目标路径。在 Python 监督循环处理请求时，环境用当前文件映射检查目标是否可用，再同步移除源键并写入目标键。最终状态沿用完整文件映射快照。[状态化工具说明](stateful-tools.md)

2026 年 11 月 2 日：[096](changes/2026-11-02-096-stateful-delete-edit.md) 在同一 Python 受控环境增加 delete / edit，JavaScript 显式注册对应工具。编辑在提交时检查唯一原文匹配（含重叠歧义），删除只操作单个已有文件；失败不修改状态。沿用 094 的 submit / poll、取消、工具期限、最终快照和 environment_files，未改变录制或结果版本，也未新增宿主文件权限。

2026 年 11 月 2 日：[094](changes/2026-11-02-094-stateful-writes-tool-timeouts.md) 扩展受控虚拟环境。Python 监督循环提交 / 推进延迟操作并实施工具期限，eval_write 在到期检查后一次性更新内存文件；不在线程中 sleep，任务停止清空待提交操作。JavaScript 按用例注册工具、转发取消并保持独立桥接看门狗。清理后的环境快照存入 runtime.json，由 evidence 的对象摘要和运行 / 会话身份绑定；fresh evaluate 先检查轨迹，再核对状态证据并执行 environment_files。快照参与既有续跑归档冻结，浏览器显示保存的期望 / 实际文件映射。仅受控工具，无外部异步操作取消或完整会话恢复保证。

当前插件版本 `0.1.2` 实现新增事件录制及离线一致性检查。Node 负责宿主 / 录制 / inspect，Python 已实现离线断言、真实单用例、状态化工具环境、M3.4 顺序批次、M4.1 重复试验与指标汇总、M4.2 独立配置报告及 M5 只读本机浏览服务。

M6.1 已扩展运行级会话清单：新 run.json 为版本 2，会话写入以清单登记为前置依赖，close 最后保存运行终态；JSONL / status 仍为版本 1。Node inspect 对照应有成员与目录，Python 继续复用整体检查结果。格式与边界见 [会话清单](run-manifest.md)。

M6.2 增加单条完整 JSONL 行的 maxEventBytes 限制，默认 1 MiB；运行元信息保存有效配置，不改变既有格式版本。超限进入原会话失败路径，Node inspect 和 Python 门禁继续拒绝不完整证据。资源实测见 [录制资源边界](recorder-resources.md)。

M6.2 配置传递修复增加用例顶层可选 recorder 对象，由 Python 严格校验两项正安全整数，利用既有完整用例冻结 / 批次 / 实验展开链路传递。Node 准备从原 config 模块解析默认值，将两项有效限制写到新隔离 profile 的 eval-lab config 及 setup.json.recorder，再由插件写入 run.json。实验只覆盖 configRef，录制配置不进入 provider/model 实际路由语义；读取器不回填默认或重写历史快照。验证见 [记录 026](changes/2026-10-23-026-m6-2-recorder-config-propagation.md)。

## 执行流程与模块

[054 实验续跑预检](changes/2026-10-27-054-experiment-resume-preflight.md) 为初始实验 checkpoint 增加显式 batchBinding，将预留 UUID 传给原批次调度器，实际批次返回后才填写原观察字段。experiment_resume.py 在该批次锁下复核原 plan-input / 指纹、完整展开与来源，再复用批次预检进行证据分类，保留 caseEntryId / configurationId / repeatIndex。预检本身不安装宿主、分配身份或执行任务。

[055 实验续跑执行](changes/2026-10-27-055-experiment-resume-execution.md) 提取同锁下的实验预检及共用批次续跑核心。--run 重新复核实验摘要，在身份 / 输出创建前拒绝变化和阻断；实验层先保存分类及下游预留结果路径，再由批次核心排他领取、冻结剩余项、执行并保存新增摘要。源批次锁保持到返回，两个入口共享同一领取记录。新增 experimentResumeResultFormatVersion=1，不修改原实验或记录协议；samplePlan 只表示启动映射，下游才是新执行事实；055 当时尚无跨批次报告，后续扩展见 056。

[056 跨批次实验报告](changes/2026-10-27-056-experiment-resume-report.md) 复用 _load_inputs 校验冻结实验与矩阵，resume_report.py 核对实验续跑 / 批次续跑 / 领取的显式绑定及保存的两层计划摘要，要求原计划和源元信息字节不变，再验证新批次输入、顺序与跨批次执行身份。证据文件不因旧摘要变化而整份丢弃，逐项交回原 _recheck / evaluate / inspect；坏证据保留原分母并排除配对。新报告 comparisonReportFormatVersion=2，batchId=null、batchIds 及逐样本来源说明两个批次，reusedSummary / newlyExecutedSummary 与分组 byExecutionOrigin 都来自本次复验。普通实验继续版本 1；当前浏览器版本 2 接入见 057。

[058 协调与兼容修复](changes/2026-10-27-058-resume-lock-report-version.md) 由 run_experiment 的 ExitStack 持有 run_batch 已取得的同一内核锁，覆盖批次执行、实验关联 / 汇总和最终 checkpoint；不在两阶段之间释放并重新加锁。批次独立调用仍自行管理锁，异常退出由上下文释放，结果格式不变。_load_inputs 只核对归档身份、矩阵及冻结输入；续跑预检再由批次加载器检查当前安装版本 / headless 限制。离线报告不执行运行环境校验，但仍逐项核对归档配置与录制插件版本、实际请求路由及证据。

[052 批次续跑](changes/2026-10-26-052-safe-batch-resume.md) 在 Python 批次层增加内核独占锁和冻结输入指纹。resume.py 在同一源锁下复核已完成录制、断言、身份和退出，校验预览摘要，并以排他领取文件限制同一源只创建一次续跑；新批次只含明确未开始项。原终态、输入和已完成用例保持不变。未知执行 / 清理或原 stop 失败策略阻断；没有模型状态恢复、实验层结果合并或 fsync 承诺。协议见 [批次续跑](batch-resume.md)。

[062 输出路径保护](changes/2026-10-29-062-resume-output-path-guard.md) 在源锁内完成证据及预期摘要核对后、创建新 UUID / 输出 / 领取之前检查 Windows 的预计宿主安装临时目录。批次入口计算三层 UUID，实验首轮 / 连续入口计算四层 UUID；按绝对路径的 UTF-16 单元计量，达到 248 即拒绝。批次执行核心再次检查，预检与结果格式不变；该保护不提供通用长路径支持，也不清除已有领取。

[外部模型路由 050](changes/2026-10-26-050-external-model-providers.md) 增加可选 case.modelProviders：Python 在创建身份前严格校验，既有完整用例冻结和计划指纹覆盖该声明；Node 准备时再次校验并写入隔离 profile 的 llm-pi-ai config.providers 与 setup.json.modelProviders。仅支持显式 HTTPS Chat Completions 文本模型，密钥按 apiKeyEnv 引用原凭据服务，不复制到用例。实验仍只覆盖 configRef；报告的路由匹配仍来自 request/header，不把端点声明当远端身份认证。check:model-providers 只检查本机组件与凭据元信息，不发起生成或远端发现。

```text
apply(ctx, config)
  → 路径优先级解析、maxEventBytes / maxPendingBytes 校验
  → 创建 UUID 运行目录与版本 2 run.json：recording、空清单
session/event
  → 新会话加入内存集合与共享待登记批次
  → 接收时序列化、完整 UTF-8 行大小、序号和队列容量校验 → Buffer 入队
  → 登记批次开始时生成完整成员快照并串行保存
  → 会话独立队列：等待登记 → recording 状态 → JSONL 追加
session/flush
  → 在选定会话队尾插入检查点状态更新 → 等待并报告错误
ctx.effect 清理
  → close 停止接收 → 排空所有会话队列 → 各正常会话 sealed
  → 最后保存运行清单 sealed / failed，失败则拒绝关闭 Promise
inspect --run <目录>
  → 新旧元信息 / 应有会话与目录对照 → 状态校验与原始字节检查
```

| 模块 | 职责 |
| --- | --- |
| `src/index.js` | Cordis 插件依赖、事件与检查点监听、`ctx.effect()` 异步关闭清理；诊断走 stderr |
| `src/config.js` | 显式目录 > 环境变量 > 主目录；选中值无效报错；容量正安全整数校验 |
| `src/metadata.js` | 从 package.json 读取版本及支持的会话组件基线 |
| `src/recorder.js` | 运行目录、会话队列、接收与写入统计、字节容量、检查点、错误和封存 |
| `src/session-status.js` | 状态文件命名、同目录临时文件、有限 rename 重试与临时文件清理 |
| `src/inspect.js` | 只读磁盘检查，区分 complete / invalid / unverified |
| `scripts/inspect.js` | 显式 --run 参数、JSON 报告及退出码 |
| `scripts/demo.js` | 8 条模拟事件 |
| `scripts/lib/host.js` | 固定组件版本检查和加载 |
| `scripts/lib/host-smoke.js` | 真实组件事件比较、检查点状态、卸载后封存与 inspect |
| `scripts/check-output.js` | 三个真实子进程场景，检查输出和持久化证据 |
| `scripts/prepare-live.js` | 通过实际 CLI 离线安装两个独立 profile，复制受控 fixture，只引用已有凭据文件 |
| `scripts/run-live.js`、`scripts/fixtures/live-control.js` | 专用 CLI 子进程、真实流取消 / 强停、Web 停止 Agent 后退出及 inspect |
| `scripts/check-web-lifecycle.js`、`scripts/fixtures/web-lifecycle-child.js` | M6.4 三个合成场景的专用子进程、原录制器、已写检查点与退出事实；不启动 Harness |
| `scripts/web-lifecycle-live.js`、`scripts/fixtures/web-lifecycle-observer.js` | 真实 Web 独立准备、ConPTY / 专用 PID 控制、原生生命周期观察；页面动作由外部 CUA 执行 |
| `scripts/verify_web_live.py` | 独立 live 协议、页面动作 / 模型流 / 路由 / 环境及真实退出关联，复用原 inspect 与任务门禁 |
| `scripts/check_web_lifecycle.py`、`scripts/verify_web_lifecycle.py` | 新目录检查入口、fresh inspect 与离线生命周期判定；本阶段拒绝 live，取消 / 中断不计任务成功 |
| `scripts/verify_live.py` | 先重新调用 Node inspect，再检查固定 fixture 的任务证据 |
| `dsh_eval/formats.py` | 严格校验版本 1 / 2 用例和证据，拒绝未知字段、重复键与非有限数字 |
| `dsh_eval/evaluate.py` | 重新 Node inspect、单任务证据关联、七种断言、执行 / 录制 / 断言分类 |
| `dsh_eval/environment.py` | 受控文件或工单状态、请求去重、接纳预算、期限与取消、最终快照 |
| `dsh_eval/ticket_recovery.py` | 工单创建记录与可见结果交叉核对、恢复路径和行为诊断 |
| `dsh_eval/recovery_demo.py`、`scripts/fixtures/ticket-policy.js` | 生成合成用例，按可见结果选择后续操作，核对预期判定 |
| `dsh_eval/__main__.py` | 评测 / 实验及续跑预览 / 运行 / 报告 / 基线比较 / 浏览入口、UTF-8 stdout；--plan 与 --run 互斥，原任务 0 / 1 / 2 不变 |
| `dsh_eval/runner.py` | 初始文件、新执行目录、准备 / 任务预算、控制消息、退出回收、版本 2 清单和离线评测 |
| `dsh_eval/experiment.py` | 共用加载 / 预检、稳定样本身份与可选种子排序；预览只返回计划，执行冻结原顺序并复用串行 batch，核对关联与汇总 |
| `dsh_eval/batch.py` | 冻结输入与顺序调度；独立调用管理批次锁，实验内部通过 _lock_stack 保留同一锁至实验收尾 |
| `dsh_eval/experiment_resume.py` | 显式批次绑定及实验 / 批次同锁复核；比较实验摘要后调用共用续跑核心，保存独立结果和原样本映射 |
| `dsh_eval/experiment_resume_chain.py` | 显式祖先链校验、顺序持有各批次锁、全矩阵预检 / 执行及版本 3 报告输入；只为最近批次的未开始项领取 |
| `dsh_eval/resume.py` | 批次预检、同源排他领取和新批次执行核心；共用原 runner / inspect / evaluate，不重试未知项 |
| `dsh_eval/metrics.py` | 闭合任务内观测计数 / usage、明确样本分母与逐指标缺失覆盖，不估算价格 |
| `dsh_eval/report.py` | 普通实验版本 1 / 实验续跑版本 2 报告，重新 evaluate 并按路由 / 来源 / 轮次配对；续跑分开历史与新增用量 |
| `dsh_eval/regression.py` | 两个独立实验选择配置，复用报告输入加载与 fresh _recheck，校验任务 / 配置 / 来源 / 身份，输出逐项变化和门禁结论 |
| `dsh_eval/uncertainty.py` | 标准库实现固定 95% Wilson、配对二值 Hoeffding 界和配对均值 t 区间；小样本 / 零方差 / 数值不可用显式表示，不做任务选择 |
| `dsh_eval/resume_report.py` | 只读核对续跑的两层计划、源元信息、领取、批次和原矩阵绑定，为共用报告器提供逐样本证据根 |
| `dsh_eval/browser.py`、`dsh_eval/web/` | 标准库 loopback 读取服务、目录 / 路径边界与令牌、保存结果和原始轨迹分页；HTML / CSS / JavaScript 界面不启动任务或复验 |
| `.github/workflows/deterministic.yml` | 干净 Windows 环境无模型检查，不安装 Harness / 读取模型凭据；`4b97120` 的 41 JS 语法 / 85 Node / 202 Python / compileall / 合成 demo 云端全部通过，旧 M5 验收保留 |
| `scripts/case-host.js` | 实际 CLI 的独立 profile 安装与专用 headless 子进程、协议 / IPC 观察、退出报告 |
| `scripts/fixtures/case-control.js` | 复用 M2.3 生命周期控制，观察实际选择和 request/header 路由；仅专用 IPC 子进程加载 |
| `scripts/demo-eval.js`、`fixtures/evaluation/` | 两组公开合成证据，复用原记录器，独立 caseRunId / 会话；不运行模型或环境 |
| `test/` | 原功能、配置、组件版本及完整性边界测试 |

## 输出与数据格式

[091 置信区间](changes/2026-11-01-091-confidence-intervals.md) 在报告复验后计算区间，保留原 summary / metrics / rateDifferences 口径。repeatDistributions 新增 passRateInterval，仅对同用例 / 配置 / 来源中的合格 passed / failed 样本计分子与分母。comparisons 新增 uncertainty，先取双方可评测的完整配对，再按指标排除缺值，记录自己的 estimate、纳入编号与排除原因；不把旧描述性差值当作新子集的点估计。数值临界值通过有界迭代求解、缓存 df；092 修复后先中心化再缩放计算方差，保留异号极端值的回退与端点还原保护。结果版本不变，新增 uncertaintyPolicy 声明假设未验证、未校正多重比较 / 可选停止；旧报告和门禁退出码不变。

[088 种子顺序与重复分布](changes/2026-11-01-088-seeded-order-repeat-distributions.md) 在版本 1 实验清单中增加可选 randomSeed。省略时保持固定顺序与旧指纹；声明时用 seeded-sha256-v1 对完整矩阵排序，sampleId 在排序前按原展开规则分配。预览、执行、报告和续跑共用同一身份 / 顺序生成器及元数据校验，种子随清单进入原计划摘要，续跑只保留原顺序中的剩余项。报告仍先校验矩阵数量，再重建完整排序位置；不提供总内存硬上限。

新报告版本 1 / 2 / 3 均增加 executionOrder 和 repeatDistributions。后者按用例 / 配置 / 复验来源分组，保留各轮新结论、缺失状态与复验 / 匹配条件，另外统计有效通过 / 失败和排除数量。固定顺序、随机顺序及跨批次历史都经过同一复验后才统计；浏览器只显示保存分布，旧报告不补算。未增加置信区间、显著性或总体效果推断；基线比较披露两侧执行顺序，但仍按用例 / 重复编号配对。

[085 基线回归比较](changes/2026-11-01-085-baseline-regression.md) 新增 regressionComparisonFormatVersion=1，使用原 report._load_report_inputs 核对普通实验或显式续跑链，再对选定配置逐样本 _recheck。以 caseEntryId / repeatIndex 的并集对齐；完整 case 除 configRef 外严格相同，允许变化的 configRef 字段须显式声明。计划未复核、共享原实验 / 执行身份、来源或实际路由不匹配均不能判为完整可比。输出 saved 与新结论、变化类别和缺失原因；0 无退化、1 有退化、2 不完整 / 错误，改善不抵消退化。默认仅 stdout，--output 排他新建 JSON，输入归档不写入。原报告版本 / 退出码、评测规则及调度不变，未接入浏览器。

[059](changes/2026-10-28-059-continuation-chains.md) 新增 experimentResumePlanFormatVersion=2 / experimentResumeResultFormatVersion=2 和 comparisonReportFormatVersion=3，原实验及首轮续跑格式保持兼容。连续计划保存所有批次预检、祖先归档 SHA-256、原矩阵分类和当前来源；执行在祖先锁内重算摘要，使用原批次续跑核心领取最新源并运行剩余项。批次续跑新增启动时的 batchBinding，锁保持到外层结果写入。链按 sourceResumeResult 迭代加载，最多 32 个结果，拒绝循环 / 重复身份；没有目录扫描、旧领取重置或未知任务重试。

离线报告共用静态归档加载和原 _recheck / 配对逻辑，版本 3 将每个原样本对应到其实际批次 / 证据根；祖先可保留 running，选定最新结果仍须终态。batchIds / batchResultPaths 和 resumeChain 保留所有来源，历史 / 本轮新增用量分开。浏览继续只读，新增链接沿原根目录规则解析，不调用 inspect 或执行器。

M5 的 `--browse` 以 `/api/catalog` 读取目录索引，以 `/api/document?id=...` 读取一个已保存 JSON / Markdown 或一页 JSONL。目录索引带 `browserFormatVersion: 1`，只是读取响应，没有新持久化结果格式；不会写入文件、刷新摘要或改变评测状态。浏览 API 不调用原 evaluate / inspect / runner，旧结果可过时，与 M4.2 的主动离线复验是两个入口。

[079 断言诊断](changes/2026-11-01-079-assertion-diagnostics.md) 只扩展浏览响应：evaluation 在关联轨迹可用时带 `assertionTrace`（id / runId / sessionId）；前端从内嵌 case 唯一匹配期望，保留原 actual 和结论。JSONL 的 document 请求可带 seq / runId / sessionId，服务按三者定位唯一行，返回 `focus` 与周边分页；范围检查、8 MiB 搜索上限及原行预览限制仍适用。返回页面前重核目标行身份和序号，无法匹配则明确失败；不提供跨读取快照或 inspect 保证。录制、评测与报告持久化格式不变。

浏览器同时接受比较报告版本 1 / 2；版本 2 按保存的 batchIds、executionOrigin、sourceBatchResult、reusedSummary / newlyExecutedSummary 及 groups.byExecutionOrigin 展示多个批次和历史 / 新增分区。显式 sourceResumeResult、resumeVerification.batchResumeResult 及两层续跑的来源路径沿用同一范围检查后成为关联链接；续跑结果仅作为关联文档，不新增列表类别或执行入口。普通报告布局与浏览响应版本不变，见 [记录 057](changes/2026-10-27-057-resume-report-browser.md)。

服务固定绑定 127.0.0.1，以启动时随机令牌、Host / Origin 检查及根目录解析限制访问，扫描不跟随符号目录 / junction。内容用文本节点呈现，默认排除独立 home / workspace 和私人目录。该方案复用现有 JSON 与原证据位置，无前端依赖和数据库；代价是没有实时一致快照、远程多用户访问或编辑 / 运行功能。容量、分页和已验证边界见 [结果浏览](result-browser.md)。

关联路径先进行不跟随链接的文本范围与禁用目录检查，再解析真实路径并复核，根外引用不先做文件系统路径解析。浏览局部 JSON 包装限制对象 / 数组容器最多 128 层并隔离解析递归错误；超深文档单独报错，轨迹行保留预览及后续正常行，不改变原证据有效性。目录响应的 `sources` 以临时 `unknown` 保留缺失样本来源，供混合来源筛选使用，不回写持久化文件。修复与验证见 [记录 021](changes/2026-10-21-021-m5-review-fixes.md)。

根目录预检同时登记显式配置的路径写法和对应真实根，兼容 Windows 短路径或目录别名；解析后的引用仍须落在相应真实根内。其他未配置前缀仍按原范围限制处理，不通过先解析外部位置来发现别名。云端差异与回归见 [记录 022](changes/2026-10-21-022-cloud-ci-path-aliases.md)。

```text
<outputDir>/<runId>/
  run.json
  <sha256(sessionId)>.jsonl
  <sha256(sessionId)>.status.json
```

M6.1 新 run.json 使用 `formatVersion: 2`、`runManifestFormatVersion: 1`、state 和 sessions，同时保留原 statusFormatVersion、maxPendingBytes、插件版本、运行 ID、启动时间与命名规则。M6.2 添加 maxEventBytes 配置元信息，旧运行缺少它仍可检查，不重写历史或推定旧上限。JSONL 的 `formatVersion: 1` 和状态版本 1 不变，`captureScope` 始终为 `live-events-only`。

运行清单替换使用与状态相同的同目录临时文件 / rename，但有独立串行队列。尚未开始的登记批次只共享 Promise 屏障，在实际开始时从内存成员表生成完整快照；写入期间加入的成员共用下一批屏障。这样不再为每个排队成员保留完整快照，仍保留首次观察顺序。各会话等待自己的登记成功才创建日志或状态；关闭先等待所有会话，再写最终成员集合。清单错误通过 onError(error, null) 上报，停止接受后续输入，检查点 / 关闭拒绝；已登记健康会话仍排空，最终清单可能仍为 recording 或缺失，不补造 sealed。修复及测量范围见 [记录 024](changes/2026-10-22-024-m6-1-registration-reliability.md)，这里没有 fsync、断电恢复或总内存硬上限保证。

inspect 新增 runManifest 摘要。版本 2 清单开放则运行 unverified，终态失败 / 应有文件缺失 / 未登记成员则 invalid；整体 complete 仍需片段、临时文件等所有检查通过。旧版本 1 保留原片段结果，单独标明会话覆盖未知，不能升级历史保证。旧 inspect 不认识版本 2，会拒绝它；浏览器已允许只读查看两个元信息版本。

每条 JSONL 为 `{ formatVersion: 1, runId, sessionId, event }`，event 保留序列化的原始内容。记录器要求序列化后的 `event.seq` 是严格递增非负安全整数；不排序、不去重、不解析工具参数，不校验业务事件 schema。未知事件类型仍可记录和检查，非零起点及序号缺口不代表自动补齐历史。

独立会话状态包含：

| 字段 | 含义 |
| --- | --- |
| `statusFormatVersion` | 当前为 1，独立于 JSONL 版本 |
| `runId`、`sessionId`、`traceFile`、`captureScope` | 运行和会话身份，检查器同时核对哈希文件名 |
| `state` | recording / sealed / failed |
| `receivedCount` | 尚未失败期间的接收尝试数，含触发序列化、序号或容量失败的那次；失败后拒绝的调用不再累计 |
| `acceptedCount` | 成功进入写入队列的条数 |
| `writtenCount`、`writtenBytes` | 追加成功的条数及 UTF-8 字节数，含每条末尾换行 |
| `firstSeq`、`lastSeq` | 成功写入的首尾序号，空前缀为 null |
| `sha256` | 成功写入的原始 JSONL 字节摘要；空前缀为空字节摘要 |
| `updatedAt`、`error` | 更新时间及第一次错误的 message / code；正常状态 error 为 null |

recording 的统计只保证状态保存时的检查点前缀，可能落后于 JSONL。sealed 必须 received = accepted = written > 0，并在离线重新核对后才可接受。failed 即使留下部分可解析内容，也不能被接受为完整。

## 队列、检查点与容量

各会话在 Map 中保存队尾 Promise、错误、计数、序号及增量哈希。首次观察建立状态任务，首条 JSONL 追加前必须完成 recording 状态写入。接收时先 JSON.stringify 整个包装并加换行，Buffer.byteLength 计量；超过 maxEventBytes（默认 1 MiB）即以 EVENT_BYTES_LIMIT 拒绝。通过后反解析同一字符串校验序号，再检查队列容量，最后分配 UTF-8 Buffer 固定观察时内容。自定义 toJSON 的实际输出参与计量且只调用一次。同步序列化仍消耗 CPU 与临时内存，过大的原始输入不能靠这个检查得到内存硬保护。

每次追加成功后更新写入统计和哈希。失败保存首次错误，后续该会话停止接收，已排队但尚未开始的写入被跳过；其他会话继续。队列捕获错误并尽力保存 failed 状态，检查点和关闭通过 AggregateError 报告。报告回调抛错不会替换原错误。

`maxPendingBytes` 是录制器级上限，默认 16 MiB。包括所有会话排队及正在追加的 Buffer；追加完成或跳过时在 finally 释放。两个上限相互独立，都必须是正安全整数，等于上限允许；同时超限先报单条错误，队列超限为 PENDING_BYTES_LIMIT。超限的那条不入队，受影响会话失败，不截断证据；已在进行的 append 仍可能完成，尚未开始的该会话事件跳过。没有阻塞宿主等待容量的背压接口，没有进程内存总量保证。计数、错误封存与运行清单规则保持不变；单条上限不是文件总长度、会话总量或离线 inspect 的限制。

flush 在调用时选定会话队尾插入状态写入任务，并捕获该检查点的 received / accepted 计数。状态任务在此前追加之后、此后追加之前执行，所以统计及哈希都属于同一个前缀。后续事件不属于此次等待范围；错误仍是会话级持续状态，检查点不是独立错误版本。flush 不封存，也不执行 fsync。

close 先禁止接收，然后为每个会话排队 sealed 更新；一个失败会话不妨碍其他会话封存，但整体关闭仍拒绝。重复 close 共享同一 Promise；关闭期间或之后的 flush 等待该关闭，不会把 sealed 状态重新写成 recording。

## 状态替换与宿主生命周期

状态更新先写同目录UUID临时文件，再rename到固定状态路径；仅在rename未成功时清理临时名，成功（含重试后成功）时临时名已不存在，不再发起unlink。只对rename的EPERM / EACCES / EBUSY使用同一临时文件有限重试：最多六次尝试，10 / 20 / 40 / 80 / 160 ms退避合计310 ms，不约束单次底层I/O耗时。临时文件写入、其他替换错误及JSONL append不重试。Windows本地测试覆盖多次替换与目录占用导致的真实失败，受控故障注入覆盖暂时恢复与持续失败，不把错误码解释为已定位的占用原因。此流程没有fsync，也不承诺所有文件系统的原子持久性。写入failed本身可能失败；残留recording、缺失或损坏状态都不能被视为完整。

2026 年 10 月 12 日真实卸载检查发现旧 `ctx.on("dispose")` 在 Cordis 4.0.4 没有执行关闭，旧测试只证明 flush 后内容一致。本批改用 `ctx.effect(() => () => recorder.close())` 显式注册所属 fiber 的清理，并验证卸载后 sealed 和 inspect 通过。普通函数 apply 还可能被该版本按构造函数执行，因此不能只依赖它返回的函数作为清理。

Cordis 卸载仍会捕获清理错误，fiber.dispose 完成不等于日志有效。宿主应先停止 Agent 事件，再卸载插件。2026 年 10 月 15 日已验证 headless 等待任务 idle / flush 后的启动器关闭；Web 由测试控制插件先 cancel、等待 idle / flush，再调用 appExit 走官方关闭。普通 Web 进程信号关闭、SDK 和桌面仍未验证。历史判断修正见 [修改记录 006](changes/2026-10-12-006-m2-2-recording-integrity.md)。

## M2.3 联调边界

准备目录为 `runs/live/<check-id>/`，`home` 包含独立 headless / web profile，`workspace` 是 README fixture 副本，`setup.json` 使用 `setupFormatVersion: 1`。安装通过匹配版本的实际 CLI `plugin add link:<项目目录> --offline --ignore-scripts`，使用独立 pnpm store。凭据配置只引用原 home 的凭据文件路径，不复制密钥，不导入原 profile 的模型配置。宿主默认路由为 `deepseek-official / deepseek-flash`。

每次启动保存 `<mode>/<launch-id>/result.json`，使用 `resultFormatVersion: 1`，包含 profile、CLI 版本、固定输入、子进程退出码与信号、干预事实、headless 协议检查和 inspect 结果。原有 run / JSONL / status 协议没有改变。stdout / stderr 与真实轨迹保存在同一启动目录下；Web stdout 可能含本地认证 URL，均不公开。

控制插件仅由专用 IPC 子进程加载，不加入分发 bundle。它按实际 `{ agent, frame }` 接口，在首个模型流 chunk 后通知父进程；取消调用 `agent.cancel({ kind: 'user' })`，强停由父进程终止自己创建的进程。Windows 的 child.kill 不作为正常 SIGINT 关闭使用；Web 的 `stop` 通过 IPC 请求停止 Agent 后 appExit。headless 有 120 秒超时，Web 正常关闭有 15 秒超时，超时强停不计为成功。

Python 固定检查器读取版本化联调报告定位明确目录，并重新调用 Node inspect，避免旧快照掩盖磁盘损坏。录制通过后核对用户输入、文件参数、callId 关联的实际工具结果、结果在答案之前、字段值和 turn/end；工具名来自事件。缺失文件要求真实 isError 和后续响应；取消检查 aborted/user；强停检查 SIGKILL 与非完整录制。它限定单会话与固定 fixture，不承担通用用例格式、批次调度或统计。M3.1 使用下述独立包，不修改该历史验证器。

## M6.4 合成检查与真实 Web 采集

新增入口将生命周期场景和任务成功分开：JavaScript 冻结 Web fixture，在独立目录启动合成子进程；子进程先 flush / close，再通知 runId、sessionId 和已写 afterSeq，父进程随后发送合成取消、允许 fixture 自然退出或对自己创建的子进程发送 SIGKILL。捕获 process.closed、exitCode、signal、forceStopped、intervention 与错误；超时兜底保留不同来源，不能冒充预期中断。

Python 读取每场景的独立 webLifecycleFormatVersion 1 清单，每次调用原 Node inspect 后核对单运行 / 单会话、状态、匹配输入与任务序号。正常任务复用现有断言；取消要求 afterSeq 之后 aborted/user，任务中断要求已有输入、尚无结束并保留可校验的 recording 前缀。缺文件、损坏、旧成功、进程事实缺失和 inspect 不可用均不通过。verification 使用独立版本 1，verified 表示合成场景符合规则，liveWebVerified 始终 false。

032 收紧中断门禁：run.json 的 formatVersion / statusFormatVersion / runManifestFormatVersion 必须分别为整数 2 / 1 / 1，会话检查点版本为整数 1。运行和会话均须为 recording / unverified，整体检查不得含清单开放之外的额外未确认原因，例如残留 .tmp。原 inspect 已校验状态检查点与对应原始字节前缀；Python 再比较状态的 writtenCount、writtenBytes、firstSeq、lastSeq、sha256 与 inspect 扫描到的完整前缀，要求非空且 lastSeq 等于 afterSeq。本阶段 fixture 在 flush 后停止追加事件，因此该相等条件核对操作前的已写边界；通用 inspect 仍允许有效检查点之后存在未确认尾部。Python 没有复制摘要计算，也没有更改录制器 / inspect 或数据格式。

该格式只接受 synthetic，不作为通用执行 evidence。033 新增的真实路径使用另一个 liveWebLifecycleFormatVersion=1 协议及独立验证入口，不能把 source 改标签后升级；原 run / JSONL / status、通用 runner / evaluate / report 和 M2.3 控制插件均不变。

真实路径先冻结用例、独立 home / Web profile / pnpm store；凭据仅引用已有文件。Web 工作区由 workspace-controller 的 documentsDirectory 部署配置绑定到 fixture，不能只依赖 CLI cwd。观察插件仅记录原生 session/event 的序号 / cwd / sourceKind / 路由、首个模型 chunk、SIGINT 和卸载，不 cancel、flush 或 appExit。监督器只计 source.kind=user 的实际任务输入，保留运行时上下文及技能目录消息的序号；服务就绪后捕获 ConPTY 实际 PID，等待 native onExit。

外部 CUA 提交一次任务并保存动作元信息和页面证据。取消在首个模型流后先读取磁盘检查点，再实际点击页面停止；正常任务结束后，监督器向自己的 ConPTY 写 Ctrl+C，经宿主原生 SIGINT 清理。Windows 此 CLI 的退出码为 130；不使用 child.kill('SIGINT') 或测试 IPC 模拟普通退出。中断直接 SIGKILL 精确的自有进程，本机 native 回报 exitCode=1、signal=null，requestedSignal 与实际退出字段分别保留。任务超时与退出超时有独立干预原因，不能充当正常场景。

Python 先验证 live 清单、观察区间 / PID、实际模型流和 CUA 动作，再重新 inspect、核对单会话任务及实际请求路由。共享任务门禁默认保留合成完整前缀策略；仅 live 路径允许有效未确认尾部，仍要求非空 status.lastSeq 覆盖 operation.afterSeq，并拒绝未知版本和额外不确定原因。正常 / 中断要求实际 cwd 与冻结 workspace 匹配；取消允许旧采集缺 cwd，但环境覆盖显式为未知，不声称 fixture 读取成功。后置门禁失败不能保留整体 passed，独立断言事实可保留。

033 的四次真实尝试保留首轮正常失败；追加正常任务、页面取消和处理中断分别符合规则，旧取消样本工作区未知。034 复用现有驱动和协议另追加一个取消任务，注册表 / 隔离配置 / 全部 25 条原生 cwd 匹配 fixture，实际 read 结果早于取消，完成同任务停止与原生 Ctrl+C 清理；新样本环境两项观测均为 true，旧样本仍未知。验证该覆盖时显式要求 workspaceMatch 和 workspaceObservationAvailable 均为 true，不能仅凭生命周期 verified。

累计五次任务保留所有旧证据，取消 / 中断任务仍 unevaluable。034 没有修改架构、采集格式或生产代码，只补真实样本与离线证据；其他平台 / 版本未验证。elapsedSeconds 是服务进程存活时间含页面等待，缺失 token / 费用保持 null。入口、字段和失败修正见 [Web 生命周期](web-lifecycle.md)、[记录 033](changes/2026-10-24-033-m6-4-live-web-validation.md) 和 [补验记录 034](changes/2026-10-24-034-m6-4-cancel-workspace-validation.md)。

[审查 035](changes/2026-10-24-035-m6-4-status-review.md) 的两项边界已由 [修复 036](changes/2026-10-24-036-m6-4-startup-cleanup-timeline.md) 处理：先拒绝旧输出 / 创建新日志，再启动 ConPTY 并立即注册 onExit；初始化、输出、观察和状态 I/O 的可捕获错误唤醒监督，finally 在保存终态前回收仍存活的自有进程。初始 PID 0 只等待，不发 kill；最多十秒等待有效 PID 与原生退出，未确认时保留 closed=false 和清理错误，不保证失败报告必能落盘。无模型测试可注入终端创建函数并启动真实 Node 子进程，CLI 默认仍用原生 ConPTY，另有原生 fixture 复验；不是模型任务。

普通退出校验 turn/end ≤ console-ctrl-c 操作 ≤ SIGINT ≤ 唯一卸载；取消操作仍是取消前检查点，保留首流 / 标记 / 点击 / 结束的原顺序，再接 SIGINT / 唯一卸载。所有时间允许相等。协议版本、录制器、inspect 与原始样本不变，历史成功 / 失败和旧取消工作区未知继续保留。

[038](changes/2026-10-24-038-m6-4-ci-capture-path-normalization.md) 修复共享任务门禁的父目录表示：verify_recorded_task 自身先 Path(directory).resolve()，再将解析后的 runDir 与同样解析的采集根比较，不依赖外层入口预先处理。合法 junction / 非规范化父路径可用，真实 traces 别名逃逸仍在 inspect 前拒绝；strict / live-tail、状态版本和检查点门禁不变。036 / 038 已随 `4b97120` 推送并通过新云端验收，原失败记录保留，见 [039](changes/2026-10-24-039-m6-4-push-cloud-ci-acceptance.md)。

## M3.1 用例与离线断言

`python -m dsh_eval --case <case.json> --evidence <evidence.json> [--output <新文件>]` 使用 Python 标准库。只在仓库根目录运行，不改变 main.py 或 npm 插件分发内容。M3.1 引入 caseFormatVersion / evidenceFormatVersion / evaluationFormatVersion，当时均为 1。当前用例、证据与结果兼容 1 / 2，扩展见下节和[评测格式](evaluation-format.md)。

```text
版本化用例 + 证据清单
  → 校验输入 / 环境 / 配置 / 预算 / 断言及 caseRunId
  → 调用既有 Node inspect，核对 JSON 与退出码
  → 非 complete：保留录制原因，断言 not_run
  → complete：复核 runId / 单会话 sessionId / 插件版本，读取稳定片段
  → 比较执行声明与结束 / 退出事实；非 completed 不判断普通任务成败
  → 唯一用户输入与结束、最终答案，callId → toolCallId 关联
  → 按配置核对环境快照、预算和工单历史
  → final_text / tool_result / turn_end / tool_forbidden / tool_call_count / environment_files / ticket_recovery
  → 按 required / diagnostic 角色汇总
  → 保留三维状态、逐条证据及 passed / failed / unevaluable
```

caseRunId 是一次用例执行的 UUID，与插件 runId 分开，复验沿用；首版一个用例一个新主会话，拒绝额外会话、多轮任务、恢复 / fork / 子 Agent 范围。任务内序号缺口、已知事件结构错误、孤立 / 重复 / 倒序结果或缺乏必要证据时，保守报告无法评测。未知事件保留并跳过；不改变 Node inspect 允许非零序号与缺口的规则。

工具结果断言按用例声明匹配实际名称和参数键，不猜测工具或路径。需要调用先于关联结果、结果先于最终答案；明确值不符为 failed，缺关联证明为 insufficient_evidence。预期 isError 可以通过工具结果断言，不能直接作为宿主运行错误。只有执行 completed、录制 complete 且证据充分才判断任务 passed / failed。

[082 行为约束](changes/2026-11-01-082-behavior-assertions.md) 在同一 task_view 后按工具名和可选参数筛选所有调用，包括最终答案之后、turn/end 之前的调用；forbidden 要求零次，call_count 按含端点的 min / max 判定。失败 / 未返回调用仍计数，actual 保存次数，evidence 保存调用及可用结果序号。共用类型敏感的参数匹配，不改变 tool_result 的存在性与 before-answer 关系；损坏或不完整证据仍不执行普通断言。只扩展支持的断言类型，不改变结果版本或运行时工具执行策略。

清单记录配置、预算实施和执行干预事实，离线模块只能核对声明与已有证据；provider / model / profile、超时 / 进程错误由后续适配器负责采集。环境文件与预算本批只校验和保留，未执行。source=synthetic 的两组公开样例经过实际录制器与检查器，但不代表真实工具 / 模型或顺序批次已执行。Python 不复制录制摘要算法，也不读取旧检查快照代替本次 inspect；输出用例快照与明确关联路径，缺失指标不填零。

独立版本格式先由 Python 校验器落实，避免为当前离线范围增加 schema 依赖。后续驱动需要扩展字段时使用显式版本或更新兼容约定；本批不预建实时工具协议。文件输出以新建模式写入，保留历史结果；尚未实现结果文件原子发布或在线一致快照。

## M3.2 真实单用例与进程边界

`--run` 使用新 caseRunId 子目录，保存用例快照，Python 实际写入初始文件后调用 `case-host.js prepare`。后者按已验证 CLI 的离线 link 安装方式创建独立 headless home / store，设置 read-only workspace、凭据路径引用、请求的默认路由和禁用额外标题请求；不会复制密钥、修改原 profile 或安装未知版本。

Python 的准备期限为 150 秒。`case-host.js run` 使用 Node fork + IPC 启动实际 CLI，Python 通过单独 JSONL 控制流实施任务墙钟预算和取消；任务预算从适配进程创建后开始，包括宿主启动，准备与清理另计。控制插件复用 M2.3 的 agent.cancel / idle / flush / appExit 路径；独立观察 actual selection 和 request/header，不将请求配置直接当作实际模型调用事实。

```text
Python：校验用例 → UUID 目录 / case 快照 / workspace
  → Node prepare：实际 CLI 安装新 headless profile（独立准备期限）
  → Node run → 专用 Harness 子进程（任务墙钟预算）
       IPC：实际选择 / 请求路由 / 首 chunk → Python 监督器
       控制：cancel / timeout → Agent 停止 / idle / flush / 正常退出
       超清理期限：尝试强停自己创建的进程 / 进程树
  → 保存实际退出 / 清理观察及版本 2 evidence
  → fresh Node inspect → 路由与任务断言 → evaluation.json
```

Node 清理请求 10 秒后尝试终止专用 CLI；Python 15 秒后尝试终止仍在运行的自有适配进程树，Windows 按确切 PID 使用 taskkill /T /F，权限失败不能宣称清理成功。Python 异常细节只写私有 runtime.json，公开 JSON 原因引用相应文件。实测正常 / 路由错误 / 超时 / 流后取消的专用 CLI 均已退出；进程树兜底用无模型的真实子进程测试验证，未对任意外部工具树或其他平台作保证。

启动失败时 recorder / session / 路由可能尚不存在，故新增 evidenceFormatVersion / evaluationFormatVersion 2：保留 caseFormatVersion 1，允许实际 runId / sessionId / runDir / configuration 为 null，可选 runtimeReport；原版本 1 继续严格兼容。结果只保留已经观察到的实际身份。版本 2 正常任务重新核对日志全部 request/header 路由与清单配置，缺少或冲突无法评测。raw run / JSONL / status 版本不变。

host-result.json 为 adapterFormatVersion 1，保存 CLI 版本、实际选择 / 路由、流通知、PID、退出码 / 信号、干预和关闭事实；runtime.json 为 runtimeFormatVersion 1，保存 Python 阶段、监督器和异常。文件随执行私有保存，不作为签名或完整历史。模型端实现不由本地 provider / model 字段独立证明。详细命令和预算边界见 [单用例运行](single-case-runner.md)。

## 离线检查

检查器只读显式指定的目录，发现 JSONL 与 status 文件的并集，不读取“最新运行”。流式读取日志，按换行分隔 Buffer，对原始字节计算 SHA-256，再严格解码 UTF-8、解析包装身份和序号。只保留当前行、摘要、计数及最多 100 项缺口详情；完整缺口数量仍报告。单行很大时仍需保留该行，未实现单行大小限制。

sealed 比较整个文件的计数、字节、首尾序号和摘要。recording / failed 校验已持久化的前缀检查点，后续完整追加不会被当成摘要错误；开放状态仍不接受为完整。空日志、残缺末行、非法 JSON / UTF-8、非法序号、身份或摘要不一致给出损坏原因。旧日志缺状态、不支持状态版本、无片段或访问错误保持未验证。

| 退出码 | 含义 |
| --- | --- |
| 0 | 找到的片段全部 sealed，结构和摘要一致，运行元信息支持当前状态版本 |
| 1 | 任一片段 failed 或明确损坏 |
| 2 | 仍开放、缺状态、未知版本、没有片段或无法确认；参数错误也返回 2 |

检查对象应停止写入或使用稳定副本；不提供与在线写入并发的一致快照。SHA-256 不是签名，无法检测日志和摘要一起重写；缺少运行级清单，整对会话文件被删除也无法检测。complete 不是任务 passed，也不代表整个会话历史完整。

## 选择与验证边界

使用 JavaScript ES Module 直接接入 Cordis，无新增运行时依赖。JSONL 和独立 status 避免把内部状态混入 Harness 事件；保留旧数据可读性，但旧日志不自动获得封存资格。Promise 队列保留原顺序，容量限制减少待写文本无限增长风险，尚无轮转、会话淘汰、数据库或跨进程修复。原有 main.py 保持不变。

2026 年 10 月 14 日，后续采用 JavaScript 接入与录制、Python 评测与分析的分工：

| 部分 | 语言与当前状态 |
| --- | --- |
| Harness/Cordis 插件、会话监听、写入队列、状态封存、宿主清理 | 已实现，继续使用 JavaScript |
| M2.2 inspect 及宿主组件检查 | 已实现，继续使用 JavaScript；后续 Python 可调用现有 Node 检查入口 |
| 用例加载、通用离线任务断言 | M3.1 已使用 Python 实现，合成正反例验证通过；M2.3 固定检查仍保留 |
| 单用例真实驱动与预算 / 退出事实 | M3.2 已使用 Python 调度和 JavaScript 宿主适配；受控文件任务与异常分别通过 |
| 状态化工具环境核心逻辑、批次调度 | M3.3 Python 核心及 JavaScript 实时注册桥接、M3.4 Python 顺序批次均已实现 |
| 重复试验与指标聚合 | M4.1 已由 Python 实现，复用原 batch；缺失指标保持缺失 |
| 配置比较与报告 | M4.2 已由 Python 实现，核对冻结任务、样本关联、实际路由 / 来源和共同指标覆盖 |

跨语言离线边界复用现有版本化 run.json、JSONL、status 和 inspect 的 JSON 报告及退出码。M3.1 Python 先调用现有 Node 检查入口，仅在录制检查通过后执行任务断言；录制失败或无法确认与任务断言失败分别报告。Node 进程不可用、检查超时和协议不一致映射为录制 unverified。

状态化工具环境需要向运行中的 Agent 返回结果，不能仅靠离线日志完成。若核心用 Python 实现，必须补充并验证请求、响应、错误与生命周期接口；M3.3 已实现版本 1 请求 / 响应，Python 与 Node 适配器通过 JSONL，适配器与专用 Harness 子进程通过 IPC。已有 main.py 是示例文件，保持不变。2026 年 10 月 14 日的语言决策见 [修改记录 007](changes/2026-10-14-007-python-evaluation-plan.md)；10 月 15 日增加 M2.3 固定证据检查，10 月 16 日完成 M3.1 离线用例断言。

分批设计见 [M3 与后续计划](plans/m3-regression-evaluation.md) 及 [M6 方案](plans/m6-reliability-validation.md)。M3.1 / M3.2 已区分三维状态并建立真实单用例闭环；M3.3 已实现状态化环境与实时工具桥接，M3.4 已补批次隔离，M4 已实现重复试验与离线配置报告，M5 已完成只读浏览及原 Windows 无模型 CI 验收。M6.1 至 M6.4 已完成当前本地范围，`103c090` 包含 M6.4 的合成检查、真实 Web 采集与取消工作区补验；[065](changes/2026-10-29-065-live-two-config-comparison.md) 另完成两用例 / 两配置 / 两轮真实比较，[072](changes/2026-11-01-072-full-core-two-config-comparison.md) 已完成完整十用例 / 两配置 / 两轮四十项比较。更多重复、任务多样性及其他渠道扩展仍按需确定，不由少量固定样本推断总体配置优劣。

组件版本固定为 dsh-session `0.2.0-rc.2` / Cordis `4.0.4`；FiberState 是 const enum，检查脚本使用有来源注释的本地常量。插件 stdout 保持协议通道，诊断走 stderr。039 的修复提交云端实际通过 202 Python / 85 Node / 41 JS 语法、compileall 和合成 demo；038 的本地 202 Python 及 036 / 033 / 034 各批结果单独保留。真实组件、模型和子进程检查范围见 [进度](progress.md)，少量验收样本不构成模型表现或性能改善结论。

## M3.3 实时状态化工具边界

`environment.py` 按用例保存虚拟文件与失败计数或工单与创建记录，`runner.supervise` 在进程运行期间处理请求。`case-control.js` 通过共享 `tool-bridge.js` 注册启用的工具。文件环境默认 `eval_read` / `eval_list`，支持显式启用写入、删除、编辑和重命名。工单环境要求创建、按键查询和列举三个工具，独立于文件工具集。

共享桥接负责请求等待、取消和卸载清理。工具期限由 Python 实施，生产桥接看门狗为该工具期限加 1000 ms。`case-host.js` 只转发桥接数据，基础设施错误触发专用宿主关闭。协议身份、重复请求和提交后取消语义见[状态化工具与桥接](stateful-tools.md)。合成工单演示使用脚本适配器。独立的[本机组件检查](ticket-recovery.md#工具注册与进程通信的验证范围)已通过真实 Tools 注册和工具体调用，覆盖 case-host、fork IPC 和 Python 环境，未启动正式 CLI 或调用模型。

## M3.3 审查修复：管道写入与超时监督

Python `supervise` 使用专用写线程串行输出工具响应和控制帧，监督主循环只入队，继续观察退出、取消和任务期限；stdin 的关闭也由写线程负责，避免主循环被同一 TextIO 锁阻塞。写入错误经内部事件回传并归为运行错误；已经触发的 timeout / cancel 不被后续管道错误覆盖。干预后尚未开始写入的工具响应会跳过，已经提交的环境状态仍不回滚。

若整条响应正在写入时管道堵塞，控制命令不能插入半条 JSONL，可能无法正常送达；监督器仍会在原清理期限后尝试终止自有进程树，随后等待 I/O 线程退出，报告 stdinWriterStopped。未结束的线程会记录清理错误；没有把任务预算改成总退出硬上限，权限拒绝仍按实际失败记录。

版本 2 用例允许空 arguments 匹配任意参数，结合工具名和结果内容检查发现行为；版本 1 保持非空约束。根目录 / docs 两条合成恢复路径均经过原有记录器及 fresh inspect，真实宿主桥接也已复验；本批未新增模型调用。详见 [修复记录 014](changes/2026-10-18-014-m3-3-review-fixes.md)。

## M3.4 批次边界

[069 输出路径预检](changes/2026-11-01-069-execution-output-path-preflight.md) 使用 output_paths.py 共用五种执行布局的 Windows 安装目录长度检查。普通单用例、批次及实验在输入 / 配置校验后、新身份与输出之前调用；实验仍先检查任务数上限与预期指纹。续跑保留原包装入口，在源复核之后、新身份 / 输出 / 领取之前调用同一检查。按绝对解析路径的 UTF-16 单元预留一至四层 UUID 及 operation-XXXXXX，达到 248 单元即拒绝。它是已知普通宿主目录限制的前置拒绝，不是扩展路径或归档迁移支持；输入、结果、指纹和录制格式不变。

[067 已观测 token 调度停止](changes/2026-10-31-067-observed-token-scheduling-stop.md) 在同一批次边界增加 stop_after_tokens。调度器只统计本轮已结束尝试的有效整数 totalTokens，在完成检查点后、下一身份分配前判断缺失 / 溢出或达到阈值；原失败策略、清理和中断原因优先。批次及所有外层结果以可选 stopAfterTokens / tokenUsage 保存阈值、已观测 / 缺失样本数与已观测总和；格式版本不变。续跑只传递本次显式控制，新批次重新累计，不从祖先结果继承阈值或把复用用量计入本轮。预览 / 输入指纹和报告原分母不变，不在任务内截断调用，也不形成 token / 费用硬限额。

[063 任务边界停止](changes/2026-10-29-063-scheduler-boundary-stop.md) 增加 run_batch / run_experiment / resume_batch / resume_experiment 的可选 stop_after，贯通连续续跑。batch 在单项结果及清理检查、完成 checkpoint 之后且下一身份分配之前比较本轮计数；优先处理失败策略、清理不明、用户中断及 runner 错误。剩余项保持空身份，原矩阵、锁持有范围和领取协议不改。新结果可选 stopAfter，批次 stopReason=stop_after 经实验 / 续跑外层透传；结果版本保持兼容。它是独立运行控制，不进入原清单 / 预览 / 指纹，不限制任务内模型调用或费用。

batch.py 在调用模型前校验并保存全部输入，逐项分配 caseRunId，调用原 run_case 后核对保存结果、batchId / caseId / caseRunId，记录配置和证据路径。runner 补批次身份透传、准备进程是否退出、执行适配器启动和人工中断事实，原录制协议不变。每项完成进程与写线程清理后才进入下一项；不能确认时停止，即使 failurePolicy=continue。

2026 年 10 月 19 日修复未创建适配器时的误停：runtime.adapterProcessStarted 明确为 false 时，运行错误按批次策略处理；Popen 成功后为 true，创建过程尚未确认时为 null。缺失或未知值继续走原清理事实检查，不把空 supervisor 当成未启动。人工中断优先停止整批，既有实际身份缺失仍保持 null；格式兼容与回归依据见 [修复记录 016](changes/2026-10-19-016-m3-4-launch-failure-policy.md)。

batch-result.json 是本批唯一活动进度快照，以同目录临时 JSON + replace 更新；已有单项结果不覆写。每个新批次使用新 UUID 目录，冻结后的 batch.json 可重新执行新任务，不是重放或恢复。普通失败 / 无法评测、调度中断 / 异常和 skipped 分开；其精确定义、字段和退出码见 [批次运行](batch-runner.md)。没有并发批次调度、崩溃续跑或性能 / 成本统计。

## M4.1 实验与指标边界

M6.3 固定评测集直接复用下述实验 / 批次 / 单用例链路，不新增调度器或格式编号。10 个版本 2 用例使用 Python 虚拟文件和既有 eval_read / eval_list 桥接；独立参考轨迹的无模型测试与实际模型执行证据分层保存。验收范围见 [固定评测集](core-evaluation.md)。

审查修复 028 为两个用例版本增加可选工具结果约束。formats 校验 after 只引用前面工具结果断言，避免循环与含糊的依赖；evaluate 的 check_assertions 按声明顺序求值，选择最早完成的合格结果，要求后继 callSeq 大于先行 resultSeq。不同路径可保持交错；textEquals 则按文本块拼接结果精确比较，空白不被当作空文件。JavaScript 录制 / inspect 和环境核心不变，不从声明顺序推定实际执行顺序。历史 report 继续读取原冻结断言，当前更严格的断言对历史录制另行离线检查；旧快照不改写。协议和分类见 [评测格式](evaluation-format.md) 与 [记录 028](changes/2026-10-24-028-m6-3-assertion-constraints.md)。

`experiment.py` 严格加载版本 1 清单，校验全部用例与配置组合，冻结原输入，再按重复 / 用例 / 配置顺序生成标准 batch；没有另写一套调度和清理逻辑。sampleId 对应 batch entryId，以 caseEntryId + configurationId + repeatIndex 表示计划位置，再关联实际 caseRunId / runId / sessionId。configuration 保留真实观察，requestedConfiguration 和匹配分布另列。结束后核对样本关联并生成总表及分组 JSON，不提供配置优劣判断。

[040](changes/2026-10-24-040-experiment-plan-preview.md) 将原加载 / 全组合预检与样本展开提取为共用函数。`--experiment … --plan` 在生成执行 UUID / 目录之前返回独立 experimentPlanFormatVersion=1 JSON；--run 继续使用相同加载和展开逻辑后冻结输入，原输入 / 结果 / evidence / 录制格式不变。计划包含数量、顺序、请求配置、用例 budget 及原始 recorderOverrides，不生成 outcome 或实际运行身份；未来执行的 modelCalls / totalTokens / cost 保留 null。预览不探测宿主 / 凭据 / 网络、不调用 inspect，也不承诺未来实际路由或任务结果。源文件未锁定，下一次执行仍重读；录制默认值仍由 Node 解析，Python 不复制另一份默认配置。

[041](changes/2026-10-25-041-experiment-sample-limit.md) 在共用加载入口增加可选 max_samples：先校验正整数参数与清单，再以 cases × configurations × repetitions 检查任务数，超限在用例读取、组合校验、矩阵展开、UUID 和目录创建之前拒绝。允许范围内继续全部原预检与执行流程，CLI 仅接受 --experiment 的 --plan / --run。默认 None 保持旧行为，新计划 / 实验结果新增 maxSamples（省略参数为 null）；旧版本 1 结果没有此字段仍可读取。该参数不进入 experiment.json，也不传给单用例宿主，不改变录制、证据或批次协议；它约束本次计划规模，不能充当模型请求数或费用限制。

[042](changes/2026-10-25-042-experiment-plan-fingerprint.md) 增加共用 _plan_fingerprint：版本 1 载荷包含完整已校验 manifest、按条目加载的原始 cases、order 和 maxSamples，使用排序键、紧凑且保留非 ASCII 字符的 JSON UTF-8 SHA-256。预览与运行保存 planFingerprint={version,sha256}，运行可用 expected_plan_sha256 在 UUID / 目录 / 展开之前比对，之后冻结同一组内存输入。结果另保存 expectedPlanSha256，原输入及批次 / 证据 / 录制格式不变，旧结果无需新字段。默认不启用比对，CLI 参数仅用于实验 --run；不匹配是启动前错误，不伪造任务结果。绝对来源路径和 JSON 书写形式不参与摘要，清单相对 casePath、原始声明和数组顺序参与；宿主 / 凭据 / 代码 / 运行控制不在摘要内，多文件读取也没有事务锁。它与离线报告按非 configRef 用例内容计算的 taskFingerprint 用途和载荷不同，不可互换。

[043](changes/2026-10-25-043-plan-snapshot-report-verification.md) 将同一版本 1 载荷保存为 plan-input.json，结果新增 planInputPath；_plan_input 与 _plan_fingerprint 共享定义，摘要算法不变。report 在样本复验前核对原始清单（只允许 casePath 的冻结重写）、完整原始用例与冻结输入对应关系，再核对摘要 / 上限 / 可选预期值。新 JSON / Markdown 显示 planVerification，未声明快照的旧结果 unverified，已声明快照丢失 / 冲突则先于 inspect 和报告输出拒绝。路径使用原包含关系守卫，报告不依赖原来源路径；这个计划状态不覆盖执行 / 录制 / 断言或样本复验结论。

`metrics.py` 在 evaluate 重新 inspect 和核对身份后，从连续闭合任务片段提取已结算 assistant/message / assistant/attempt 和 tool/call 数量；request/header 是配置段事件，不能用作调用次数。step/start 可以早于 user/message，不能把生命周期开放事件当作任务输出越界。usage 逐字段检查覆盖，失败尝试或任一步缺失则 token 保持 null，不由 input / output 补造 total。任务失败与取消不抹掉合法观测；指标缺失不改变三维结论。

同日审查修复为指标单值和求和增加有限范围检查，超大数值视为缺失，不将有效整数转成浮点数。token 某字段的单值或总和超范围仅使该字段缺失；实验汇总溢出时保留观测 / 缺失数量，总和与均值为 null，并给出可选 reason。该处理在指标层完成，不使异常 runtime 计时中断任务，也不输出 Infinity / NaN。详见 [修复记录 018](changes/2026-10-21-018-m4-1-metric-overflow.md)。

runner 在保存 case 快照后启动单调时钟，到保存 runtime 前记 elapsedSeconds，包含准备 / 执行 / 清理，排除离线 inspect 与断言。runtime 身份不符或无字段时计时缺失。新 metrics、批次行 source / metrics、runtime.elapsedSeconds 都是原版本可选扩展；recording / evidence 协议不变。实验初始计划与终态使用独立临时文件 replace，批次执行中仍查看原 batch 检查点，没有 fsync 或 resume。

统计明确 planned / attempted / finished / skipped / errors、三维分类以及可评测通过比例、全尝试通过比例和可评测覆盖。指标总和与均值只计算已观测子集并公开 missingSamples；费用恒为 null。完整字段与验证限制见 [重复试验](experiments.md) 和 [记录 017](changes/2026-10-21-017-m4-1-repeated-experiments.md)。

## M4.2 离线报告边界

`report.py` 只读一个已结束实验，从传入结果旁定位冻结清单及批次，不信任旧绝对目录。核对计划展开、样本数、批次关联和执行 / 录制身份唯一性，路径保持在实验 / 批次目录内。每项以原用例加实验配置构造完整期望输入，比较批次及执行快照，覆盖任务、环境声明、预算、断言和版本；除 configRef 外规范 JSON 的 SHA-256 作为 taskFingerprint，不能代替签名或证明实际环境创建过程。

[045](changes/2026-10-25-045-plan-review-fixes.md) 将数量检查前移：直接乘法计算计划总数，先比较保存的样本 / 批次项数，再用惰性位置迭代器核对顺序，避免损坏重复次数在校验前引发大矩阵分配。原分母、逐项关联、摘要与结果格式不变，旧格式同样执行这一数量门禁。

逐项核对 evidence 身份、来源、实际配置及路径，复用原 evaluate 的 fresh inspect / 三维断言与指标采集。Windows 原生证据路径兼容后再核对；新报告各自保存复验结果，原实验和旧评测不覆写。旧 summary / 样本字段只作为 savedSummary / saved 留存，changedFields 解释新旧结果差异。样本快照或证据冲突降为 rejected / unevaluable 并留在原计划分母；全局计划 / 关联冲突拒绝整份输入。

configurationMatch 还独立检查实际请求头，不仅比较选择声明。完整关联录制中的全部 provider / model 与请求配置一致且 evidence 全 configRef 匹配才 matched；其他为 mismatched / unknown。source=live / synthetic 仍是声明，并非签名。组汇总公开全部计划、匹配子集、来源、三维分类和三个分母，不能把请求分组直接当作模型成绩。

比较按用例、配置对和来源分开，以同 repeatIndex 的双方 verified / matched 样本配对；指标进一步使用两侧都有值的共同子集。报告右减左的比例差、观测均值差及单对范围，同时列原计划对数、排除与缺失。沿用 metrics 的溢出 reason，均值不可表示时差值同样缺失。没有随机化、置信区间、显著性或自动赢家；单配置或同 configRef 别名不构造模型优劣。

新 `comparisonReportFormatVersion=1` 与原 experiment / evidence / evaluation 格式独立；报告命令不调用模型，成功退出码表示生成报告，样本任务分类另看。结果写入新 UUID 目录，可能在磁盘错误时留下不完整目录，没有原子发布、fsync 或在线一致快照。字段、参数和限制见 [配置报告](configuration-reports.md) 与 [记录 019](changes/2026-10-21-019-m4-2-configuration-reports.md)。
