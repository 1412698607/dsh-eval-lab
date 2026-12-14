# 修改记录 163 离线复验中的录制检查进程复用

2026 年 12 月 14 日，Asia/Shanghai。类型为性能、功能、测试和文档。插件版本 0.1.2。开发与计时基线为 `3907b325b1ce0715acefaedca6a8d8b7b417ef56`。随后叠加 [162](2026-12-14-162-grader-worker-cleanup.md) 的超时收尾修复 `e6ffa365329002baacd529edca087fcb70bc8d77` 再次回归。本批尚未提交。

## 问题与目标

对一个 60 任务的策略实验做离线复验时，Python 原先为每份录制各启动一次 Node.js。录制内容不同，启动过程和检查代码相同。目标是减少重复启动，仍逐份校验文件、重新评分，并让损坏的录制和通信故障各自保留正确的结论。

## 修改文件

| 范围 | 实现与测试 | 作用 |
| --- | --- | --- |
| Node.js | [进程入口](../../scripts/inspect-worker.js)、[测试](../../test/inspect-worker.test.js) | 串行读取 UTF-8 JSONL，每次执行原有 `inspectRun`，等待上一条响应写完再处理下一条。保留原单次命令 |
| Python 通信 | [客户端](../../dsh_eval/inspect_worker.py)、[测试](../../test/test_inspect_worker.py) | 按需启动，非阻塞读写，同一时限内接收并核验响应，失败时回收进程 |
| 评测 | [入口](../../dsh_eval/evaluate.py)、[格式](../../dsh_eval/formats.py)、[测试](../../test/test_inspection_scope.py) | 逐次启动与复用共用报告校验。限定同步复验的作用范围，结束后恢复外层模式 |
| 运行方式 | [策略矩阵](../../dsh_eval/strategy_experiment.py)、[策略 CI](../../dsh_eval/strategy_ci.py)、[策略演习](../../dsh_eval/strategy_drill.py) | 在指定复验阶段提供 `--inspect-mode worker` 和 `--inspect-mode single`。严格复验结束且检查进程正常关闭后才继续发布 |

## 设计与取舍

