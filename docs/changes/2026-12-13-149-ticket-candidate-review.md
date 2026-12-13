# 修改记录 149 工单恢复与候选回归用例联合复查

2026 年 12 月 13 日，Asia/Shanghai。类型为修复、测试与文档，插件版本 0.1.2。开发基线为 `92538e784a7dc93f7e865f5068c2d8fc691ed7e6`。本记录覆盖提交前的本地验证。[147](2026-12-13-147-ticket-recovery.md) 和 [148](2026-12-13-148-regression-candidates.md) 保留各自修正前的验证范围。

## 问题与目标

从工具接纳请求到导出回归候选，三个环节都要能确认发生了什么。异常请求 ID 可能在提交后才妨碍保存收据。与工具截止时间冲突的记录可能被判为正确恢复。仅提取回答错误时，缺失的状态证明也可能被忽略。复查围绕这些会改变副作用、判分或候选资格的问题展开。

## 文件与关键修复

| 范围 | 文件 | 复现与处理 |
| --- | --- | --- |
| A 受控环境 | [environment.py](../../dsh_eval/environment.py)、[formats.py](../../dsh_eval/formats.py)、[环境测试](../../test/test_ticket_environment.py) | 含未配对代理项的请求 ID 原可在创建工单后导致快照摘要编码失败。现在会话与请求 ID 在接纳前须是非空白 Unicode，取消也须先绑定会话。非法请求不占预算 |
| A 桥接与策略 | [工具桥接](../../scripts/lib/tool-bridge.js)、[合成适配器](../../scripts/fixtures/mutation-adapter.js)、[工单策略](../../scripts/fixtures/ticket-policy.js)、[桥接测试](../../test/ticket-bridge.test.js)、[进程测试](../../test/test_tool_budget_runner.py) | 合成适配器曾接受错误任务、会话或版本的响应。现在复用正式桥接的响应校验，再核对请求 ID。列举结果中任一工单的标题含未配对代理项或只有 Python 认定的空白时，停止决策，避免把无效列举作为缺失证明 |
| B 离线判分 | [ticket_recovery.py](../../dsh_eval/ticket_recovery.py)、[恢复测试](../../test/test_ticket_recovery.py) | 修正前可把延迟改至期限并重算摘要，仍凭不可能出现的创建或查询结果通过。现在按工具分别消费延迟序列，按单项覆盖、全局设置、默认值取有效期限。达到期限时先过期，不能产生创建收据或正常查询返回 |
| C 候选准入 | [candidate_source.py](../../dsh_eval/candidate_source.py)、[来源测试](../../test/test_candidate_source.py) | 没有次数上限、仅检查文本的状态化任务，曾在中断、退出码 9、无请求或缺少快照绑定时仍能导出。现要求绑定快照，复用执行分类，并检查宿主、监督器、结束协议与请求路由。保留非状态化旧归档兼容性 |

## 取舍

- 已提交的工单不会因响应身份错误而撤销。此时执行异常，后续查询不会启动，任务保持不可评。按业务键去重、重送和次数预算的原有语义保持不变。
- 延迟小于期限只说明操作有机会按时执行。调度仍可能迟到，不能凭延迟配置推断查询一定成功。注入的回执丢失要求创建确实执行过。
- 候选沿用原始断言。对状态化任务额外核对实际运行，即使最终候选只保留一条文本规则。未加严旧的普通文件用例格式，未自动收录任何候选。

## 本地验证

Windows，Python 3.12.0，Node.js 24.14.0。合成策略、真实本地进程和已安装的宿主组件分别检查。所有验证均未新增模型调用。

