import { isAbsolute } from "node:path";
import { inspectRun } from "../src/inspect.js";

const requestLimit = 1024 * 1024;
const responseLimit = 16 * 1024 * 1024;
const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

// JSON.parse keeps only the last duplicate key and can round a fraction to
// an integer. For this flat three-field request, check the original tokens
// outside strings after JSON.parse has validated the syntax.
function hasThreeFieldsAndIntegerTokens(text) {
  let fields = 0;
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted && char === "\\") i++;
    else if (char === '"') quoted = !quoted;
    else if (!quoted && char === ":") fields++;
    else if (!quoted && (char === "." || char === "e" || char === "E")) return false;
  }
  return fields === 3;
}

async function respond(bytes, requestId) {
  const text = decoder.decode(bytes);
  const request = JSON.parse(text);
  if (request?.inspectProtocolVersion !== 1 || Object.keys(request).length !== 3
    || !Number.isSafeInteger(request.requestId) || request.requestId !== requestId
    || typeof request.runDir !== "string" || !isAbsolute(request.runDir)
    || request.runDir.includes("\0") || !request.runDir.isWellFormed()
    || !hasThreeFieldsAndIntegerTokens(text)) {
    throw new Error("Invalid inspect request");
  }
  const report = await inspectRun(request.runDir);
  const line = JSON.stringify({ inspectProtocolVersion: 1, requestId, report }) + "\n";
  if (Buffer.byteLength(line) > responseLimit) throw new Error("Inspect response too large");
  // Wait for this write even when the parent is slow to read the pipe.
  await new Promise((resolve, reject) => {
    process.stdout.write(line, (error) => error ? reject(error) : resolve());
  });
}

async function serve() {
  // Bound the partial line before decoding, including when LF never arrives.
  const frame = Buffer.alloc(requestLimit);
  let used = 0;
  let requestId = 1;
  for await (const chunk of process.stdin) {
    let start = 0;
    while (start < chunk.length) {
      const lf = chunk.indexOf(10, start);
      const end = lf < 0 ? chunk.length : lf;
      if (used + (end - start) >= requestLimit) throw new Error("Inspect request too large");
      used += chunk.copy(frame, used, start, end);
      if (lf < 0) break;
      await respond(frame.subarray(0, used), requestId++);
      used = 0;
      start = lf + 1;
    }
  }
  if (used) throw new Error("Incomplete inspect request");
}

function fail() {
  if (process.exitCode) return;
  process.exitCode = 1;
  process.stdin.destroy();
  // Neither the offending request nor an exception containing paths belongs on stderr.
  process.stderr.write("Inspect worker failed\n");
}

process.stdout.on("error", fail);
await serve().catch(fail);