- 默认复用只覆盖[三个入口的离线核对阶段](../strategy-experiment.md#选择录制检查模式)。普通单任务仍启动独立检查进程。工作进程只在需要时导入和启动，原有评分器变异与策略演习的隔离采集副本仍能独立工作。
- 同一进程只允许一个请求在途。每次核对请求编号、目录、报告状态、整数退出码和会话信息。保留合法的 `invalid` 和 `unverified` 结果。同一路径再次请求时重新读取文件，避免错误复用旧结果。
- Python 3.12 的非阻塞管道让写入和读取共用截止时间。请求默认限时 30 秒，超时或协议错误时该次检查保持未核实，不自动改用另一种模式重试。确认旧进程收尾后，后续请求才可启动新进程。
- 正常关闭时等待子进程处理输入结束，检查退出状态及多余输出。异常时分别尝试关闭管道和回收进程。不能确认清理时拒绝创建替代进程。收尾另有有界等待，单次请求时限不代表整个命令的硬时限。

## 同负载对照

Windows，Python 3.12.0，Node.js 24.14.0。在同一份代码上分别运行逐次启动和复用模式。使用 [161](2026-12-14-161-regression-evidence-checks.md) 已生成的完整合成策略矩阵与演习目录。每个负载各做六对测量，交替先后次序，保留全部轮次。每次用新 Python 进程运行完整的 `--verify`，从进程启动前计到退出后，含 Node.js 启动和清理。归档文件摘要核对在计时区间外。单位为秒。

| 轮次 | 先运行 | 矩阵 single | 矩阵 worker | 演习 single | 演习 worker |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | single | 4.4214 | 1.3246 | 2.1198 | 0.8147 |
| 2 | worker | 4.3987 | 1.3236 | 2.0922 | 0.8212 |
| 3 | single | 4.4304 | 1.3534 | 2.0932 | 0.8235 |
| 4 | worker | 4.4367 | 1.4993 | 2.0656 | 0.8220 |
| 5 | single | 4.3450 | 1.3414 | 2.1000 | 0.8042 |
| 6 | worker | 4.4188 | 1.3459 | 2.0975 | 0.8105 |
| **中位数** | | **4.4201** | **1.3436** | **2.0953** | **0.8179** |

用未舍入的两组中位数计算 `1 - worker / single`，矩阵复验耗时降低 69.6%，演习复验耗时降低 61.0%。矩阵的 60 次检查从启动 60 个进程降到 1 个。演习的 26 次检查从 26 个降到 1 个，包含四份快照的 24 个任务和缺证副本的两份可用证据。独立检查了实际启动次数与进程退出状态，未把启动次数误作任务数或模型调用数。

### 复现计时

使用配套源码，在未占用的新目录生成两套合成材料，或直接指定已有完整目录。归档需要与当前模板和脚本字节一致。

```powershell
$base = "runs/inspect-timing-$([guid]::NewGuid().ToString('N'))"
npm.cmd run check:strategy-ci -- --output-dir "$base/matrix"
if ($LASTEXITCODE -ne 0) { throw 'Matrix generation failed' }
npm.cmd run check:strategy-drill -- --output-dir "$base/drill"
if ($LASTEXITCODE -ne 0) { throw 'Drill generation failed' }
```

在同一个 PowerShell 窗口中执行以下命令。若命令失败或两种模式输出不同，应先保留失败现场并排查。

```powershell
$measure = @'
import hashlib, statistics, subprocess, sys, time
from pathlib import Path

def hashes(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}

for folder, module in (("matrix", "strategy_ci"), ("drill", "strategy_drill")):
    root = (Path(sys.argv[1]) / folder).resolve()
    files, reference, times = hashes(root), None, {"single": [], "worker": []}
    for i in range(6):
        for mode in (("single", "worker") if i % 2 == 0 else ("worker", "single")):
            cmd = [sys.executable, "-B", "-m", "dsh_eval." + module,
                   "--verify", str(root), "--inspect-mode", mode]
            start = time.perf_counter()
            result = subprocess.run(cmd, capture_output=True, check=True, timeout=120)
            seconds = time.perf_counter() - start
            if reference is None:
                reference = result.stdout
            if result.stderr or result.stdout != reference or hashes(root) != files:
                raise RuntimeError("Verification outputs or archive bytes changed")
            times[mode].append(seconds)
            print(folder, i + 1, mode, seconds)
    print(folder, {name: statistics.median(v) for name, v in times.items()})
'@
python -B -c $measure $base
```

## 一致性与异常验证

| 操作 | 结果与范围 |
| --- | --- |
| 与开发基线对照 | 导出基线源码并核对策略字节。三个入口用默认、显式逐次和显式复用模式复验，逐次对照全部录制报告及命令输出。策略 CI 目录 672 份文件、其中的实验 669 份文件、演习目录 377 份文件未改变。两次矩阵检查使用同一组任务 |
| 历史任务 | [097](2026-11-02-097-mutation-live-acceptance.md) 的五条历史真实任务仅做离线复核。在测试中固定评测时间，基线、单次和复用三组结果一致，保留原来的两次失败，未改写原始材料 |
| 进程故障 | 注入挂起、退出、半行、非法编码、编号或版本错误、目录不符、退出码错误、超限与多余输出等 12 个样例，另测请求间进程退出。故障请求未被重试，下一次请求可重新检查。共 26 个进程均已退出且两端管道关闭 |
| 独立 CRLF 副本 | 在中文空格路径生成矩阵和演习，移动后默认及两种显式模式均通过。让工作进程在输出最后一条合法响应后异常退出，两套默认复验均拒绝，显式单次复验通过。重新生成演习时未发布公开目录或步骤摘要值。138 份源码文件内容未变 |
| `npm.cmd run check`、`npm.cmd test` | 55 份 JavaScript 语法检查通过。206 项 Node 测试通过，10.088 秒，无失败、取消或跳过 |
| `npm.cmd run test:python`、`python -m compileall -q dsh_eval scripts test` | 1034 项 Python 测试通过，537.460 秒，无跳过。编译通过。计时与完整回归前后 244 份非 Markdown 文件字节未变 |
| 叠加 162 后复跑同一套 Python 测试与编译 | 1038 项通过，544.824 秒，无跳过，编译通过。两轮之间只有变异评分器及其测试两个非 Markdown 文件发生变化。新增四项收尾测试。后一次回归前后 244 份非 Markdown 文件字节未变 |
| Windows 短路径 | 确认 Python 使用 8.3 临时目录别名后复验进程、作用域和三个策略入口，54 项通过，18.331 秒，无跳过 |
| 其他隔离流程 | `check:grader-mutations` 的核心集与全集仍分别检出 8/10、10/10。`check:delivery` 通过，保留三组基线比较 0、1、2 的退出码 |
| 文档复现 | 从两个新目录生成合成材料并按上方脚本完成 24 次复验，输出与归档检查通过。此次复现与本地完整回归并行，单独保留，未合并到上表计时 |
| 文档检查 | 9 份 Markdown 中 816 个相对链接和锚点有效，`git diff --check` 和新增文件行尾检查通过 |

初次在受限环境运行 Node 子进程测试遇到 `spawn EPERM`，复现文档命令时也遇到本地进程管道访问受限。改在支持真实子进程的环境验证。首次导出的基线策略脚本因检出换行不同而未通过字节比对，改用同一提交中经 `git show` 核对的原始字节完成基线测试，原始归档未改动。

## 限制与后续

只测了本机两个既有负载的离线复验墙钟时间。没有测量完整 CI、任务生成、CPU 或峰值内存的改善。工作进程采用串行协议，不能用来并行提交任务。消息大小只限制传输帧，Node.js 仍需读取录制并序列化报告。其他操作系统尚未实测。本轮没有新增模型调用，未提交或运行新 CI。

## 文档同步

更新 [README](../../README.md)、[策略实验](../strategy-experiment.md#选择录制检查模式)、[同名策略演习](../strategy-regression.md#同名策略退化演习)、[检查协议](../evaluation-format.md#录制检查进程接口)、[架构](../architecture.md)、[能力矩阵](../capabilities.md)、[进度](../progress.md)及 [CHANGELOG](../../CHANGELOG.md)。