| 命令或操作 | 核对结果 |
| --- | --- |
| `npm.cmd run check`、`npm.cmd test` | 53 个 JavaScript 文件语法通过，191 项 Node 测试通过，8.635 秒，零失败、取消或跳过 |
| `npm.cmd run test:python`、`python -m compileall -q dsh_eval scripts test` | 完整 Python 回归 777 项通过，531.984 秒，无跳过。编译检查通过。197 份非 Markdown 文件的原始字节摘要与回归开始时相同 |
| 公开文件与链接检查 | 42 份变更文件中有 15 份 Markdown，807 个相对链接和锚点均可解析。`git diff --check` 和新增文件行尾空白检查通过。运行记录与本地辅助资料均未跟踪 |
| 定向复验 | 工单环境 9 项，受控预算进程 13 项，工单评分 13 项，演示 4 项，既有评测 47 项，候选 28 项，桥接 15 项和浏览器 DOM 74 项通过。定向结果与完整套件有重叠 |
| Windows 短路径复验 | 用 `GetShortPathNameW` 取得与原路径不同、指向同一临时目录的 8.3 别名，在子进程设置 `TMP`、`TEMP` 和 `TMPDIR`，核对实际使用的临时根。对 `test_candidate*.py`、`test_ticket*.py`、`test_recovery_demo.py`、`test_tool_budget_runner.py` 执行 unittest discovery，67 项通过，33.140 秒，无跳过 |
| 仓库外 Windows 换行复验 | 从待交付工作区复制 390 份公开文件到新临时目录，将 Python、JS、JSON、Markdown、YML 文本统一为 CRLF。清除模块搜索覆盖，并确认 Python 导入副本代码。同组 67 项测试通过，33.297 秒。工单演示、盲重试候选导出和只读核对均退出 0。该副本生成于补记验证结果之前 |
| 五种错误桥接响应 | 会话、任务、版本、错误标记类型、文本类型逐一改变，均为 `runtime_error` 和 `unevaluable`，只接纳一次创建，保留已提交的一张工单，环境快照未标记完成 |
| 合成归档副本的八组跨环节反例 | 调整首次创建、重试、按键查询、列举的期限及延迟并重新绑定摘要，四组均不可评，导出返回 `not_eligible`。另将状态化任务改为监督器中断、宿主退出 9、无请求、移除快照绑定，四组均返回 `invalid_source`。八次均退出 2，未产生候选，来源字节未变 |
| `npm.cmd run demo:recovery` 和五个合成文件任务 | 工单五条正确路径和五条反例均符合预期。文件任务覆盖多个独立根因、仅诊断失败、缺少前置证据、预算中断和状态错误 |
| 仓库外运行文件副本复验候选 | 十五个任务中七个可导出并在搬迁后复验和重新生成，两个产物均逐字节相同。七次单案评分退出 1，规则比较退出 0。另八个任务无法导出。175 份来源文件摘要保持一致 |
| 候选区分力与输出竞争 | 五个工单候选各对两条相同任务的正确轨迹复评，十次通过。相同规则的不同失败来源不能交叉冒用复核清单。两个进程同时写入同一新目录，分别退出 0 和 2，产物与单次结果一致 |
| `npm.cmd run smoke:host`、`npm.cmd run check:output`、`npm.cmd run check:web-lifecycle` | 真实 SessionStore 与 Cordis 接入 6 条事件。正常、写入错误、突然退出、事件上限四条输出路径符合预期。合成页面取消、正常退出、进程中断各通过独立检查 |
| 独立本机组件复验 | 沿用 147 的独立 Context、真实 Tools、case-host、fork IPC 和 Python 环境。正常路径及两种故障与两种查询的组合各留一张工单，接纳 4、3、3、2、2 次。15 次缺参在进入桥接前拒绝，子进程及管道线程均已停止 |
| `npm.cmd run demo:eval`、`npm.cmd run demo:workflow -- --generate-only`、`npm.cmd run demo:regression`、`npm.cmd run check:delivery` | 均退出 0。门禁三个样例各自返回 0、1、2。交付检查核对 128 份比较源文件、搬迁后的 52 份归档文件及包外重评的四个样本，两个本地服务共四次 HTTP 请求，线程和套接字均关闭 |

首次受限环境中，工单演示的 fork IPC 遇到 `spawn EPERM`，旧预算进程测试有一项返回 `runtime_error`，后者未确认具体系统错误。两组均在允许真实子进程的环境复验通过。未用替身替代实际进程检查。

## 限制和后续

本地验证未启动正式模型任务，不能推断模型自主恢复能力。仅验证 Windows 的排他发布。源摘要用于发现可观察到的变化，不保证所有文件同时冻结。候选须人工复核，尤其要检查原始输入和省略的规则。CI 沿用原有合成回归门禁及五文件上传范围，不上传原始轨迹和本地候选。摘要网页继续未验证。

## 文档同步

同步[设计方案](../plans/ticket-recovery.md)、[工单恢复](../ticket-recovery.md)、[回归候选](../regression-candidates.md)、[评测格式](../evaluation-format.md)、[架构](../architecture.md)、[能力矩阵](../capabilities.md)、[进度](../progress.md)与 CHANGELOG。相关 README 入口、工具预算、状态化工具及用例索引随本批一同交付。
