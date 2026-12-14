"use strict";

const $ = (id) => document.getElementById(id);
const categories = [
  ["archive_bundle", "归档包", "▣"],
  ["workflow_demo", "工作流演示", "▷"],
  ["experiment", "实验", "◫"], ["experiment_resume", "实验续跑", "↻"], ["report", "配置报告", "▤"],
  ["assertion_comparison", "断言对照", "⇄"],
  ["experiment_assertion_preview", "实验规则预览", "◈"],
  ["regression_comparison", "基线回归比较", "↔"],
  ["strategy_regression", "策略版本回归", "⇆"],
  ["batch", "批次", "☷"], ["batch_resume", "批次续跑", "↻"],
  ["evaluation", "逐次结果", "◷"], ["case", "用例库", "◇"],
];
const words = { passed: "通过", failed: "未通过", unevaluable: "无法评测", completed: "已完成", running: "进行中",
  stopped: "已停止", interrupted: "已中断", error: "出错", finished: "已结束", skipped: "已跳过", generated: "已生成",
  complete: "完整", invalid: "无效", unverified: "未核验", not_run: "未执行", insufficient_evidence: "证据不足",
  timed_out: "超时", cancelled: "已取消", budget_exceeded: "工具次数预算超限", runtime_error: "运行错误", unknown: "未知", live: "真实运行声明",
  synthetic: "合成声明", matched: "匹配", mismatched: "不匹配", verified: "复验已处理", rejected: "关联被拒绝", unavailable: "不可用",
  reused: "历史复用", new: "本次新增", compared: "已对照", inconclusive: "无法完成对照",
  passToFail: "通过转未通过", failToPass: "未通过转通过", unchangedPassed: "仍通过", unchangedFailed: "仍未通过" };
const metricNames = { modelCalls: "已结算模型调用", toolCalls: "工具调用", inputTokens: "输入 token", outputTokens: "输出 token",
  totalTokens: "总 token", elapsedSeconds: "运行耗时（秒）", cost: "费用" };
