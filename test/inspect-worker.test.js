import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { appendFile, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { inspectRun } from "../src/inspect.js";
import { createRecorder, traceFilename } from "../src/recorder.js";
import { statusFilename } from "../src/session-status.js";

const worker = fileURLToPath(new URL("../scripts/inspect-worker.js", import.meta.url));
const options = { windowsHide: true, timeout: 10000 };
const responseLimit = 16 * 1024 * 1024;
const request = (requestId, runDir) => ({ inspectProtocolVersion: 1, requestId, runDir });
const line = (value) => JSON.stringify(value) + "\n";
const missing = join(tmpdir(), "dsh-inspect-worker-未创建-" + randomUUID());

async function recording(t) {
  const root = resolve(tmpdir());
  const outputDir = await mkdtemp(join(root, "dsh-worker-合成-"));
  assert.equal(dirname(resolve(outputDir)), root);
  t.after(() => rm(outputDir, { recursive: true, force: true }));
  const recorder = createRecorder({ outputDir });
  recorder.record("s", { seq: 1, type: "turn/start" });
  recorder.record("s", { seq: 3, type: "turn/end" });
  await recorder.close();
  return recorder.runDir;
}

function run(input, status = 0) {
  const result = spawnSync(process.execPath, [worker], { ...options, input, encoding: "utf8", maxBuffer: responseLimit });
  if (result.error) throw result.error;
  assert.equal(result.status, status, result.stderr);
  assert.equal(result.stderr, status ? "Inspect worker failed\n" : "");
  return result.stdout;
}

test("one worker inspects every request afresh and continues after invalid and unverified reports", async (t) => {
  const first = await recording(t);
  const second = await recording(t);
  const child = spawn(process.execPath, [worker], options);
  const closed = once(child, "close");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  async function check(requestId, runDir, exitCode) {
    const report = await inspectRun(runDir);
    assert.equal(report.exitCode, exitCode);
    const { value } = await lines.next();
    assert.deepEqual(JSON.parse(value), { inspectProtocolVersion: 1, requestId, report });
  }
  try {
    child.stdin.write(line(request(1, first)) + line(request(2, first)));
    await check(1, first, 0);
    await check(2, first, 0);
    await appendFile(join(first, traceFilename("s")), "truncated");
    child.stdin.end(line(request(3, first)) + line(request(4, missing)) + line(request(5, second)));
    await check(3, first, 1);
    await check(4, missing, 2);
    await check(5, second, 0);
    assert.equal((await lines.next()).done, true);
    assert.deepEqual(await closed, [0, null]);
    assert.equal(stderr, "");
  } finally {
    if (child.exitCode === null) child.kill();
    await closed;
  }
});

test("only complete UTF-8 v1 requests with the expected ID and absolute path are accepted", () => {
  const valid = request(1, missing);
  assert.equal(run(""), "");
  const malformed = [
    "\n", "{\n", "null\n", "[]\n", JSON.stringify(valid),
    line({ ...valid, inspectProtocolVersion: 2 }), line({ ...valid, extra: true }),
    line(request(0, missing)), line(request(2, missing)), line(request("1", missing)),
    line(request(1, "relative")), line(request(1, "")), line(request(1, missing + "\0")),
    line(request(1, missing + "\ud800")), "\ufeff" + line(valid),
    Buffer.concat([Buffer.from(line(valid).slice(0, -3)), Buffer.from([0xff]), Buffer.from('"}\n')]),
  ];
  for (const input of malformed) assert.equal(run(input, 1), "");
});

test("protocol fields are unique and numbers must be written as integers", async () => {
  const valid = line(request(1, missing));
  for (const prefix of ['"inspectProtocolVersion":2', '"\\u0072equestId":333', '"runDir":"relative"']) {
    assert.equal(run("{" + prefix + "," + valid.slice(1), 1), "");
  }
  for (const token of ["1.0", "1e0", "1.0000000000000000001"]) {
    assert.equal(run(valid.replace('"requestId":1', '"requestId":' + token), 1), "");
  }
  assert.equal(run(valid.replace('"inspectProtocolVersion":1', '"inspectProtocolVersion":1E0'), 1), "");

  const path = join(missing, 'example\\"requestId":1.0, "runDir":1e0');
  const reordered = line({ runDir: path, requestId: 1, inspectProtocolVersion: 1 })
    .replace('"runDir":', '"\\u0072unDir" :\t');
  assert.equal(run(reordered), line({ inspectProtocolVersion: 1, requestId: 1, report: await inspectRun(path) }));
});

test("a repeated ID or truncated last frame preserves only earlier complete replies", async () => {
  const valid = line(request(1, missing));
  const reply = line({ inspectProtocolVersion: 1, requestId: 1, report: await inspectRun(missing) });
  assert.equal(run(valid + valid + line(request(2, missing)), 1), reply);
  assert.equal(run(valid + JSON.stringify(request(2, missing)), 1), reply);
});

test("the 1 MiB request limit counts UTF-8 bytes and includes LF", async () => {
  const valid = line(request(1, missing));
  const exact = " ".repeat(1024 * 1024 - Buffer.byteLength(valid)) + valid;
  assert.equal(run(exact), line({ inspectProtocolVersion: 1, requestId: 1, report: await inspectRun(missing) }));
  assert.equal(run(" " + exact, 1), "");
});

test("the worker exits before EOF on an unbounded line or a broken output pipe", async () => {
  for (const brokenOutput of [false, true]) {
    const child = spawn(process.execPath, [worker], options);
    const closed = once(child, "close");
    let stderr = "";
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    if (brokenOutput) child.stdout.destroy();
    child.stdin.write(brokenOutput ? line(request(1, missing)) : Buffer.alloc(1024 * 1024, 32));
    assert.deepEqual(await closed, [1, null]);
    assert.equal(stderr, "Inspect worker failed\n");
  }
});

test("the 16 MiB response limit includes LF and rejects excess bytes before writing", async (t) => {
  const runDir = await recording(t);
  const path = join(runDir, statusFilename(traceFilename("s")));
  const status = JSON.parse(await readFile(path, "utf8"));
  status.state = "failed";
  status.error = { message: "x".repeat(256 * 1024) };
  await writeFile(path, JSON.stringify(status));
  const report = await inspectRun(runDir);
  assert.equal(run(line(request(1, runDir)) + line(request(2, runDir))),
    [1, 2].map((requestId) => line({ inspectProtocolVersion: 1, requestId, report })).join(""));
  const bytes = Buffer.byteLength(line({ inspectProtocolVersion: 1, requestId: 1, report }));
  status.error.message += "x".repeat(responseLimit - bytes);
  await writeFile(path, JSON.stringify(status));
  const exact = run(line(request(1, runDir)));
  assert.equal(Buffer.byteLength(exact), responseLimit);
  assert.equal(exact.at(-1), "\n");
  status.error.message += "x";
  await writeFile(path, JSON.stringify(status));
  assert.equal(run(line(request(1, runDir)), 1), "");
});
