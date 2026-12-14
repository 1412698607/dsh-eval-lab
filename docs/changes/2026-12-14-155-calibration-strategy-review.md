# 修改记录 155 人工校准与策略版本回归联合复查

2026 年 12 月 14 日，Asia/Shanghai。类型为修复、测试和文档。插件版本 0.1.2，开发基线为 `afa4a178c997bc4945e71c97841a62c3eb338820`。本记录为提交前联合验收。[153](2026-12-13-153-grader-calibration.md) 与 [154](2026-12-14-154-strategy-regression.md) 保留两批修正前的结果。

## 问题与目标

人工判读需要可信的任务事实。比较策略版本时，同样需要确认记录来自哪一份实现，以及第一次不同的操作是否具备可靠证据。复查覆盖历史归档绑定、人工校准、单策略采集、行为分歧、回归门禁和相应的测试与使用说明。

## 修复与取舍

| 范围 | 文件 | 复现与处理 |
| --- | --- | --- |
| 人工校准 | [来源校验](../../dsh_eval/calibration_source.py)、[测试](../../test/test_calibration_source.py) | 声明完整但缺检查结果、内层状态异常、保存退出码不符、宿主异常结束和预算干预矛盾等输入曾可入组。增加录制、会话、退出事实和干预检查。保留旧版可选字段缺失及判分规则差异 |
| 版本采集 | [策略快照](../../dsh_eval/strategy_versions.py)、[测试](../../test/test_strategy_versions.py) | 适配器副本改为导入另一脚本，结果仍被标注相邻策略的摘要。现在要求入口与受信适配器字节一致，逐项核对适配器、导入目标的路径及字节 |
| 分歧定位 | [行为核对](../../dsh_eval/strategy_divergence.py)、[测试](../../test/test_strategy_divergence.py) | 将零延迟查询的返回改为超时并重封录制后，原先可能被当作行为失败。合成调度在接纳时立即检查就绪条件，零延迟查询不能因正期限而超时。新检查同时覆盖已完成任务和预算中断前缀，保留存在配置延迟时的超时可能性 |
| 门禁诊断 | [回归报告](../../dsh_eval/strategy_regression.py)、[测试](../../test/test_strategy_regression.py) | 损坏输入的解析错误可能含无法编码的字符，导致诊断报告也无法写出。错误记录改用类型、来源和策略定位，仅为核验通过的样本提供证据入口 |

采集信任当前仓库的标准合成适配器。前后核对不能证明受信代码在运行前的历史，也不能排除两次检查之间改动又还原。分歧提供排查线索，因果判断仍需独立证据。受控查询的期限推断不适用于外部网络服务。

## 验证

Windows 本地，使用既有归档、合成任务和真实子进程，未新增模型调用。诊断与原报告分开保存。

| 命令或操作 | 实际结果 |
| --- | --- |
| `npm.cmd run check` 和 `npm.cmd test` | 53 个 JavaScript 文件语法通过，191 项 Node 测试通过，8.820 秒。无失败、取消或跳过 |
| `npm.cmd run test:python`、`python -m compileall -q dsh_eval scripts test` | 906 项 Python 测试通过，563.116 秒，无跳过。编译检查通过。完整回归前后 220 份非 Markdown 文件原始字节摘要一致 |
| `npm.cmd run smoke:host`、`npm.cmd run check:output`、`npm.cmd run check:web-lifecycle` | SessionStore 和 Cordis 接入记录 6 条事件。正常、写入失败、突然退出和事件限额四条路径均符合预期，三个合成生命周期场景通过 |
| 公开文件与文档 | 27 个变更文件中 14 份为 Markdown，791 个相对链接及锚点检查通过，`git diff --check` 和新增行尾空白检查通过 |
| Windows 短临时路径 | 确认子进程实际使用同目录的 8.3 别名，按 `test_calibration*.py`、`test_strategy_versions.py`、`test_strategy_divergence.py`、`test_strategy_regression.py` 执行 unittest discovery，73 项通过，39.811 秒。与完整套件重叠 |
| 既有人工校准卡组 | 12 份盲卡与 84 份已绑定的文件均通过复核。只以已判记录生成新报告，原判、当前重评及候选规则对照保持原样。JSON 与 Markdown 分别与原报告逐字节相同，未补写待判意见 |
| `npm.cmd run demo:strategy-regression -- --output-dir <新目录>` | 18 个独立任务生成四份对照报告，退化、等价、覆盖不足和改善的门禁分别返回 1、0、2、0，演示退出 0 |
| 仓库外同名策略、错误现场与已有矩阵 | 在隔离的源码副本中比较正确、盲重试、等价列举和还原版本。额度 3 下盲重试版出现两项退化，等价版本两处行为不同但全通过，还原版无行为差异。采集异常时仍保留另一项已确认退化。两份既有矩阵混合额度对照中 12 对有 6 对退化、2 对不可比。19 份报告的 433 个链接和 88 个分歧位置均可定位 |
| 原门禁作业对应的四项演示和检查 | `demo:eval`、`demo:workflow -- --generate-only`、`demo:regression` 和 `check:delivery` 均退出 0。核对归档导出、搬迁、包外重评、只读服务及回归门禁 |
| `check:strategy-ci`、只读 `--verify` 及仓库外工作流模拟 | 两次独立生成各 60 个任务，32 通过、24 个预期失败、4 个预算停止。两份本地三文件 ZIP 的统计与 48 对比较一致。12 组缺件、改写及步骤输出异常均拒绝发布。搬迁复验后 672 份文件摘要保持 |

## 限制与后续

一次已判样本仅支持具体问题复核，不能估算评测器总体准确率。策略比较仅涵盖固定合成工单，未评估真实模型自主决策。云端两个作业和两份上传包须按实际推送的提交逐项核对，摘要网页仍未验证。

## 文档同步

更新[人工校准](../grader-calibration.md)、[策略回归](../strategy-regression.md)、[格式](../evaluation-format.md)、[架构](../architecture.md)、[进度](../progress.md)、[能力矩阵](../capabilities.md)和 CHANGELOG。两批方案、使用说明、README 入口和原始开发记录随本批交付。