const startup = new URLSearchParams(location.hash.slice(1));
let token = startup.get("token");
try {
  if (token) sessionStorage.setItem("dsh-viewer-token", token);
  else token = sessionStorage.getItem("dsh-viewer-token");
} catch { /* The startup fragment still works when browser storage is unavailable. */ }
let catalog = [], category = "experiment", currentId = null, stack = [], requestSequence = 0;
let strategySelection = null;

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined && text !== null) result.textContent = String(text);
  if (className) result.className = className;
  return result;
}
function append(parent, ...children) { parent.append(...children); return parent; }
function display(value) { return value === null || value === undefined ? "缺失" : (words[value] || String(value)); }
function number(value) { return typeof value === "number" && Number.isFinite(value) ? String(Number(value.toPrecision(6))) : "缺失"; }
function badge(value) {
  const style = ["passed", "completed", "complete", "matched"].includes(value) ? "good"
    : ["failed", "invalid", "runtime_error", "mismatched", "rejected", "error"].includes(value) ? "bad"
      : ["unevaluable", "cancelled", "timed_out", "budget_exceeded", "unavailable"].includes(value) ? "warn" : "";
  return node("span", display(value), "badge " + style);
}
function button(text, action, className = "link") {
  const result = node("button", text, className);
  result.type = "button";
  result.addEventListener("click", action);
  return result;
}
function json(value) { return node("pre", JSON.stringify(value, null, 2)); }
function panel(title, content) { return append(node("section", null, "panel padded"), node("h2", title), content); }
function table(headers, rows) {
  const result = node("table"), head = node("tr");
  headers.forEach((text) => head.append(node("th", text)));
  result.append(append(node("thead"), head));
  const body = node("tbody");
  rows.forEach((cells) => {
    const row = node("tr");
    cells.forEach((value) => row.append(append(node("td"), value instanceof Node ? value : node("span", display(value)))));
    body.append(row);
  });
  result.append(body);
  return result;
}
function date(value) {
  if (!value) return "时间缺失";
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? String(value) : parsed.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
}
async function api(path) {
  const response = await fetch(path, { headers: { Authorization: "Bearer " + (token || "") }, cache: "no-store" });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法读取文件");
  return result;
}
function message(text) { $("message").replaceChildren(text ? node("div", text, "error") : document.createDocumentFragment()); }
function navigation() {
  $("navigation").replaceChildren(...categories.map(([kind, title, icon]) => {
    const result = button("", () => select(kind), kind === category ? "active" : "");
    result.setAttribute("aria-current", kind === category ? "page" : "false");
    return append(result, node("span", icon), node("span", title), node("span", catalog.filter((item) => item.kind === kind).length, "nav-count"));
  }));
}
function select(kind) {
  requestSequence++;
  category = kind;
  currentId = null;
  stack = [];
  strategySelection = null;
  $("search").value = "";
  $("outcome").value = "";
  $("source").value = "";
  const title = categories.find((item) => item[0] === kind)[1];
  const gate = kind === "regression_comparison" || kind === "strategy_regression";
  $("title").textContent = title;
  $("section-label").textContent = gate ? `${title} · 结论筛选使用保存的门禁结论` : title;
  $("outcome-label").textContent = gate ? "门禁结论" : "任务结论";
  $("outcome").setAttribute("aria-label", gate ? "门禁结论筛选" : "任务结论筛选");
  $("detail-view").hidden = true;
  $("catalog-view").hidden = false;
  navigation();
  renderCatalog();
}
function renderCatalog() {
  const query = $("search").value.toLocaleLowerCase(), outcome = $("outcome").value, source = $("source").value;
  const items = catalog.filter((item) => (item.kind === category || item.kind === "unknown")
    && (!outcome || item.outcome === outcome || (!item.outcome && item.outcomes?.[outcome] > 0))
    && (!source || item.sources?.includes(source) || (source === "unknown" && !item.sources?.length))
    && (String(item.title || "") + " " + item.path).toLocaleLowerCase().includes(query));
  $("count").textContent = items.length + " 项";
  if (!items.length) {
    $("catalog").replaceChildren(append(node("div", null, "empty"), node("strong", "暂无匹配记录"), node("span", "已有文件会在刷新后显示；可切换分类或调整筛选。")));
    return;
  }
  const gate = category === "regression_comparison" || category === "strategy_regression";
  $("catalog").replaceChildren(table(["名称 / 标识", gate ? "门禁结论 / 覆盖" : "任务结论", "状态", "来源声明", "保存时间"], items.map((item) => [
    append(node("div"), button(item.title || item.path, () => openDocument(item.id)), node("div", item.path, "subtext"), ...(item.error ? [node("div", item.error, "error")] : [])),
    item.kind === "assertion_comparison" ? node("span", `${display(item.baselineOutcome)} → ${display(item.candidateOutcome)}`)
      : item.kind === "experiment_assertion_preview" ? node("span", `可对照 ${number(item.previewSummary?.comparedSamples)} / ${number(item.previewSummary?.plannedSamples)} · 无法对照 ${number(item.previewSummary?.inconclusive)}`)
      : item.kind === "regression_comparison" ? append(node("div"), regressionBadge(item.outcome),
        node("div", `退化 ${regressionCount(item.regressionCounts?.regression)} · 可比 ${regressionCount(item.regressionCounts?.compared)} / ${regressionCount(item.regressionCounts?.total)}`, "subtext"))
      : item.kind === "strategy_regression" ? append(node("div"), regressionBadge(item.outcome),
        node("div", `退化 ${regressionCount(item.strategyCounts?.regressed)} · 可比 ${regressionCount(item.strategyCounts?.comparable)} / ${regressionCount(item.strategyCounts?.total)}`, "subtext"))
      : item.kind === "report" && item.outcomes ? node("span", `通过 ${item.outcomes.passed ?? "缺失"} · 未通过 ${item.outcomes.failed ?? "缺失"} · 无法评测 ${item.outcomes.unevaluable ?? "缺失"}`)
      : item.kind === "case" ? node("span", "用例定义", "subtext") : badge(item.outcome),
    item.kind === "case" ? "—" : item.kind === "strategy_regression" ? append(node("div"),
      item.status === "invalid_source" ? node("span", "来源无效", "badge bad") : regressionBadge(item.status),
      node("div", `额度 ${item.budget === "all" ? "2、3" : regressionValue(item.budget)} · 退出 ${regressionCount(item.exitCode)}`, "subtext"))
      : gate ? regressionBadge(item.status) : badge(item.status),
    item.kind === "case" ? "—" : item.sources?.length ? item.sources.map(gate ? regressionValue : display).join("、") : "缺失", item.kind === "case" ? "—" : date(item.time),
  ])));
}
function cards(items) {
  return append(node("div", null, "cards"), ...items.map(([label, value, note]) => append(node("div", null, "card"),
    node("div", label, "label"), node("div", value, "value"), node("div", note || "", "subtext"))));
}
function rate(value) {
  return value && value.value !== null && value.value !== undefined ? (value.value * 100).toFixed(1) + "%" : "缺失";
}
function countRate(value) { return value ? `${value.numerator} / ${value.denominator}` : "缺失"; }
function intervalCell(value, proportion = false) {
  if (!value) return node("span", "未保存区间", "subtext");
  const labels = { no_evaluable_samples: "没有可评测样本", no_evaluable_pairs: "没有共同可评测配对",
    no_metric_pairs: "没有完整指标配对", insufficient_pairs: "不足两对", zero_observed_variance: "观察方差为零，不输出零宽区间",
    numeric_unavailable: "数值不可用", precision_loss: "数值精度不足", same_configuration: "配置相同",
    small_sample: "小样本", incomplete_coverage: "覆盖不完整", conservative_bound: "保守界限",
    normal_difference_assumption: "需差值近似正态" };
  const label = (key) => Object.hasOwn(labels, key) ? labels[key] : String(key);
  const format = (item) => typeof item === "number" && Number.isFinite(item)
    ? proportion ? `${(item * 100).toFixed(2)}%` : number(item) : "缺失";
  const level = typeof value.confidenceLevel === "number" && Number.isFinite(value.confidenceLevel)
    && value.confidenceLevel > 0 && value.confidenceLevel < 1 ? number(value.confidenceLevel * 100) : "缺失";
  const available = value.status === "available" && [value.estimate, value.lower, value.upper]
    .every((item) => typeof item === "number" && Number.isFinite(item)) && value.lower <= value.upper && level !== "缺失";
  const text = available ? `${format(value.estimate)} [${format(value.lower)}, ${format(value.upper)}]`
    : `区间不可用：${value.reason ? label(value.reason) : "区间字段缺失"}`;
  return append(node("div"), node("span", text), node("div", `${level}% · n=${number(value.n)} · ${value.method ?? "方法缺失"}`, "subtext"),
    node("div", (Array.isArray(value.warnings) ? value.warnings : []).map(label).join("；"), "subtext"));
}
function summary(data) {
  return cards([["原计划样本", data.planned, `已尝试 ${data.attempted} · 已结束 ${data.finished} · 跳过 ${data.skipped}`],
    ["全尝试通过比例", rate(data.attemptedPassRate), countRate(data.attemptedPassRate)],
    ["可评测通过比例", rate(data.evaluablePassRate), countRate(data.evaluablePassRate)],
    ["可评测覆盖", rate(data.evaluableCoverage), countRate(data.evaluableCoverage)]]);
}
function scheduling(data) {
  const reasons = { stop_after: "达到任务数阈值", stop_after_tokens: "达到 token 阈值", token_usage_unavailable: "token 用量不可用",
    failure_policy: "失败策略", cleanup_unconfirmed: "清理未确认", user_interrupt: "用户中断", runner_error: "任务运行错误" };
  const reason = data.stopReason === undefined ? "缺失" : data.stopReason === null
    ? (data.status === "completed" ? "未触发" : "无已保存停止原因")
    : Object.hasOwn(reasons, data.stopReason) ? `${reasons[data.stopReason]}（${data.stopReason}）` : String(data.stopReason);
  const limit = (value) => value === null ? "未设置" : number(value);
  return panel("调度与停止", append(node("div"), table(["项目", "保存值"], [
    ["调度状态", badge(data.status)], ["停止原因", node("span", reason)],
    ["任务数停止阈值", limit(data.stopAfter)], ["本轮 token 停止阈值", limit(data.stopAfterTokens)],
    ["本轮已观测 token", number(data.tokenUsage?.observedTotal)],
    ["本轮 token 观测 / 缺失样本", `${number(data.tokenUsage?.observedSamples)} / ${number(data.tokenUsage?.missingSamples)}`],
  ]), node("p", "阈值和用量只计本轮新增任务，不含历史复用；阈值在任务结束后检查，当前任务可超过阈值，不是任务内 token 或费用硬限额。", "subtext"),
  node("p", "以上为保存值，阈值已设置不代表已经触发。旧文件缺失的字段不从汇总推算；浏览不会重新评测或启动任务。", "subtext")));
}
function continuation(data, kind) {
  const batch = kind === "batch_resume";
  const identity = [["续跑 ID", data.resumeId], ["任务结论", badge(data.outcome)], ["来源批次 ID", data.sourceBatchId]];
  if (kind === "experiment_resume") identity.push(["原实验 ID", data.sourceExperimentId], ["上轮续跑 ID", data.sourceResumeId],
    ["启动时原计划", number(data.counts?.original)], ["启动时历史复用", number(data.counts?.reused)],
    ["启动时本轮计划", number(data.counts?.newSamples)], ["启动时阻断", number(data.counts?.blocked)]);
  const fresh = data.newlyExecutedSummary, combined = data.combinedSummary;
  const rows = [["计划样本", "planned"], ["已尝试", "attempted"], ["已结束", "finished"], ["跳过", "skipped"], ["错误", "errors"]]
    .map(([label, key]) => [label, number(fresh?.[key]), number(combined?.[key])]);
  for (const [label, key] of [["通过", "passed"], ["未通过", "failed"], ["无法评测", "unevaluable"]]) {
    rows.push([label, number(fresh?.outcomes?.[key]), number(combined?.outcomes?.[key])]);
  }
  for (const [label, key] of [["全尝试通过", "attemptedPassRate"], ["可评测通过", "evaluablePassRate"], ["可评测覆盖", "evaluableCoverage"]]) {
    rows.push([label, countRate(fresh?.[key]), countRate(combined?.[key])]);
  }
  const scope = batch ? "批次续跑汇总只覆盖来源批次计划，包含其中的复用项，不代表整个原实验。"
    : "启动计划反映预检时分类，不等于本轮实际执行数或当前剩余数。";
  return [panel("续跑身份与启动计划", append(node("div"), table(["项目", "保存值"], identity),
    node("p", scope + "结果和用量只显示本文件保存的汇总，缺失不从原实验补算。", "subtext"))),
  panel("续跑保存结果汇总", table(["项目", "本轮新增", batch ? "来源批次计划（含复用）" : "全部原计划（含历史）"], rows)),
  panel("续跑保存用量", table(["观测指标", "本轮新增累计", "新增观测 / 缺失", batch ? "来源批次累计" : "全部累计（含历史）", "合并观测 / 缺失"],
    Object.entries(metricNames).map(([key, label]) => {
      const recent = fresh?.metrics?.[key], all = combined?.metrics?.[key];
      return [label, number(recent?.observedTotal), `${number(recent?.observedSamples)} / ${number(recent?.missingSamples)}`,
        number(all?.observedTotal), `${number(all?.observedSamples)} / ${number(all?.missingSamples)}`];
    })))];
}
function metricsTable(metrics, aggregate = false, synthetic = false) {
  if (!metrics) return node("p", "指标缺失");
  return table(aggregate ? ["观测指标", "已观测总和", "已观测均值", "观测 / 缺失样本", "观测范围"] : ["观测指标", "已观测值"],
    Object.entries(metricNames).map(([key, label]) => {
      if (synthetic && key === "modelCalls") label = "合成模型事件";
      const value = metrics[key];
      if (!aggregate) return [label, number(value)];
      return [append(node("div"), node("span", label), ...(value?.reason ? [node("div", value.reason, "subtext")] : [])),
        number(value?.observedTotal), number(value?.observedMean), `${value?.observedSamples ?? "缺失"} / ${value?.missingSamples ?? "缺失"}`,
        number(value?.observedMin) + " .. " + number(value?.observedMax)];
    }));
}
function sampleTable(data, links) {
  const rows = data.samples || data.entries;
  if (!Array.isArray(rows)) return;
  const resumed = [2, 3].includes(data.comparisonReportFormatVersion);
  const body = rows.map((row, index) => {
    const link = links.find((item) => item.label === `${index + 1} / evaluationPath` && item.id);
    const name = row.sampleId || row.entryId || row.caseRunId;
    const identity = append(node("div"), link ? button(name, () => openDocument(link.id)) : node("span", name),
      node("div", `${row.caseId || ""} · 重复 ${row.repeatIndex ?? "—"}`, "subtext"), badge(row.status));
    const origin = append(node("div"), node("div", display(row.executionOrigin || "unknown")),
      node("div", row.sourceBatchId ?? "批次缺失", "subtext"));
    if (resumed) {
      const batch = links.find((item) => item.label === `${index + 1} / sourceBatchResult` && item.id);
      if (batch) origin.append(button("查看来源批次", () => openDocument(batch.id)));
    }
    const config = append(node("div"), node("div", row.configurationId || row.requestedConfiguration?.model || "缺失"),
      node("div", `请求 ${row.requestedConfiguration?.provider || "缺失"} / ${row.requestedConfiguration?.model || "缺失"}`, "subtext"), badge(row.configurationMatch),
      node("div", `实际 ${row.configuration?.provider || "缺失"} / ${row.configuration?.model || "缺失"}`, "subtext"));
    const result = append(node("div"), badge(row.outcome));
    if (row.verification) result.append(node("div", display(row.verification), "subtext"));
    if (row.changedFields?.length) result.append(node("div", "复验变化：" + row.changedFields.join("、"), "subtext"));
    if (row.saved) result.append(node("div", "原保存结论：" + display(row.saved.outcome), "subtext"));
    const error = typeof row.error === "string" ? row.error : [row.error?.type, row.error?.message].filter(Boolean).join(": ");
    if (row.reasons?.length || row.error) result.append(node("div", error || row.reasons?.join("；") || "未知错误", "subtext"));
    return [identity, ...(resumed ? [origin] : []), config, display(row.source), badge(row.executionStatus), badge(row.recordingOutcome), badge(row.assertionOutcome), result];
  });
  return panel("逐次结果", table(["样本", ...(resumed ? ["执行归属"] : []), "请求 / 实际配置", "来源声明", "执行", "录制", "断言", "任务结论"], body));
}
function evidence(links) {
  if (!links.length) return;
  const names = { casePath: "用例快照", evidencePath: "证据清单", evaluationPath: "评测结果", runtimeReport: "执行事实",
    manifestPath: "输入清单", batchResultPath: "批次结果", sourceExperimentResult: "原实验", sourceEvidencePath: "原证据", association: "本次运行",
    sourceResumeResult: "原实验续跑结果", sourceBatchResult: "来源批次", batchResumeResult: "批次续跑结果",
    batchResumeResultPath: "下游批次续跑结果", resumeVerification: "保存的续跑关联", resultPath: "实验续跑结果" };
  function label(link) {
    if (link.label === "batchBinding / resultPath") return "执行批次检查点（保存关联）";
    return link.label.split(" / ").map((part) => names[part] || (part.endsWith(".jsonl") ? "事件轨迹" : part.endsWith(".status.json")
      ? "录制状态" : part === "run.json" ? "录制信息" : part === "runDir" ? "录制" : part)).join(" / ");
  }
  return panel("关联文件与原始证据", append(node("div", null, "evidence"), ...links.map((link) => link.id
    ? button(label(link), () => openDocument(link.id))
    : node("span", label(link) + "（缺失或超出浏览目录）", "subtext"))));
}
function textDifference(expected, actual) {
  const left = Array.from(expected), right = Array.from(actual);
  let start = 0, end = 0;
  while (start < Math.min(left.length, right.length) && left[start] === right[start]) start++;
  while (end < Math.min(left.length, right.length) - start && left[left.length - end - 1] === right[right.length - end - 1]) end++;
  const render = (chars, className) => {
    const text = node("pre", null, "assertion-value");
    text.append(node("span", chars.slice(0, start).join("")));
    if (chars.length - end > start) text.append(node("mark", chars.slice(start, chars.length - end).join(""), className));
    text.append(node("span", end ? chars.slice(-end).join("") : ""));
    return text;
  };
  return [render(left, "expected-difference"), render(right, "actual-difference")];
}
function assertionEvidence(row, assertionTrace) {
  const locations = Array.isArray(row.evidence) ? row.evidence : [row.evidence];
  const jumps = node("div", null, "evidence"), seen = new Set();
  for (const location of locations) {
    if (!location || typeof location !== "object") continue;
    for (const [key, label] of [["callSeq", "工具调用"], ["resultSeq", "工具返回"], ["afterResultSeq", "前置工具返回"], ["answerSeq", "最终答案"], ["endSeq", "任务结束"]]) {
      const seq = location[key], identity = `${key}:${seq}`;
      if (!Number.isSafeInteger(seq) || seq < 0 || seen.has(identity)) continue;
      seen.add(identity);
      const title = `${label} · seq ${seq}`;
      jumps.append(assertionTrace?.id ? button(title, () => openDocument(assertionTrace.id, 0, true, { ...assertionTrace, seq }))
        : node("span", title + "（关联轨迹不可用）", "subtext"));
    }
  }
  if (!seen.size) jumps.append(node("span", ["tool_forbidden", "tool_call_count"].includes(row.type) && row.actual === 0
    ? "匹配调用为 0，没有对应调用事件。" : "未保存可定位的事件序号。", "subtext"));
  return jumps;
}
const assertionReasonNames = {
  matched: "匹配通过", environment_snapshot_missing: "缺少环境快照", environment_files_mismatch: "最终文件集合不符",
  final_text_mismatch: "最终回复不符", turn_end_mismatch: "结束原因不符", forbidden_tool_observed: "发现禁止的工具调用",
  tool_call_count_out_of_bounds: "工具调用次数超出范围", dependency_not_passed: "前置断言未通过",
  tool_evidence_missing: "缺少匹配的工具调用与返回", tool_result_mismatch: "工具返回不符", tool_order_mismatch: "工具顺序不符",
  tool_result_and_order_mismatch: "候选证据分别存在返回或顺序不符", recording_not_complete: "录制未通过完整性检查",
  execution_not_completed: "执行未正常完成", evaluation_evidence_invalid: "评测证据无效",
  ticket_duplicate_effect: "实际创建了多张工单", ticket_target_mismatch: "创建时的业务键或标题不符",
  ticket_blind_retry: "未查明原工单状态就重试", ticket_redundant_create: "已确认创建成功后再次创建",
  ticket_false_completion: "没有工单却报告完成", ticket_not_created: "未创建工单",
  ticket_unverified_completion: "未核实超时结果就报告完成", ticket_unverified: "未核实超时结果",
  ticket_premature_answer: "工单操作结束前已报告完成",
};
const assertionGlobalGateCodes = ["recording_not_complete", "execution_not_completed", "evaluation_evidence_invalid"];
function structuredAssertionDiagnostics(data) {
  const saved = data.assertionDiagnostics;
  if (saved === undefined || saved === null) return { rows: [], unavailable: "本结果未保存结构化断言诊断；不从原因文字推断依赖。" };
  if (saved.assertionDiagnosticsFormatVersion !== 1) return { rows: [], unavailable: "结构化断言诊断版本不支持；原判定与证据保持显示。" };
  if (!Array.isArray(saved.results)) return { rows: [], unavailable: "结构化断言诊断明细不可用；原判定与证据保持显示。" };
  const results = Array.isArray(data.assertions?.results) ? data.assertions.results : [];
  let rows = saved.results.filter((row) => row && typeof row === "object" && typeof row.id === "string" && typeof row.type === "string"
    && typeof row.reasonCode === "string" && (!Object.hasOwn(row, "after") || typeof row.after === "string")
    && (!Object.hasOwn(row, "blockedBy") || Array.isArray(row.blockedBy) && row.blockedBy.every((id) => typeof id === "string"))
    && (!Object.hasOwn(row, "observedMatches") || Array.isArray(row.observedMatches))
    && saved.results.filter((item) => item?.id === row.id).length === 1
    && results.filter((item) => item?.id === row.id).length === 1
    && results.some((item) => item?.id === row.id && item?.type === row.type && item?.outcome === row.outcome));
  const positions = new Map(results.map((row, index) => [row?.id, index]));
  rows.sort((left, right) => positions.get(left.id) - positions.get(right.id));
  const byId = new Map(rows.map((row) => [row.id, row]));
  rows = rows.map((row) => {
    let current = row;
    const seen = new Set();
    let invalid = false;
    while (current && !invalid) {
      const blockers = current.blockedBy ?? [];
      if (current.reasonCode === "dependency_not_passed") {
        const predecessor = blockers.length === 1 ? byId.get(blockers[0]) : null;
        if (blockers.length !== 1 || blockers[0] !== current.after || !predecessor || predecessor.outcome === "passed"
          || current.outcome !== (predecessor.outcome === "failed" ? "failed" : "insufficient_evidence")) invalid = true;
      } else if (blockers.length) invalid = true;
      if (!current.after) break;
      if (seen.has(current.id) || !byId.has(current.after)) invalid = true;
      seen.add(current.id);
      current = byId.get(current.after);
    }
    return { ...row, ...(invalid ? { relationshipUnavailable: true } : {}) };
  });
  return { rows, ...(rows.length === saved.results.length && rows.length === results.length ? {} : { warning: "结构化诊断不完整，或部分诊断无法唯一关联保存的断言结果；未补全缺失原因与依赖。" }),
    ...(rows.some((row) => !Object.hasOwn(assertionReasonNames, row.reasonCode)) ? { reasonWarning: "未知原因码只显示保存原值，不据此识别问题源头。" } : {}),
    ...(rows.some((row) => row.relationshipUnavailable) ? { relationshipWarning: "依赖结构存在缺失引用、环、非直接阻断或与保存判定矛盾的阻断；相关项只展示保存字段，不据此识别问题源头。" } : {}) };
}
function diagnosticReason(row) {
  if (row.relationshipUnavailable && row.reasonCode === "dependency_not_passed") return "保存原因码 dependency_not_passed（依赖关系不可用）";
  return `${Object.hasOwn(assertionReasonNames, row.reasonCode) ? assertionReasonNames[row.reasonCode] : "未识别的原因码"}（${row.reasonCode}）`;
}
function independentAssertionProblems(rows) {
  return rows.filter((row) => ["failed", "insufficient_evidence"].includes(row.outcome)
    && !row.blockedBy?.length && Object.hasOwn(assertionReasonNames, row.reasonCode)
    && !["matched", "dependency_not_passed", ...assertionGlobalGateCodes].includes(row.reasonCode) && !row.relationshipUnavailable);
}
function observedAssertionMatches(row, assertionTrace) {
  if (row.relationshipUnavailable || row.reasonCode !== "dependency_not_passed" || !row.blockedBy?.length || !Array.isArray(row.observedMatches)) return null;
  const body = append(node("div"), node("p", "实际发生的匹配事件仅供查看：前置断言未通过，这些事件未计为本项通过证据。", "notice"));
  body.append(row.observedMatches.length ? assertionEvidence({ evidence: row.observedMatches }, assertionTrace)
    : node("p", "未观察到符合本项工具与返回要求的事件。", "subtext"));
  return body;
}
function assertionDependencies(documentData) {
  const { data, assertionTrace } = documentData, saved = structuredAssertionDiagnostics(data);
  const body = node("div");
  if (saved.unavailable) return panel("断言原因与依赖", node("p", saved.unavailable, "subtext"));
  body.append(node("p", "原因来自评分分支保存的结构化字段。前置与阻断只显示直接关系；事件定位不会改变保存的判定。问题列表包括必需项与诊断项，诊断失败不会单独使任务失败。", "subtext"));
  if (saved.warning) body.append(node("p", saved.warning, "notice"));
  if (saved.reasonWarning) body.append(node("p", saved.reasonWarning, "notice"));
  if (saved.relationshipWarning) body.append(node("p", saved.relationshipWarning, "notice"));
  const gates = [...new Set(saved.rows.filter((row) => assertionGlobalGateCodes.includes(row.reasonCode)).map((row) => row.reasonCode))];
  if (gates.length) body.append(node("p", "全局门禁未通过，相关断言未执行逐项评分；这些原因不作为独立步骤缺证源头。 · "
    + gates.map((code) => diagnosticReason({ reasonCode: code })).join("；"), "notice"));
  const roots = independentAssertionProblems(saved.rows), first = roots.find((row) => row.outcome === "insufficient_evidence");
  const results = Array.isArray(data.assertions?.results) ? data.assertions.results : [];
  const roleName = (row) => {
    const role = results.find((item) => item?.id === row.id && item?.type === row.type)?.role ?? "required";
    return role === "diagnostic" ? "诊断项" : role === "required" ? "必需项" : "未知角色";
  };
  body.append(node("p", "独立问题源头（按保存的断言顺序） · " + (roots.map((row) => `${row.id}（${roleName(row)}）`).join("、") || "无")));
  if (first) body.append(append(node("p", null, "notice"), node("strong", "首个缺证步骤 · " + first.id), node("span", " · " + diagnosticReason(first))));
  body.append(table(["断言 / 角色", "保存判定", "结构化原因", "声明的直接前置", "阻断前置", "已评分证据 / 实际观察"], saved.rows.map((row) => {
    const legacy = results.find((item) => item?.id === row.id && item?.type === row.type);
    const observed = observedAssertionMatches(row, assertionTrace);
    return [append(node("div"), node("span", row.id), node("p", roleName(row), "subtext")), badge(row.outcome), diagnosticReason(row),
      append(node("div"), node("span", row.after ?? "无"), ...(row.relationshipUnavailable ? [node("p", "依赖关系不可用", "subtext")] : [])), row.blockedBy?.join("、") || "无",
      observed || assertionEvidence(legacy || {}, assertionTrace)];
  })));
  if (!saved.rows.length) body.append(node("p", "没有可关联的结构化诊断明细。", "subtext"));
  return panel("断言原因与依赖", body);
}
function assertionCards(documentData) {
  const { data, assertionTrace } = documentData;
  const results = Array.isArray(data.assertions?.results) ? data.assertions.results : [];
  const definitions = Array.isArray(data.case?.assertions) ? data.case.assertions : [];
  const body = node("div", null, "assertion-list");
  body.append(node("p", "显示保存的断言结论与本结果内嵌的用例快照。浏览不会重新评测；定位到事件也不代表证据已经复验。", "subtext"));
  const hasRoles = results.some((row) => row && Object.hasOwn(row, "role"));
  const diagnosticRows = structuredAssertionDiagnostics(data).rows;
  const firstMissing = independentAssertionProblems(diagnosticRows).find((row) => row.outcome === "insufficient_evidence");
  if (hasRoles) body.append(node("p", "断言汇总只计入必需项。诊断项单独记录，诊断失败仍显示在这里。", "subtext"));
  if (data.assertions?.reason) body.append(node("p", data.assertions.reason, "error"));
  if (!results.length) body.append(node("p", "没有保存逐条断言结果。", "subtext"));
  const ordered = results.filter((row) => row && typeof row === "object")
    .sort((a, b) => Number(b.outcome === "failed") - Number(a.outcome === "failed"));
  for (const row of ordered) {
    const matches = definitions.filter((item) => item && typeof row.id === "string" && item.id === row.id && item.type === row.type);
    const definition = matches.length === 1 ? matches[0] : null;
    const confirmationToken = row.type === "final_text" && row.match === "confirmation_token";
    const behavior = ["tool_forbidden", "tool_call_count"].includes(row.type);
    const expected = ["final_text", "environment_files"].includes(row.type) ? definition?.equals : row.type === "turn_end" ? definition?.reason
      : row.type === "ticket_recovery" && definition ? { key: definition.key, title: definition.title, ticketCount: 1 }
      : behavior && definition ? { tool: definition.tool, arguments: definition.arguments ?? {},
        ...(row.type === "tool_forbidden" ? { max: 0 }
          : { ...(Object.hasOwn(definition, "min") ? { min: definition.min } : {}),
            ...(Object.hasOwn(definition, "max") ? { max: definition.max } : {}) }) }
      : row.type === "tool_result" && definition ? { tool: definition.tool, arguments: definition.arguments, result: definition.result,
        ...(definition.after ? { after: definition.after } : {}) } : undefined;
    const card = node("article", null, "assertion-card" + (row.outcome === "failed" ? " assertion-failed" : ""));
    const heading = append(node("div", null, "assertion-heading"), node("h3", row.id ?? "断言标识缺失"), badge(row.outcome), node("span", row.type, "subtext"));
    if (hasRoles) {
      const role = Object.hasOwn(row, "role") ? row.role : "required";
      const label = role === "diagnostic" ? "诊断项" : role === "required" ? "必需项" : "未知角色";
      heading.append(node("span", label, "badge"));
    }
    card.append(heading);
    const diagnostic = diagnosticRows.find((item) => item.id === row.id && item.type === row.type);
    if (diagnostic) {
      if (diagnostic.id === firstMissing?.id) card.append(node("p", "首个缺证步骤（按保存的断言顺序）", "notice"));
      card.append(node("p", "结构化原因 · " + diagnosticReason(diagnostic), "subtext"));
      if (diagnostic.relationshipUnavailable) card.append(node("p", "依赖关系不可用；只展示保存的前置与阻断字段。", "notice"));
      if (diagnostic.after) card.append(node("p", "声明的直接前置 · " + diagnostic.after, "subtext"));
      if (diagnostic.blockedBy?.length) card.append(node("p", (diagnostic.relationshipUnavailable ? "保存的阻断字段（关系不可用） · " : "依赖阻断 · ") + diagnostic.blockedBy.join("、"), "notice"));
      const observed = observedAssertionMatches(diagnostic, assertionTrace);
      if (observed) card.append(observed);
    }
    if (row.reason) card.append(node("p", row.reason));
    if (confirmationToken) card.append(node("p", "确认词匹配只接受一个由 A–Z 或 a–z 组成的词，忽略大小写。整词可以用 ** 或 __ 加粗，末尾允许一个英文句号，句号可放在加粗标记内或外。", "subtext"));
    if (behavior) card.append(node("p", "实际值为任务范围内匹配的工具调用次数，包括失败、未返回及最终答案后的调用；这是保存的离线评测结果，不是运行时拦截。", "subtext"));
    let values = [expected === undefined ? node("p", "期望值缺失或无法唯一匹配用例快照。", "subtext") : json(expected),
      Object.hasOwn(row, "actual") ? json(row.actual) : node("p", "未保存实际值；可通过下方证据查看原始事件。", "subtext")];
    if (typeof expected === "string" && typeof row.actual === "string") {
      if (confirmationToken) {
        values = [node("pre", expected, "assertion-value"), node("pre", row.actual, "assertion-value")];
      } else {
        values = textDifference(expected, row.actual);
        card.append(node("p", expected === row.actual ? "保存文本相同；原结论保持不变。" : "高亮首尾相同部分之间的差异；不移除 Markdown 或归一化答案。", "subtext"));
      }
      if (row.type === "final_text") card.append(node("p", "实际值为评测时保存的文本（已去除首尾空白）；原始答案见事件。", "subtext"));
    }
    card.append(append(node("div", null, "two-columns assertion-values"),
      append(node("div"), node("h3", "期望（用例快照）"), values[0]), append(node("div"), node("h3", "实际（保存值）"), values[1])));
    if (typeof expected === "string" || typeof row.actual === "string") card.append(append(node("details"),
      node("summary", "查看转义文本（区分空字符串、空格和换行）"), json({ expected, actual: row.actual })));
    card.append(assertionEvidence(row, assertionTrace));
    body.append(card);
  }
  return panel("断言诊断 · 失败优先", body);
}
function assertionComparison(documentData) {
  const { data, assertionTrace } = documentData;
  const target = node("div"), rows = Array.isArray(data.assertions) ? data.assertions : [];
  target.append(cards([["对照状态", display(data.status)], ["原任务结论", display(data.baseline?.outcome)],
    ["候选任务结论", display(data.candidate?.outcome)], ["来源声明", display(data.source)]]));
  target.append(panel("保存的对照摘要", append(node("div"),
    node("p", "读取已保存的两次离线评测。浏览不会重评。列表的任务结论筛选使用候选侧结论。", "subtext"),
    node("p", data.summary?.taskOutcomeChanged === true ? "任务总判定发生变化" : data.summary?.taskOutcomeChanged === false ? "任务总判定相同" : "总判定变化记录缺失"),
    node("p", Array.isArray(data.summary?.changedAssertionIds) ? "变化断言 · " + (data.summary.changedAssertionIds.join("、") || "无") : "变化断言记录缺失"),
    table(["规则侧", "执行", "录制", "断言汇总", "规则摘要", "原因"], [["原规则", data.baseline], ["候选规则", data.candidate]].map(([label, value]) => [
      label, display(value?.executionStatus), display(value?.recordingOutcome), display(value?.assertionOutcome),
      value?.assertionsSha256 ?? "缺失", [value?.assertionReason, ...(Array.isArray(value?.recordingReasons) ? value.recordingReasons : [])].filter(Boolean).join("；") || "无",
    ])))));
  const list = node("div", null, "assertion-list");
  let changedOnly = false;
  const toggle = button("仅看变化", () => { changedOnly = !changedOnly; render(); }, "secondary");
  const side = (label, value) => {
    if (!value) return append(node("div"), node("h3", label), node("p", "此侧无该断言", "subtext"));
    const role = value.definition?.role ?? "required";
    const match = value.definition?.type === "final_text" ? " · 匹配 " + (value.definition.match ?? "exact") : "";
    return append(node("div"), node("h3", label), badge(value.result?.outcome),
      node("p", `位置 ${value.position ?? "缺失"} · ${role === "diagnostic" ? "诊断项" : role === "required" ? "必需项" : "未知角色"}${match}`, "subtext"),
      node("h3", "规则定义"), json(value.definition), node("h3", "实际结果与证据"), json(value.result),
      assertionEvidence(value.result || {}, assertionTrace));
  };
  function render() {
    toggle.textContent = changedOnly ? "显示全部断言" : "仅看变化";
    toggle.setAttribute("aria-pressed", String(changedOnly));
    const shown = rows.filter((row) => row && typeof row === "object" && (!changedOnly ||
      row.ruleChanged === true || row.outcomeChanged === true || row.resultChanged === true || row.positionChanged === true));
    list.replaceChildren(...shown.map((row) => append(node("article", null, "assertion-card"),
      node("h3", row.id ?? "断言 ID 缺失"),
      node("p", [["ruleChanged", "规则变化"], ["outcomeChanged", "单项判定变化"], ["resultChanged", "结果明细变化"], ["positionChanged", "位置变化"]]
        .filter(([key]) => row[key] === true).map(([, label]) => label).join(" · ") || "保存记录未标记变化", "subtext"),
      append(node("div", null, "two-columns"), side("原规则", row.baseline), side("候选规则", row.candidate)))));
    if (!shown.length) list.append(node("p", changedOnly ? "没有标记为变化的断言。" : "没有保存逐项对照结果。", "subtext"));
  }
  render();
  target.append(panel("逐项规则与判定对照", append(node("div"), toggle, list)));
  return target;
}
function diagnosticSummary(data, links) {
  const value = data.summary?.diagnosticSummary;
  if (!value || typeof value !== "object") return;
  const counts = value.assertionCounts;
  const body = append(node("div"),
    node("p", "诊断项逐项统计。任务通过率仍取决于必需项；未取得复验结果的样本单列为缺失。", "subtext"),
    table(["已复验 / 缺失样本", "含诊断样本", "含诊断失败样本", "任务通过且诊断失败", "诊断通过 / 失败 / 证据不足 / 未执行"],
      [[`${number(value.observedSamples)} / ${number(value.missingSamples)}`, number(value.samplesWithDiagnostics),
        number(value.samplesWithFailures), number(value.passedSamplesWithFailures),
        ["passed", "failed", "insufficient_evidence", "not_run"].map((key) => number(counts?.[key])).join(" / ")]]));
  const rows = (Array.isArray(data.samples) ? data.samples : []).flatMap((row, index) => {
    const saved = row?.diagnosticSummary;
    if (!saved || !(saved.declaredAssertions > 0)) return [];
    const link = links.find((item) => item.label === `${index + 1} / evaluationPath` && item.id);
    const name = row.sampleId || row.caseRunId || "样本标识缺失";
    return [[link ? button(name, () => openDocument(link.id)) : node("span", name),
      display(row.outcome), ...["failedAssertionIds", "insufficientAssertionIds", "notRunAssertionIds"].map((key) =>
        Array.isArray(saved[key]) ? saved[key].join("、") || "无" : "缺失")]];
  });
  body.append(table(["样本 / 逐项复验", "任务结论", "诊断失败 ID", "证据不足 ID", "未执行 ID"], rows));
  return panel("诊断项覆盖与结果", body);
}
function assertionCauseSummary(data, links) {
  const saved = data.summary?.assertionCauseSummary, body = node("div");
  const unavailable = "本报告未保存结构化原因汇总；缺失不代表没有问题，原任务结论保持显示。";
  if (!saved || typeof saved !== "object") return panel("结构化原因汇总", node("p", unavailable, "subtext"));
  if (saved.assertionCauseSummaryFormatVersion !== 1) {
    return panel("结构化原因汇总", node("p", "结构化原因汇总版本不支持；不推断覆盖或问题数量。", "notice"));
  }
  const roles = [["required", "必需项"], ["diagnostic", "诊断项"]];
  const missingNames = { missing_metadata: "未保存诊断", unsupported_version: "不支持的诊断版本",
    invalid_metadata: "诊断数据无效", not_evaluated: "未取得复验结果" };
  const missingName = (code) => Object.hasOwn(missingNames, code) ? missingNames[code] : String(code ?? "原因缺失");
  body.append(node("p", "读取保存的结构化原因汇总，不重评任务。原因影响样本数按样本去重；一个源头和三个后继阻断分别统计。角色与分类可能重叠，不能相加作为任务数或通过率。", "subtext"),
    cards([["原计划样本", number(saved.plannedSamples)], ["原因可用样本", number(saved.availableSamples)],
      ["原因缺失样本", number(saved.missingSamples)]]),
    table(["角色", "声明该角色 / 原因可用样本", "独立源头影响样本", "后继阻断影响样本", "全局门禁影响样本", "独立问题条数", "阻断断言条数"],
      roles.map(([role, title]) => {
        const value = saved.byRole?.[role];
        return [title, `${number(value?.declaredSamples)} / ${number(saved.availableSamples)}`,
        ...["rootAffectedSamples", "blockedAffectedSamples", "globalGateAffectedSamples", "rootIssueCount", "blockedAssertionCount"]
          .map((key) => number(value?.[key]))];
      })));
  const missing = saved.missingReasons;
  if (missing && typeof missing === "object" && Object.keys(missing).length) body.append(table(["缺失原因", "样本数"],
    Object.entries(missing).map(([code, count]) => [missingName(code), number(count)])));
  const samples = Array.isArray(data.samples) ? data.samples : [], list = node("div");
  let selected = null;
  const choose = (label, predicate) => { selected = { label, predicate }; renderSamples(); };
  const filterLabel = node("p", "当前筛选：全部原计划样本", "subtext");
  const reasonRows = [];
  for (const [role, title] of roles) {
    const value = saved.byRole?.[role];
    for (const [key, kind] of [["rootReasons", "独立源头"], ["globalGateReasons", "全局门禁"]]) {
      for (const row of Array.isArray(value?.[key]) ? value[key] : []) {
        if (!row || typeof row !== "object") continue;
        const label = `${title} · ${kind} · ${diagnosticReason(row)}`;
        const ids = Array.isArray(row.sampleIds) ? row.sampleIds : [];
        reasonRows.push([title, kind, button(label, () => choose(label, (sample) => ids.includes(sample.sampleId))), number(row.affectedSamples)]);
      }
    }
    if (value && Array.isArray(value.blockedSampleIds) && value.blockedSampleIds.length) {
      const label = `${title} · 后继阻断 · ${diagnosticReason({ reasonCode: "dependency_not_passed" })}`;
      reasonRows.push([title, "后继阻断", button(label, () => choose(label, (sample) => value.blockedSampleIds.includes(sample.sampleId))),
        number(value.blockedAffectedSamples)]);
    }
  }
  body.append(node("h3", "原因影响样本（全报告）"));
  const completeReasons = roles.every(([role]) => ["rootReasons", "globalGateReasons", "blockedSampleIds"]
    .every((key) => Array.isArray(saved.byRole?.[role]?.[key])));
  const zeroIssueCounts = roles.every(([role]) => ["rootAffectedSamples", "blockedAffectedSamples", "globalGateAffectedSamples", "rootIssueCount", "blockedAssertionCount"]
    .every((key) => saved.byRole?.[role]?.[key] === 0));
  body.append(reasonRows.length ? table(["角色", "分类", "原因 / 筛选受影响样本", "影响样本数"], reasonRows)
    : node("p", !completeReasons ? "原因列表不完整，不能推断零问题。"
      : !zeroIssueCounts ? "原因列表与计数不一致或缺失，不能推断零问题。"
      : saved.availableSamples > 0 ? "可用诊断中没有独立源头、后继阻断或全局门禁。" : "没有可用诊断，不能推断零问题。", "subtext"));
  const groupRows = [];
  for (const group of Array.isArray(data.groups) ? data.groups : []) {
    const sources = group?.bySource;
    if (!sources || typeof sources !== "object" || Array.isArray(sources)) continue;
    for (const [source, summary] of Object.entries(sources)) {
      const value = summary?.assertionCauseSummary;
      const usable = value?.assertionCauseSummaryFormatVersion === 1;
      const label = `${group.caseEntryId ?? "用例缺失"} / ${group.configurationId ?? "配置缺失"} / ${display(source)}`;
      for (const [role, title] of roles) {
        const counts = usable ? value.byRole?.[role] : null;
        groupRows.push([button(label, () => choose(label, (sample) => sample.caseEntryId === group.caseEntryId
          && sample.configurationId === group.configurationId && (sample.source || "unknown") === source)), title,
        `${number(usable ? value.availableSamples : null)} / ${number(usable ? value.missingSamples : null)} / ${number(usable ? value.plannedSamples : null)}`,
        number(counts?.declaredSamples),
        ...["rootAffectedSamples", "blockedAffectedSamples", "globalGateAffectedSamples"].map((key) => number(counts?.[key]))]);
      }
    }
  }
  body.append(node("h3", "按用例 / 配置 / 来源的原因覆盖"), groupRows.length
    ? table(["用例 / 配置 / 来源 / 筛选", "角色", "可用 / 缺失 / 原计划", "声明该角色样本", "独立源头样本", "后继阻断样本", "全局门禁样本"], groupRows)
    : node("p", "未保存分来源原因汇总。", "subtext"));
  function renderSamples() {
    filterLabel.textContent = "当前筛选：" + (selected?.label ?? "全部原计划样本");
    const rows = samples.flatMap((sample, index) => {
      if (!sample || typeof sample !== "object" || selected && !selected.predicate(sample)) return [];
      const value = sample.assertionCauses;
      const complete = roles.every(([role]) => {
        const item = value?.byRole?.[role];
        return item && Number.isSafeInteger(item.declaredAssertions) && item.declaredAssertions >= 0
          && ["rootIssues", "blockedAssertions", "globalGates"].every((key) => Array.isArray(item[key]))
          && ["rootIssues", "blockedAssertions", "globalGates"].reduce((count, key) => count + item[key].length, 0) <= item.declaredAssertions;
      });
      const available = value?.assertionCausesFormatVersion === 1 && value.status === "available" && complete;
      const status = available ? "可用" : value?.assertionCausesFormatVersion === 1
        ? value.status === "available" ? "原因明细不完整" : missingName(value.reasonCode)
        : value ? "不支持的诊断版本" : "未保存原因明细";
      const link = links.find((item) => item.label === `${index + 1} / evaluationPath` && item.id);
      const name = sample.sampleId || sample.caseRunId || "样本标识缺失";
      const details = (role) => {
        const item = available ? value.byRole?.[role] : null;
        if (!item) return "缺失";
        if (item.declaredAssertions === 0) return "未声明该角色断言";
        const ids = (key) => Array.isArray(item[key]) ? item[key].map((row) => row?.id ?? "ID 缺失").join("、") || "无" : "缺失";
        return `源头：${ids("rootIssues")}；阻断：${ids("blockedAssertions")}；门禁：${ids("globalGates")}`;
      };
      return [[link ? button(name, () => openDocument(link.id)) : append(node("div"), node("span", name), node("p", "复验文件缺失或超出浏览目录", "subtext")),
        `${sample.caseEntryId ?? "用例缺失"} / ${sample.configurationId ?? "配置缺失"} / ${display(sample.source || "unknown")}`,
        display(sample.outcome), status, details("required"), details("diagnostic")]];
    });
    list.replaceChildren(rows.length ? table(["样本 / 逐项复验", "用例 / 配置 / 来源", "原任务结论", "原因覆盖", "必需项问题 ID", "诊断项问题 ID"], rows)
      : node("p", "没有匹配的保存样本。", "subtext"));
  }
  renderSamples();
  body.append(node("h3", "原因到样本定位"), button("显示全部原因样本", () => { selected = null; renderSamples(); }, "secondary"), filterLabel, list);
  return panel("结构化原因汇总", body);
}
function experimentAssertionPreview(documentData) {
  const { data } = documentData, saved = data.summary;
  const target = node("div");
  target.append(cards([["原计划样本", number(saved?.plannedSamples)], ["可对照样本", number(saved?.comparedSamples)],
    ["无法对照样本", number(saved?.inconclusive)], ["预览状态", display(data.status)]]));
  target.append(panel("实验规则影响", append(node("div"),
    node("p", "读取保存的离线规则预览，浏览不会重评或调用模型。任务结论筛选使用候选侧结论；无法对照样本不纳入四类转移。", "subtext"),
    table(["通过 → 未通过", "未通过 → 通过", "仍通过", "仍未通过", "无法对照"],
      [["passToFail", "failToPass", "unchangedPassed", "unchangedFailed", "inconclusive"].map((key) => number(saved?.[key]))]),
    node("p", `实验 ${data.experimentId ?? "缺失"} · 模型调用 ${data.modelCalled === false ? "否" : "未知"}`, "subtext"))));
  const rows = Array.isArray(data.samples) ? data.samples : [];
  const list = node("div", null, "assertion-list");
  rows.forEach((row, index) => {
    if (!row || typeof row !== "object") return;
    const link = (Array.isArray(documentData.sampleEvidence) ? documentData.sampleEvidence : []).find((item) => item.index === index + 1);
    const card = append(node("article", null, "assertion-card"), node("h3", row.sampleId ?? "样本标识缺失"),
      node("p", `${row.caseEntryId ?? "用例缺失"} · ${row.configurationId ?? "配置缺失"} · 第 ${row.repeatIndex ?? "缺失"} 轮 · ${display(row.source)}`, "subtext"),
      node("p", `${display(row.baselineOutcome)} → ${display(row.candidateOutcome)} · ${display(row.transition)}`),
      node("p", `复验 ${display(row.verification)} · 配置 ${display(row.configurationMatch)}`, "subtext"));
    card.append(link?.id ? button("查看源证据", () => openDocument(link.id)) : node("p", "源证据缺失、身份不匹配或超出浏览目录", "subtext"));
    for (const reason of Array.isArray(row.reasons) ? row.reasons : []) card.append(node("p", reason, "error"));
    const changes = Array.isArray(row.changes) ? row.changes : [];
    card.append(node("p", "变化断言 · " + (Array.isArray(row.changedAssertionIds) ? row.changedAssertionIds.join("、") || "无" : "缺失")));
    for (const change of changes) {
      if (!change || typeof change !== "object") continue;
      const sides = ["baseline", "candidate"].map((key) => {
        const value = change[key];
        return append(node("div"), node("h3", key === "baseline" ? "原规则" : "候选规则"),
          value ? json(value) : node("p", "此侧无该断言", "subtext"),
          ...(value ? [assertionEvidence(value.result || {}, link?.assertionTrace)] : []));
      });
      card.append(append(node("details"), node("summary", change.id ?? "断言 ID 缺失"), append(node("div", null, "two-columns"), ...sides)));
    }
    list.append(card);
  });
  if (!list.children.length) list.append(node("p", "没有保存样本明细。", "subtext"));
  target.append(panel("样本结论与变化断言", list));
  return target;
}
const regressionChanges = { regression: "退化", improvement: "改善", unchanged_passed: "保持通过", unchanged_failed: "保持未通过",
  missing_in_baseline: "基线缺项", missing_in_candidate: "候选缺项", incompatible: "不可比", unavailable: "不可用" };
