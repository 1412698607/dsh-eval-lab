// Test-only child stands in for the Harness. case-host, IPC, bridge and recorder are real.
import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { supportedSessionVersion } from "../src/metadata.js";
import { createRecorder } from "../src/recorder.js";
import { runCase } from "../scripts/case-host.js";
import { ticketPolicy } from "../scripts/fixtures/ticket-policy.js";
import { supportedCordisVersion } from "../scripts/lib/host.js";
import { createToolBridge, registerStatefulTools } from "../scripts/lib/tool-bridge.js";

if (process.argv[2] === "run") {
  const directory = resolve(process.argv[3]);
  const modulesDir = join(directory, "fixture-modules");
  // Only the two version manifests checked by validateHost are needed.
  for (const [name, version] of [["dsh-session", supportedSessionVersion], ["cordis", supportedCordisVersion]]) {
    const path = join(modulesDir, "@deepseek-ai", name);
    await mkdir(path, { recursive: true });
    await writeFile(join(path, "package.json"), JSON.stringify({ version }), { flag: "wx" });
  }
  await writeFile(join(directory, "setup.json"), JSON.stringify({
    cli: fileURLToPath(import.meta.url), cliVersion: "synthetic-ipc", modulesDir,
    home: directory, workspace: directory, controlPatch: "unused",
  }), { flag: "wx" });
  await runCase(directory);
} else if (process.connected) {
  const outputDir = process.env.DSH_EVAL_OUTPUT_DIR;
  const { scenario } = JSON.parse(await readFile(join(dirname(outputDir), "synthetic.json"), "utf8"));
  const { budget, tools } = JSON.parse(process.env.DSH_EVAL_TOOL_POLICY);
  const sessionId = "ticket-ipc";
  const exec = { agent: { session: { id: sessionId } }, signal: new AbortController().signal };
  const config = { provider: "synthetic", model: "scripted" };
  const recorder = createRecorder({ outputDir });
  let seq = 0;
  const record = (type, data) => recorder.record(sessionId, { seq: seq++, type, data });
  const listeners = () => ["message", "disconnect"].map((name) => process.listenerCount(name));
  const initial = listeners();
  const bridge = createToolBridge(process, process.env.DSH_EVAL_CASE_RUN_ID,
    (message) => process.send({ type: "bridge-error", message }), undefined, budget);
  try {
    const registry = new Map();
    registerStatefulTools({ tools: { register: (tool) => registry.set(tool.name, tool) } },
      (tool) => tool, bridge, tools);
    process.send({ type: "selection", sessionId, selection: config });
    process.send({ type: "request-route", sessionId, ...config });
    console.log(JSON.stringify({ type: "session", sessionId }));
    record("user/message", { source: { kind: "user" }, content: [{ type: "text", text: process.argv.at(-1) }] });
    record("request/header", { header: { config } });
    const policy = ticketPolicy(scenario);
    let step = policy.next();
    while (!step.done) {
      const [operation, args] = step.value;
      const name = `eval_${operation}`, callId = `trace-${seq}`;
      record("tool/call", { callId, name, arguments: JSON.stringify(args) });
      let result;
      try {
        result = { isError: false, text: await registry.get(name).execute(args, exec) };
      } catch (error) {
        result = { isError: true, text: String(error) };
      }
      record("tool/result", { message: { toolCallId: callId, isError: result.isError,
        content: [{ type: "text", text: result.text }] } });
      step = policy.next(result);
    }
    const reason = { kind: "completed" };
    record("assistant/message", { message: { content: [{ type: "text", text: "done" }] } });
    record("turn/end", { reason });
    console.log(JSON.stringify({ type: "status", phase: "turn_end", reason }));
    console.log(JSON.stringify({ type: "final", text: "done" }));
  } finally {
    bridge.close();
    await recorder.close();
    process.disconnect();
    assert.deepEqual(listeners(), initial);
  }
} else throw new Error("Expected run <directory> or a forked child");