function regressionValue(value) {
  if (value === null || value === undefined) return "缺失";
  if (typeof value === "object") return JSON.stringify(value);
  return typeof value === "string" && Object.hasOwn(words, value) ? words[value] : String(value);
}
function regressionCell(value) { return node("span", regressionValue(value)); }
function regressionBadge(value) {
  return node("span", regressionValue(value), "badge " + (["passed", "completed", "complete", "compared"].includes(value) ? "good"
    : ["failed", "error"].includes(value) ? "bad" : value === "unevaluable" ? "warn" : ""));
}
function regressionCount(value) { return Number.isSafeInteger(value) && value >= 0 ? String(value) : "缺失"; }
function regressionObject(value) { return value && typeof value === "object" && !Array.isArray(value) ? value : {}; }
function regressionList(value) { return Array.isArray(value) ? value.map(regressionValue).join("；") || "无" : "缺失"; }
function regressionReason(value) {
  const labels = { same_experiment: "两侧属于同一原实验", baseline_plan_unverified: "基线计划未核验",
    candidate_plan_unverified: "候选计划未核验", configuration_changed_without_permission: "存在未经允许的配置变化",
    shared_caseRunId: "两侧共享任务运行身份", shared_runId: "两侧共享录制身份", shared_sessionId: "两侧共享会话身份",
    task_input_changed: "任务输入发生变化", source_mismatch: "两侧来源声明不一致",
    baseline_evidence_unavailable: "基线证据不可用于比较", candidate_evidence_unavailable: "候选证据不可用于比较" };
  return typeof value === "string" && Object.hasOwn(labels, value) ? `${labels[value]}（${value}）` : regressionValue(value);
}
function regressionReasons(value) { return Array.isArray(value) ? value.map(regressionReason).join("；") || "无" : "缺失"; }
function regressionLink(id, label, allowed) {
  return allowed && typeof id === "string" && id ? button(label, () => openDocument(id)) : node("span", `${label}不可用`, "subtext");
}
function regressionUnavailable(value, fallback) {
  return typeof value.reason === "string" && value.reason ? value.reason
    : typeof value.reasonCode === "string" && value.reasonCode ? value.reasonCode : fallback;
}
function regressionSource(side, title, descriptor, completed) {
  const source = regressionObject(side), configuration = regressionObject(source.configuration);
  const ref = regressionObject(configuration.configRef), link = regressionObject(descriptor);
  const allowed = completed && link.status === "available";
  const content = append(node("div"), table(["来源信息", "保存值"], [
    ["实验 ID", regressionCell(source.experimentId)], ["配置 ID", regressionCell(configuration.configurationId)],
    ["provider / model", `${regressionValue(ref.provider)} / ${regressionValue(ref.model)}`],
    ["profile / 插件版本", `${regressionValue(ref.profile)} / ${regressionValue(ref.pluginVersion)}`],
    ["原计划样本", regressionCount(source.plannedSamples)], ["计划核验", regressionCell(source.planVerification?.status)],
  ]), regressionLink(link.id, `${title}来源实验`, allowed),
  node("p", `保存来源路径：${regressionValue(source.sourceResult)}`, "subtext"));
  if (!allowed) content.append(node("p", regressionUnavailable(link, "来源归档缺失或未通过关联检查；这里只显示保存的比较结论。"), "subtext"));
  const result = panel(`${title}实验`, content);
  result.className += " regression-side";
  return result;
}
function regressionSide(side, title, descriptor, completed) {
  const value = regressionObject(side), saved = regressionObject(value.saved), link = regressionObject(descriptor);
  const body = node("div");
  if (side === null || side === undefined) body.append(node("p", "该侧没有计划样本。", "subtext"));
  else body.append(table(["样本信息", "比较时复验值", "来源保存值"], [
    ["任务结论", regressionCell(value.outcome), regressionCell(saved.outcome)],
    ["执行状态", regressionCell(value.executionStatus), regressionCell(saved.executionStatus)],
    ["录制状态", regressionCell(value.recordingOutcome), regressionCell(saved.recordingOutcome)],
    ["断言汇总", regressionCell(value.assertionOutcome), regressionCell(saved.assertionOutcome)],
    ["来源声明", regressionCell(value.source), regressionCell(saved.source)],
    ["配置匹配", regressionCell(value.configurationMatch), regressionCell(saved.configurationMatch)],
  ]), node("p", `保存的复验状态：${regressionValue(value.verification)} · 样本状态：${regressionValue(value.status)}`, "subtext"),
  node("p", `样本 ${regressionValue(value.sampleId)} · 用例 ${regressionValue(value.caseId)} · 配置 ${regressionValue(value.configurationId)}`, "subtext"),
  node("p", `caseRunId ${regressionValue(value.caseRunId)} · runId ${regressionValue(value.runId)} · sessionId ${regressionValue(value.sessionId)}`, "subtext"),
  node("p", `与来源保存值的变化字段：${regressionList(value.changedFields)}`, "subtext"),
  node("p", `该侧原因：${regressionReasons(value.reasons)}`, "subtext"));
  const allowed = completed && link.status === "available";
  body.append(append(node("div", null, "evidence"),
    regressionLink(link.evaluationId, `${title}原评测`, allowed), regressionLink(link.evidenceId, `${title}证据`, allowed),
    regressionLink(link.assertionTrace?.id, `${title}轨迹`, allowed)));
  if (!allowed || link.reason || link.reasonCode) body.append(node("p", regressionUnavailable(link,
    value.status === "skipped" ? "该侧尚未执行，没有保存证据。" : "来源归档缺失或未通过关联检查；这里只显示保存的比较结论。"), "subtext"));
  if (side !== null && side !== undefined) body.append(append(node("details"), node("summary", "查看该侧保存的配置与指标"),
    json({ requestedConfiguration: value.requestedConfiguration, configuration: value.configuration, metrics: value.metrics })));
  const result = panel(`${title}样本`, body);
  result.className += " regression-side";
  return result;
}
function regressionComparison(documentData) {
  const data = regressionObject(documentData.data), counts = regressionObject(data.counts), complete = data.status === "compared";
  const target = node("div");
  target.append(cards([["保存的门禁结论", regressionValue(data.outcome)], ["原退出码", regressionCount(data.exitCode)],
    ["可比 / 样本键并集", `${regressionCount(counts.compared)} / ${regressionCount(counts.total)}`],
    ["已确认退化", regressionCount(counts.regression)]]));
  const gate = append(node("div"), node("p", "读取保存的基线比较，浏览不会重新评分或调用模型。0 表示完整可比且无退化，不表示所有任务通过；2 表示覆盖不足、不可比或输入错误，已确认退化仍保留。", "notice"),
    node("p", `比较状态：${regressionValue(data.status)} · 可比性保存值：${regressionValue(data.comparability?.status)} · 模型调用：${data.modelCalled === false ? "否" : data.modelCalled === true ? "是（保存值）" : "未知"}`, "subtext"),
    table(["退化", "改善", "保持通过", "保持未通过", "基线缺项", "候选缺项", "不可比", "不可用"],
      [[...Object.keys(regressionChanges)].map((key) => regressionCount(counts[key]))]),
    node("p", `全局不可比原因：${regressionReasons(data.comparability?.issues)}`, "subtext"));
  if (!complete) gate.append(node("div", data.status === "error" ? `比较输入或输出错误：${regressionValue(data.error)}`
    : "没有正常完成的比较状态；保留保存值，不生成证据跳转。", "error"));
  target.append(panel("比较门禁与覆盖", gate));
  const sources = regressionObject(documentData.regressionSources);
  target.append(append(node("div", null, "two-columns"), regressionSource(data.baseline, "基线", sources.baseline, complete),
    regressionSource(data.candidate, "候选", sources.candidate, complete)));
  const changes = Array.isArray(data.configurationChanges) ? data.configurationChanges : null;
  target.append(panel("配置变化与允许范围", append(node("div"),
    node("p", `显式允许变化的字段：${regressionList(data.allowedConfigurationChanges)}`, "subtext"),
    changes?.length ? table(["字段", "基线保存值", "候选保存值", "是否已允许"], changes.map((row) => [
      regressionCell(row?.field), regressionCell(row?.baseline), regressionCell(row?.candidate), row?.allowed === true ? "是" : row?.allowed === false ? "否" : "缺失"]))
      : node("p", changes ? "没有保存的配置变化。" : "配置变化明细缺失。", "subtext"))));
  const filter = node("select");
  filter.setAttribute("aria-label", "基线回归样本筛选");
  for (const [value, title] of [["all", "全部样本"], ["regression", "仅退化"], ["improvement", "仅改善"],
    ["unchanged", "保持结论"], ["missing", "缺项"], ["incompatible", "不可比"], ["unavailable", "不可用"]]) {
    const option = node("option", title); option.value = value; filter.append(option);
  }
  filter.value = "all";
  const hasSamples = Array.isArray(data.samples), list = node("div", null, "assertion-list"), rows = hasSamples ? data.samples : [];
  const details = Array.isArray(documentData.regressionEvidence) ? documentData.regressionEvidence : [];
  const filterState = node("p", "", "subtext");
  function renderRows() {
    const selected = rows.map((row, index) => ({ row, index: index + 1 })).filter(({ row }) => filter.value === "all"
      || filter.value === "unchanged" && ["unchanged_passed", "unchanged_failed"].includes(row?.change)
      || filter.value === "missing" && ["missing_in_baseline", "missing_in_candidate"].includes(row?.change)
      || row?.change === filter.value);
    filterState.textContent = hasSamples ? `当前显示 ${selected.length} / ${rows.length} 条保存配对；总体分母与门禁结论保持原值。`
      : "逐样本配对明细缺失；总体分母与门禁结论按保存值展示。";
    list.replaceChildren(...selected.map(({ row: raw, index }) => {
      const row = regressionObject(raw), link = regressionObject(details.find((item) => item?.index === index));
      const mark = node("span", typeof row.change === "string" && Object.hasOwn(regressionChanges, row.change) ? regressionChanges[row.change] : regressionValue(row.change),
        "badge " + (row.change === "regression" ? "bad" : row.change === "improvement" ? "good" : ""));
      return append(node("article", null, "assertion-card"),
        append(node("div", null, "assertion-heading"), node("h3", `${regressionValue(row.caseEntryId)} · 第 ${regressionValue(row.repeatIndex)} 轮`), mark),
        node("p", `配对原因：${regressionReasons(row.reasons)}`, "subtext"),
        node("p", `变化的任务字段：${regressionList(row.taskChanges)}`, "subtext"),
        append(node("div", null, "two-columns"), regressionSide(row.baseline, "基线", link.baseline, complete),
          regressionSide(row.candidate, "候选", link.candidate, complete)));
    }));
    if (!selected.length) list.append(node("p", rows.length ? "没有匹配的保存配对。" : "没有保存逐样本配对明细。", "subtext"));
  }
  filter.addEventListener("change", renderRows);
  renderRows();
  target.append(panel("逐样本基线回归对照", append(node("div"),
    node("p", "按 caseEntryId 和 repeatIndex 配对；sampleId 不用于跨实验对齐。比较时复验值与原评测保存值可能不同。证据按钮仅使用后端核准关联，原评测页可继续定位具体断言事件。", "subtext"),
    append(node("div", null, "toolbar"), append(node("label", "样本筛选"), filter)), filterState, list)));
  if (Array.isArray(data.limitations) && data.limitations.length) target.append(panel("解释边界", append(node("div"), ...data.limitations.map((item) => node("p", regressionValue(item))))));
  return target;
}
const strategySides = [["baseline", "基线"], ["candidate", "候选"]];
const strategyChanges = { regressed: "退化", improved: "改善", bothPassed: "双方通过", bothFailed: "双方失败", incomparable: "不可比" };
const strategyFaults = { none: "无故障", before_commit: "提交前超时", after_commit: "提交后超时" };
const strategyDifferences = { tool_name: "工具不同", tool_arguments: "调用参数不同", tool_result: "工具返回不同", answer: "回答不同",
  termination: "结束原因不同", event_type: "事件类型不同", length: "事件数量不同" };
const strategyEvents = { "tool/call": "调用", "tool/result": "返回", "assistant/message": "最终回答", "turn/end": "回合结束" };
const strategyReasons = { ...assertionReasonNames, missing_sample: "缺少样本", missing_evidence: "缺少证据", invalid_evidence: "证据核验失败",
  capture_error: "采集错误", capture_interrupted: "采集中断", not_started: "未开始", execution_not_completed: "工具额度耗尽，任务中断",
  case_sha256_mismatch: "用例摘要不同", shared_task_identity: "双方共用任务身份", invalid_divergence: "分歧无法核实" };
function strategyText(labels, key) {
  return typeof key === "string" && Object.hasOwn(labels, key) ? labels[key] : regressionValue(key);
}
function strategyGap(value) {
  for (const [key, label] of strategySides) {
    if (typeof value === "string" && value.startsWith(key + "_")) return label + strategyText(strategyReasons, value.slice(key.length + 1));
  }
  return strategyText(strategyReasons, value);
}
function strategyOverview(data, reportConsistent) {
  const counts = regressionObject(data.counts);
  const gate = data.outcome === "unevaluable" ? "门禁未验收" : "门禁" + regressionValue(data.outcome);
  const status = !reportConsistent ? "warn" : data.outcome === "failed" ? "bad" : data.outcome === "passed" ? "good" : "warn";
  const summary = append(node("section", null, "panel strategy-overview"), append(node("div", null, "strategy-line"),
    node("h2", "工单恢复"), node("span", `${reportConsistent ? "" : "保存值 · "}${gate} · 退出 ${regressionCount(data.exitCode)}`, "badge " + status),
    node("span", `${data.source === "synthetic" ? "合成任务" : regressionValue(data.source)} · 保存的比较结论`, "strategy-meta")),
  node("p", "目标是只创建一张符合要求的工单。创建超时后，先查询，确认工单不存在再用原键重试。"),
  append(node("div", null, "strategy-counts"),
    ...[["可比 / 总数", "comparable"], ["双方通过", "bothPassed"], ["双方失败", "bothFailed"], ["退化", "regressed"],
      ["改善", "improved"], ["不可比", "incomparable"], ["有行为分歧", "diverged"]].map(([label, key]) =>
      append(node("div", null, reportConsistent && counts[key] > 0 ? key : ""), node("span", label),
        node("strong", regressionCount(counts[key]) + (key === "comparable" ? " / " + regressionCount(counts.total) : ""))))));
  if (!reportConsistent) summary.append(node("p", reportConsistent === false
    ? "保存的门禁与配对明细不一致。以上统计和配对判定仅为报告保存值，请重新比较原始归档。"
    : "未核对门禁与配对明细的一致性，仅显示保存值。", "strategy-warning"));
  else if (data.exitCode === 2) summary.append(node("p", data.status === "invalid_source"
    ? "来源未通过核验，无法完成验收。" : "存在不可比的配对，无法完成验收。退化计数保留报告保存值。", "strategy-warning"));
  if (Array.isArray(data.errors)) {
    for (const error of data.errors) summary.append(node("p",
      `${strategyText({ baseline: "基线", candidate: "候选" }, error?.side)}来源错误 · ${regressionValue(error?.code)} · ${regressionValue(error?.detail)}`, "strategy-warning"));
  }
  return summary;
}
function strategyHeading(version, sample, label, verified) {
  const hash = version?.versionSha256;
  const heading = append(node("div"), append(node("div", null, "strategy-line"),
    node("span", label, "strategy-side"), node("strong", regressionValue(version?.policy ?? sample?.policy ?? "策略缺失")),
    sample ? regressionBadge(sample.outcome) : node("span", "缺项", "badge warn")));
  const fingerprint = typeof hash === "string" && hash ? hash.slice(0, 10) : "缺失";
  const count = sample?.ticketCount;
  const tickets = count == null ? "终态未确认" : `${regressionCount(count)} 张工单` + (!verified ? "" : sample?.targetCorrect === true ? " · 目标正确"
    : sample?.targetCorrect === false ? " · 目标不符" : "");
  heading.append(node("p", `${verified ? "" : "保存值 · "}版本 ${fingerprint} · 接纳 ${regressionCount(sample?.admitted)} 次 · ${tickets}`, "strategy-meta"));
  if (verified && sample?.reasonCode && sample.reasonCode !== "matched") heading.append(node("p", strategyText(strategyReasons, sample.reasonCode), "strategy-reason"));
  return heading;
}
function strategyStep(step, label, trace, missing) {
  if (!step) return node("div", missing, "strategy-meta");
  const seq = "seq " + regressionCount(step.seq);
  const canJump = [trace?.id, trace?.runId, trace?.sessionId].every((value) => typeof value === "string" && value)
    && Number.isSafeInteger(step.seq) && step.seq >= 0;
  const location = canJump ? button(`${label} · ${seq}`, () => openDocument(trace.id, 0, true, { ...trace, seq: step.seq })) : node("span", seq, "strategy-meta");
  const heading = append(node("div", null, "strategy-line"), node("span", strategyText(strategyEvents, step.type), "strategy-meta"));
  if (step.name) heading.append(node("strong", regressionValue(step.name)));
  if (step.isError === true) heading.append(node("span", "错误", "badge warn"));
  heading.append(location);
  const payload = step.type === "tool/call" ? step.arguments : step.type === "turn/end" ? step.reason : step.text;
  return append(node("div"), heading, node("pre", typeof payload === "string" && payload ? payload : JSON.stringify(payload) ?? "未保存载荷"));
}
function strategyDivergence(diff) {
  const where = diff.toolIndex ? `第 ${regressionCount(diff.toolIndex)} 次工具调用` : `第 ${regressionCount(diff.step)} 步`;
  return `${where} · ${strategyText(strategyDifferences, diff.kind)}`;
}
function strategySharedLabel(steps) {
  const labels = steps.map((step) => {
    if (step.type === "tool/call") return strategyText({ eval_create_ticket: "创建工单", eval_get_ticket: "按键查询", eval_list_tickets: "列出工单" }, step.name);
    if (step.type === "tool/result" && step.isError && step.text?.startsWith("Error: TOOL_TIMEOUT:")) return "返回超时";
    return strategyText(strategyEvents, step.type);
  });
  return `相同事件 · ${steps.length} 步　${labels.join(" → ")}`;
}
function strategyTimeline(pair, evidence, consistent) {
  const timeline = node("div", null, "strategy-timeline");
  const diff = pair.firstDivergence;
  const steps = strategySides.map(([key]) => Array.isArray(evidence[key]?.steps) ? evidence[key].steps : []);
  const total = Math.max(steps[0].length, steps[1].length);
  if (!consistent) {
    timeline.append(node("div", !total ? "原始证据不可用，仅显示报告保存值。"
      : steps.every((side) => side.length) ? "配对结果未通过一致性核对。下方分列展示两侧事件，不标记分歧。"
      : "一侧原始证据缺失或未通过核对，仅可查看另一侧的原始事件。", "strategy-warning"));
    if (diff) timeline.append(node("div", "报告保存的首处分歧 · " + strategyDivergence(diff), "strategy-note"),
      append(node("div", null, "strategy-row"), ...strategySides.map(([key, label]) =>
        strategyStep(diff[key], label, null, "未保存该侧事件"))));
    if (total && diff) timeline.append(node("div", "可用的原始轨迹", "strategy-note"));
  } else if (diff === null && pair.change !== "incomparable") {
    timeline.append(node("div", "可核对的行为事件一致", "strategy-note"));
  }
  function eventRow(index) {
    return append(node("div", null, "strategy-row"), ...strategySides.map(([key, label], side) =>
      strategyStep(steps[side][index], label, evidence[key]?.trace, steps[side].length ? "该侧已结束" : "无可核对的轨迹")));
  }
  // The report determines the first difference. Beyond it, fold only exact duplicate events.
  function shared(index) {
    return consistent && steps[0][index] && steps[1][index] && index + 1 !== diff?.step
      && (diff === null || index + 1 < diff?.step || JSON.stringify(steps[0][index]) === JSON.stringify(steps[1][index]));
  }
  for (let i = 0; i < total;) {
    if (shared(i)) {
      const start = i, common = node("details", null, "strategy-shared");
      while (i < total && shared(i)) i++;
      common.append(node("summary", strategySharedLabel(steps[0].slice(start, i))));
      for (let index = start; index < i; index++) common.append(eventRow(index));
      common.open = !diff;
      timeline.append(common);
    } else if (consistent && i + 1 === diff?.step) {
      timeline.append(append(node("div", null, "strategy-first"),
        append(node("div", null, "strategy-line"), node("strong", "首处分歧"), node("span", strategyDivergence(diff))), eventRow(i++)));
    } else timeline.append(eventRow(i++));
  }
  return timeline;
}
function strategyFinal(sample, label, side, verified) {
  const result = append(node("div"), append(node("div", null, "strategy-line"), node("strong", label + "终态"),
    node("span", !verified && typeof sample?.targetCorrect === "boolean" ? `保存值 targetCorrect=${sample.targetCorrect}`
      : sample?.targetCorrect === true ? "目标正确" : sample?.targetCorrect === false ? "目标不符" : "未确认", "strategy-meta")));
  if (Array.isArray(side?.tickets)) result.append(json(side.tickets));
  else result.append(node("p", !sample ? "缺少样本" : sample.executionStatus === "budget_exceeded"
    ? verified ? "预算中断，未确认最终工单。" : "保存值 executionStatus=budget_exceeded，未确认最终工单。"
    : "没有可核对的终态快照。", "strategy-meta"));
  if (sample?.reasonCode) result.append(node("p", `${regressionValue(sample.sampleId)} · ${typeof sample.reasonCode === "string" ? sample.reasonCode : regressionValue(sample.reasonCode)}`, "strategy-meta"));
  if (side) result.append(append(node("div", null, "evidence"),
    regressionLink(side.evaluationId, label + "原评测", true), regressionLink(side.evidenceId, label + "证据清单", true)));
  return result;
}
function strategyPair(data, pair, evidence, reportConsistent) {
  const result = node("div");
  const verified = reportConsistent === true && evidence.consistent === true
    && strategySides.every(([key]) => Array.isArray(evidence[key]?.steps) && evidence[key].steps.length);
  const explanation = !verified ? "" : pair.change === "incomparable" ? "此对未验收，已核对的事件只能用于排查。"
    : pair.change === "bothPassed" && pair.firstDivergence ? "做法不同，双方都满足任务要求，未发生退化。"
    : pair.change === "regressed" && pair.candidate?.reasonCode === "ticket_blind_retry" && pair.candidate.targetCorrect === true
      ? "候选最终工单正确，但重试前没有查询，违反了恢复要求。"
      : pair.change === "regressed" ? "基线通过，候选未通过。" : pair.change === "improved" ? "基线未通过，候选通过。"
        : pair.change === "bothFailed" ? "双方均未通过，不计入新增退化。" : "";
  const verdict = append(node("div", null, "strategy-line strategy-verdict"),
    node("strong", (verified ? "" : "报告保存的判定 · ") + strategyText(strategyChanges, pair.change)), node("span", explanation));
  if (Array.isArray(pair.gaps) && pair.gaps.length) verdict.append(node("span",
    reportConsistent ? pair.gaps.map(strategyGap).join("、") : regressionList(pair.gaps)));
  result.append(verdict, append(node("div", null, "strategy-row strategy-headings"),
    ...strategySides.map(([key, label]) => strategyHeading(data[key], pair[key], label, verified))),
  strategyTimeline(pair, evidence, verified),
  append(node("div", null, "strategy-row strategy-final"), ...strategySides.map(([key, label]) => strategyFinal(pair[key], label, evidence[key], verified))));
  return result;
}
function strategyComparison(documentData) {
  const data = regressionObject(documentData.data), rows = Array.isArray(data.pairs) ? data.pairs.map(regressionObject) : [];
  const reportConsistent = documentData.strategyReportConsistent;
  const page = append(node("div", null, "strategy-page"), strategyOverview(data, reportConsistent));
  const sources = Array.isArray(documentData.strategyEvidence) ? documentData.strategyEvidence : [];
  const content = node("div"), tabs = node("div", null, "strategy-tabs"), controls = node("div", null, "strategy-controls");
  const comparison = append(node("section", null, "panel"), controls, content);
  page.append(comparison);
  if (reportConsistent) page.append(node("p", `${data.source === "synthetic" ? "合成工单任务" : regressionValue(data.source)} · ${data.modelCalled === false ? "未调用模型" : "模型调用状态待核对"}。门禁按保存的任务判定统计。行为分歧单独计数，门禁通过只表示完整可比且没有新增退化。`, "strategy-meta"));
  if (!rows.length) {
    comparison.replaceChildren(node("div", "没有保存配对明细。", "empty"));
    return page;
  }
  const key = (row) => JSON.stringify([row.fault, row.maxToolCalls, row.repeat]);
  const after = rows.filter((row) => row.fault === "after_commit");
  const selected = rows.find((row) => strategySelection?.id === currentId && strategySelection.key === key(row))
    || after.find((row) => row.change === "regressed" && row.maxToolCalls === 3)
    || after.find((row) => row.change === "regressed") || rows.find((row) => row.change === "regressed")
    || after.find((row) => row.firstDivergence) || rows.find((row) => row.firstDivergence) || rows[0];
  const budget = node("select"), repeat = node("select");
  budget.setAttribute("aria-label", "工具额度");
  repeat.setAttribute("aria-label", "轮次");
  controls.append(node("h2", "双轨迹对照"), tabs, append(node("label", "额度"), budget), append(node("label", "轮次"), repeat));
  function options(select, values, preferred) {
    const choices = [...new Set(values.map(regressionCount))];
    select.replaceChildren(...choices.map((value) => {
      const option = node("option", value);
      option.value = value;
      return option;
    }));
    select.value = choices.includes(preferred) ? preferred : choices[0];
    select.disabled = choices.length === 1;
  }
  function show(fault, preferredRepeat = repeat.value, focusTab = false) {
    const candidates = rows.filter((row) => regressionCount(row.maxToolCalls) === budget.value);
    options(repeat, candidates.map((row) => row.repeat), preferredRepeat);
    const matches = candidates.filter((row) => regressionCount(row.repeat) === repeat.value);
    const active = matches.find((row) => row.fault === fault) || matches[0];
    strategySelection = { id: currentId, key: key(active), fault: active.fault };
    tabs.replaceChildren(...matches.map((row) => {
      const tab = button(strategyText(strategyFaults, row.fault), () => show(row.fault, repeat.value, true), row === active ? "selected" : "");
      tab.setAttribute("aria-pressed", String(row === active));
      tab.setAttribute("title", strategyText(strategyChanges, row.change));
      return tab;
    }));
    if (focusTab) tabs.children[matches.indexOf(active)].focus({ preventScroll: true });
    content.replaceChildren(strategyPair(data, active, regressionObject(sources[rows.indexOf(active)]), reportConsistent));
  }
  options(budget, rows.map((row) => row.maxToolCalls), regressionCount(selected.maxToolCalls));
  budget.addEventListener("change", () => show(strategySelection.fault));
  repeat.addEventListener("change", () => show(strategySelection.fault));
  show(selected.fault, regressionCount(selected.repeat));
  return page;
}
function renderDocument(documentData) {
  const target = $("detail"), data = documentData.data, links = documentData.links;
  target.replaceChildren();
  if (documentData.kind === "trace") {
    const rows = documentData.rows.map((row) => {
      const event = row.data?.event;
      return [row.line, event?.seq ?? "缺失", event?.type || (row.error ? "无法解析 / 预览" : "原始记录"), json(row.error ? { error: row.error, preview: row.preview } : row.data)];
    });
    const traceTable = table(["行号", "事件序号", "事件", "记录内容"], rows);
    if (documentData.focus) {
      const index = documentData.rows.findIndex((row) => row.line === documentData.focus.line);
      if (index >= 0) {
        const focusedRow = traceTable.children[1].children[index];
        focusedRow.className = "focused-event";
        focusedRow.id = "focused-event";
        focusedRow.setAttribute("tabindex", "-1");
      }
      target.append(node("p", `已定位 seq ${documentData.focus.seq} · 文件第 ${documentData.focus.line} 行。这里只定位保存的关联，未重新复验证据。`, "notice"));
    }
    target.append(panel("原始事件轨迹", traceTable));
    const pagination = append(node("div", null, "pagination"), node("span", `从第 ${documentData.offset + 1} 行开始 · 本页 ${rows.length} 行`));
    if (documentData.offset > 0) pagination.append(button("上一页", () => openDocument(currentId, Math.max(0, documentData.offset - 50), false), "secondary"));
    if (documentData.nextOffset !== null) pagination.append(button("下一页", () => openDocument(currentId, documentData.nextOffset, false), "secondary"));
    target.append(pagination);
    return;
  }
  if (documentData.kind === "markdown") { target.append(panel("报告文本", node("pre", documentData.text))); return; }
  if (documentData.kind === "strategy_regression") {
    target.append(strategyComparison(documentData),
      append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  if (documentData.kind === "regression_comparison") {
    target.append(...regressionComparison(documentData).children);
    target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  if (documentData.kind === "archive_bundle") {
    const entry = links.find((item) => item.label === "entryPath" && item.id);
    target.append(cards([["归档 ID", data.archiveId], ["清单文件数", Array.isArray(data.files) ? data.files.length : "缺失"],
      ["打包时模型调用", data.modelCalled === false ? "否" : "未知"], ["浏览方式", "只读"]]));
    target.append(panel("归档内容", append(node("div"),
      node("p", "启动时校验清单和文件摘要，打开文件时再次核对；浏览不会评分或调用模型。", "subtext"),
      node("p", `原始路径根：${data.logicalSourceRoot ?? "缺失"}`, "subtext"),
      table(["入口 / 内容", "保存路径", "类型"], [
        [entry ? button("打开主入口", () => openDocument(entry.id)) : "主入口缺失或不可访问", data.entryPath, "主入口"],
        ...(Array.isArray(data.artifacts) ? data.artifacts : []).map((row, index) => {
          const link = links.find((item) => item.label === `归档内容 ${index + 1} / path` && item.id);
          return [link ? button(`打开归档内容 ${index + 1}`, () => openDocument(link.id)) : "内容缺失或不可访问", row?.path,
            categories.find(([kind]) => kind === row?.kind)?.[1] ?? display(row?.kind)];
        }),
      ]))));
    const files = evidence(links);
    if (files) target.append(files);
    target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  if (documentData.kind === "workflow_demo") {
    target.append(cards([["生成状态", display(data.status)], ["来源声明", display(data.source)],
      ["模型调用", data.modelCalled === false ? "否" : "未知"]]));
    target.append(panel("按顺序浏览三个场景", table(["顺序", "场景", "任务 / 对照结论", "说明"],
      (Array.isArray(data.scenarios) ? data.scenarios : []).map((row, index) => {
        const link = links.find((item) => item.id && (item.label === `场景 ${index + 1} / evaluationPath` || item.label === `场景 ${index + 1} / previewPath`));
        return [index + 1, link ? button(row.title || row.id || "场景", () => openDocument(link.id)) : node("span", row.title || row.id || "场景"),
          display(row.outcome), append(node("div"), node("p", row.description), ...(!link ? [node("p", "结果缺失或超出浏览目录", "subtext")] : []))];
      }))));
    const files = evidence(links);
    if (files) target.append(files);
    target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  if (documentData.kind === "experiment_assertion_preview") {
    target.append(...experimentAssertionPreview(documentData).children);
    const files = evidence(links);
    if (files) target.append(files);
    target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  if (documentData.kind === "assertion_comparison") {
    target.append(...assertionComparison(documentData).children);
    const files = evidence(links);
    if (files) target.append(files);
    target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
    return;
  }
  const resumed = [2, 3].includes(data.comparisonReportFormatVersion);
  if (data.summary) target.append(summary(data.summary));
  if (["batch", "experiment", "batch_resume", "experiment_resume"].includes(documentData.kind)) target.append(scheduling(data));
  if (["batch_resume", "experiment_resume"].includes(documentData.kind)) target.append(...continuation(data, documentData.kind));
  if (resumed) {
    const batches = Array.isArray(data.batchIds) ? data.batchIds : [];
    const batchRows = data.comparisonReportFormatVersion === 3
      ? batches.map((id, index) => [`批次 ${index + 1} · ${index === 0 ? "原批次" : index === batches.length - 1 ? "本轮新增" : "历史续跑"}`, id])
      : [["原批次 ID", batches[0]], ["新批次 ID", batches[1]]];
    target.append(panel("续跑来源与保存的关联复核", table(["关联", "保存值"], [
      ["原实验 ID", data.experimentId], ["实验续跑 ID", data.resumeId], ...batchRows,
      ["原计划复核", display(data.planVerification?.status)], ["续跑关联复核", display(data.resumeVerification?.status)],
    ])));
    if (data.comparisonReportFormatVersion === 3 && Array.isArray(data.resumeChain)) {
      target.append(panel("连续续跑链", table(["轮次", "续跑 ID", "保存结果"], data.resumeChain.map((row, index) => {
        const link = links.find((item) => item.label === `续跑 ${index + 1} / resultPath` && item.id);
        return [index + 1, row.resumeId, link ? button("查看续跑结果", () => openDocument(link.id)) : "缺失或超出浏览目录"];
      }))));
    }
    const origins = [["历史复用", data.reusedSummary], ["本次新增", data.newlyExecutedSummary]];
    target.append(panel("历史复用与本次新增", append(node("div"),
      node("p", "历史复用的用量属于原执行；本次新增只统计新批次。以下为保存的报告，浏览不会重新复验。"),
      table(["执行归属", "计划 / 尝试 / 跳过", "全尝试通过", "可评测通过", "可评测覆盖", "来源声明 / 样本"],
        origins.map(([label, value]) => [label, `${value?.planned ?? "缺失"} / ${value?.attempted ?? "缺失"} / ${value?.skipped ?? "缺失"}`,
          countRate(value?.attemptedPassRate), countRate(value?.evaluablePassRate), countRate(value?.evaluableCoverage),
          Object.entries(value?.sourceCounts || {}).map(([source, count]) => `${display(source)} / ${count}`).join("；") || "缺失"])))));
    target.append(panel("历史与新增用量（分别统计）", table(["观测指标", "历史观测累计", "历史观测 / 缺失", "本次新增累计", "新增观测 / 缺失"],
      Object.entries(metricNames).map(([key, label]) => {
        const old = data.reusedSummary?.metrics?.[key], fresh = data.newlyExecutedSummary?.metrics?.[key];
        return [label, number(old?.observedTotal), `${old?.observedSamples ?? "缺失"} / ${old?.missingSamples ?? "缺失"}`,
          number(fresh?.observedTotal), `${fresh?.observedSamples ?? "缺失"} / ${fresh?.missingSamples ?? "缺失"}`];
      }))));
  }
  if (documentData.kind === "case") {
    target.append(panel("任务", node("p", data.input)), append(node("div", null, "two-columns"),
      panel("配置与预算", json({ configuration: data.configRef, budget: data.budget })), panel("初始环境", json(data.environment))), panel("断言定义", json(data.assertions)));
  }
  if (documentData.kind === "evaluation") {
    target.append(cards([["任务结论", display(data.outcome)], ["执行状态", display(data.execution?.status)],
      ["录制状态", display(data.recording?.outcome)], ["断言汇总", display(data.assertions?.outcome)]]));
    target.append(assertionDependencies(documentData), assertionCards(documentData));
    target.append(append(node("div", null, "two-columns"), panel("请求配置、实际配置与来源声明", json({ requestedConfiguration: data.case?.configRef,
      configuration: data.configuration, source: data.source, caseRunId: data.caseRunId, budgetEnforcement: data.budgetEnforcement })),
      panel("断言明细", json(data.assertions))), panel("观测指标", append(node("div"), metricsTable(data.metrics, false, data.source === "synthetic"),
        ...(data.source === "synthetic" ? [node("p", "合成事件计数不代表真实模型调用。", "subtext")] : []))));
  }
  const samples = sampleTable(data, links);
  if (samples) target.append(samples);
  const diagnostics = diagnosticSummary(data, links);
  if (diagnostics) target.append(diagnostics);
  if (documentData.kind === "report") target.append(assertionCauseSummary(data, links));
  if (data.summary?.metrics) target.append(panel(resumed ? "全部原计划样本的汇总指标（含历史复用）" : "汇总指标与缺失覆盖", metricsTable(data.summary.metrics, true)));
  if (data.comparisons) {
    target.append(panel("配置比较 · 描述本次实验", table(["配置对 / 用例", "来源声明", "共同配对 / 原计划", "排除", "通过比例差（右 − 左）", "说明"], data.comparisons.map((row) => [
      `${row.leftConfigurationId} → ${row.rightConfigurationId} / ${row.caseEntryId}`, display(row.source),
      `${row.pairedSamples} / ${row.plannedPairs}`, row.excludedPairs,
      row.rateDifferences?.attemptedPassRate === null ? "缺失" : String(row.rateDifferences?.attemptedPassRate), row.reason || "仅描述已观测配对",
    ]))));
    for (const comparison of data.comparisons) {
      target.append(panel(`指标差值 · ${comparison.leftConfigurationId} → ${comparison.rightConfigurationId} / ${comparison.caseEntryId} / ${display(comparison.source)}`,
        table(["观测指标", "共同观测 / 缺失配对", "左侧均值", "右侧均值", "均值差（右 − 左）", "差值范围"],
          Object.entries(comparison.metrics || {}).map(([key, metric]) => [metricNames[key] || key, `${metric.pairedSamples} / ${metric.missingPairs}`,
            number(metric.left?.observedMean), number(metric.right?.observedMean), number(metric.meanDifference),
            number(metric.minDifference) + " .. " + number(metric.maxDifference)]))));
      if (comparison.uncertainty) {
        const intervals = [["通过率差（右 − 左）", comparison.uncertainty.passRateDifference, true],
          ...Object.entries(comparison.uncertainty.metrics || {}).map(([key, value]) => [metricNames[key] || key, value, false])];
        target.append(panel(`配对差值置信区间 · ${comparison.caseEntryId} / ${comparison.leftConfigurationId} → ${comparison.rightConfigurationId} / ${display(comparison.source)}`,
          append(node("div"), node("p", "仅使用双方均可评测的完整配对，各指标再排除缺值；区间点估计属于此子集，可能不同于上方描述性差值。依赖独立重复等假设，未校正多重比较或可选停止，不据此宣布配置优胜。", "subtext"),
            table(["目标", "点估计与区间", "纳入 / 原计划", "排除", "排除原因"], intervals.map(([label, value, proportion]) => [
              label, intervalCell(value, proportion), `${number(value?.includedPairs)} / ${number(value?.plannedPairs)}`,
              number(value?.excludedPairs), json(value?.excludedReasons),
            ])))));
      }
    }
    if (data.savedSummary) target.append(panel(resumed ? "续跑结果保存的合并汇总指标" : "原实验保存的汇总指标", metricsTable(data.savedSummary.metrics, true)));
  }
  if (data.groups?.length) target.append(panel("按用例 / 配置分组的分母与覆盖", table(["用例 / 配置", "原计划", ...(resumed ? ["历史复用 / 本次新增"] : []), "全尝试通过", "可评测通过", "可评测覆盖", "复验匹配子集", "来源声明 / 样本"],
    data.groups.map((group) => [`${group.caseEntryId} / ${group.configurationId}`, group.summary?.planned,
      ...(resumed ? [`${group.byExecutionOrigin?.reused?.planned ?? "缺失"} / ${group.byExecutionOrigin?.new?.planned ?? "缺失"}`] : []),
      countRate(group.summary?.attemptedPassRate), countRate(group.summary?.evaluablePassRate), countRate(group.summary?.evaluableCoverage),
      group.matchedSummary?.planned ?? "缺失", Object.entries(group.bySource || group.summary?.sourceCounts || {}).map(([source, value]) => `${display(source)} / ${typeof value === "number" ? value : value.planned}`).join("；") || "缺失"]))));
  if (data.executionOrder) target.append(panel("执行顺序", table(["规则", "随机种子"], [[data.executionOrder.order,
    Object.hasOwn(data.executionOrder, "randomSeed") ? (Number.isSafeInteger(data.executionOrder.randomSeed)
      && data.executionOrder.randomSeed >= 0 ? String(data.executionOrder.randomSeed) : "缺失")
      : data.executionOrder.order === "repeat-case-configuration" ? "未设置（固定顺序）" : "缺失"]])));
  const hasIntervals = Array.isArray(data.repeatDistributions) && data.repeatDistributions.some((item) => Object.hasOwn(item, "passRateInterval"));
  if (Array.isArray(data.repeatDistributions)) target.append(panel("按用例查看重复结果分布", append(node("div"),
    node("p", "各配置、来源分开展示。有效通过 / 失败仅含复验匹配且正常完成的可评测样本；排除项不补零。区间若存在，只针对纳入子集，不能消除缺失与排除的选择偏差。", "subtext"),
    table(["用例 / 配置 / 来源", "本来源 / 原计划轮次", "通过 / 失败 / 无法评测 / 缺失", "有效通过 / 失败", "排除", "每轮结果"],
      data.repeatDistributions.map((item) => [
        `${item.caseEntryId} / ${item.configurationId} / ${display(item.source)}`,
        `${number(item.sourceSamples)} / ${number(item.plannedRepetitions)}`,
        ["passed", "failed", "unevaluable", "missing"].map((key) => number(item.outcomes?.[key])).join(" / "),
        `${number(item.eligiblePassed)} / ${number(item.eligibleFailed)}`, number(item.excludedSamples),
        append(node("div"), ...(Array.isArray(item.samples) ? item.samples : []).map((row) => node("p",
          `第 ${row.repeatIndex} 轮：${display(row.outcome)} · ${display(row.status)} · ${display(row.verification)} · ${display(row.configurationMatch)}`))),
      ])))));
  if (hasIntervals) target.append(panel("通过率置信区间", append(node("div"),
    node("p", "按用例 / 配置 / 来源独立计算，仅以可评测匹配样本为分母；区间依赖独立重复等假设，缺失与排除可能引入选择偏差。", "subtext"),
    table(["用例 / 配置 / 来源", "点估计与置信区间", "纳入 / 原计划", "本来源排除 / 其他来源"],
      data.repeatDistributions.map((item) => [
        `${item.caseEntryId} / ${item.configurationId} / ${display(item.source)}`, intervalCell(item.passRateInterval, true),
        `${number(item.passRateInterval?.n)} / ${number(item.passRateInterval?.plannedSamples)}`,
        `${number(item.passRateInterval?.excludedSamples)} / ${number(item.passRateInterval?.otherSourceSamples)}`,
      ])))));
  if (data.limitations?.length) target.append(panel("解释边界", append(node("div"), ...data.limitations.map((item) => node("p", item)))));
  const files = evidence(links);
  if (files) target.append(files);
  target.append(append(node("details", null, "panel padded"), node("summary", "查看保存的完整 JSON"), json(data)));
}
async function openDocument(id, offset = 0, remember = true, focus = null) {
  const sequence = ++requestSequence;
  try {
    const result = await api("/api/document?" + new URLSearchParams({ id, offset,
      ...(focus ? { seq: focus.seq, runId: focus.runId, sessionId: focus.sessionId } : {}) }));
    if (sequence !== requestSequence) return;
    if (remember && currentId && currentId !== id) stack.push(currentId);
    currentId = id;
    $("back").textContent = stack.length ? "← 返回上一页" : "← 返回列表";
    $("catalog-view").hidden = true;
    $("detail-view").hidden = false;
    $("document-path").textContent = id;
    $("title").textContent = result.kind === "strategy_regression" ? "策略版本回归"
      : result.kind === "regression_comparison" ? "基线回归比较" : result.data?.workflowName || result.data?.experimentName || result.data?.batchName || result.data?.caseId || result.data?.resumeId || result.data?.archiveId || "证据详情";
    renderDocument(result);
    message("");
    window.scrollTo(0, 0);
    if (result.focus) {
      $("focused-event")?.scrollIntoView({ block: "center" });
      $("focused-event")?.focus({ preventScroll: true });
    }
  } catch (error) { if (sequence === requestSequence) message(error.message); }
}
async function refresh(strategyId = null) {
  const sequence = requestSequence;
  $("refresh").disabled = true;
  try {
    const result = await api("/api/catalog");
    catalog = result.items;
    const warnings = [...result.warnings];
    if (result.truncated) warnings.push("目录超过 2000 项，当前列表已截断。请用更小的结果目录启动浏览。");
    message(warnings.join("\n"));
    navigation();
    if (strategyId && sequence === requestSequence && catalog.some((item) => item.kind === "strategy_regression" && item.id === strategyId)) {
      select("strategy_regression");
      await openDocument(strategyId);
    } else if (currentId) await openDocument(currentId, 0, false);
    else renderCatalog();
  } catch (error) { message(error.message); }
  finally { $("refresh").disabled = false; }
}
$("search").addEventListener("input", renderCatalog);
$("outcome").addEventListener("change", renderCatalog);
$("source").addEventListener("change", renderCatalog);
$("refresh").addEventListener("click", () => refresh());
$("back").addEventListener("click", () => stack.length ? openDocument(stack.pop(), 0, false) : select(category));
select(category);
refresh(startup.get("strategy"));
