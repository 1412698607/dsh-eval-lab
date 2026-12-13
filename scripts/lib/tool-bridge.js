import { randomUUID } from "node:crypto";

export function registerStatefulTools(ctx, defineTool, bridge, tools = ["eval_read", "eval_list"]) {
  const descriptions = {
    read: "Read a virtual fixture file. Retry temporary read failures.",
    list: "List virtual fixture file paths under a directory; use . for the root.",
    write: "Create or replace a virtual fixture file with exact text content. No host filesystem access.",
    delete: "Delete one existing virtual fixture file. Missing files return NOT_FOUND; directories are not deleted.",
    rename: "Move one existing virtual file to a new relative path. The destination must be unused. No overwrite or directory moves.",
    edit: "Replace exactly one occurrence of oldText in an existing virtual file. Empty, missing or ambiguous oldText fails without mutation. No whitespace normalization or regex matching.",
    create_ticket: "Create a virtual ticket. Reusing a key with the same title returns the same ticket. After a timeout check whether it exists before retrying.",
    get_ticket: "Get the virtual ticket for a request key, or NOT_FOUND if absent.",
    list_tickets: "List all virtual tickets as a JSON array.",
  };
  const key = { type: "string", required: true, description: "Stable request key, 1-64 ASCII letters, digits, underscores or hyphens." };
  const ticketParameters = {
    create_ticket: { key, title: { type: "string", required: true, description: "Nonblank ticket title, up to 256 characters." } },
    get_ticket: { key },
    list_tickets: {},
  };
  for (const name of tools) {
    if (typeof name !== "string" || !name.startsWith("eval_") || !Object.hasOwn(descriptions, name.slice(5))) {
      throw new Error("Unsupported stateful tool");
    }
    const operation = name.slice(5);
    ctx.tools.register(defineTool({
      name: `eval_${operation}`,
      description: descriptions[operation],
      parameters: ticketParameters[operation] ?? {
        path: { type: "string", required: true, description: "Relative POSIX path in the virtual fixture." },
        ...(operation === "write" ? { content: { type: "string", required: true, description: "Complete replacement text." } } : {}),
        ...(operation === "rename" ? { destination: { type: "string", required: true, description: "New relative POSIX file path." } } : {}),
        ...(operation === "edit" ? {
          oldText: { type: "string", required: true, description: "Nonempty exact text that occurs only once, including overlapping matches." },
          newText: { type: "string", required: true, description: "Replacement text; empty removes the matched text." },
        } : {}) },
      output: { schema: { type: "string" }, render: (_args, text) => [{ type: "text", text }] },
      execute: (args, exec) => bridge.request(operation, args, exec),
    }));
  }
}

export function validToolResponse(message, caseRunId, sessionId) {
  return message?.type === "tool-response" && message.bridgeVersion === 1
    && message.caseRunId === caseRunId && message.sessionId === sessionId
    && typeof message.isError === "boolean" && typeof message.text === "string";
}

// Python schedules controlled operations and owns tool deadlines. This independent
// watchdog detects an unresponsive bridge; abort also cancels uncommitted virtual work.
export function createToolBridge(channel, caseRunId, onFailure, timeoutMs = 5000, budget = null) {
  const pending = new Map();
  let closed = false;
  const fail = (message) => {
    if (closed) return;
    closed = true;
    for (const entry of [...pending.values()]) entry.finish(new Error(message));
    onFailure(message);
  };
  const receive = (message) => {
    if (message?.type !== "tool-response") return;
    const entry = pending.get(message.requestId);
    if (!entry) return; // Late or duplicate response; never execute again.
    if (!validToolResponse(message, caseRunId, entry.sessionId)) {
      fail("Invalid bridge response identity or payload");
      return;
    }
    entry.finish(null, message);
  };
  const disconnected = () => fail("Bridge disconnected");
  channel.on("message", receive);
  channel.on("disconnect", disconnected);
  return {
    request(operation, args, exec) {
      return new Promise((resolve, reject) => {
        const sessionId = exec.agent?.session.id;
        if (!sessionId || closed || exec.signal.aborted || !channel.connected) {
          if (!exec.signal.aborted && !closed) fail("Bridge unavailable");
          reject(new Error("Bridge unavailable or call cancelled"));
          return;
        }
        const requestId = randomUUID();
        let timer;
        const abort = () => {
          finish(new Error("Tool call cancelled"));
          try {
            channel.send({ type: "tool-cancel", bridgeVersion: 1, requestId, caseRunId, sessionId },
              (error) => { if (error) fail("Bridge cancel failed"); });
          } catch { fail("Bridge cancel failed"); }
        };
        const finish = (error, response) => {
          if (!pending.delete(requestId)) return;
          clearTimeout(timer);
          exec.signal.removeEventListener("abort", abort);
          if (error) reject(error);
          else if (response.isError) reject(new Error(response.text));
          else resolve(response.text);
        };
        pending.set(requestId, { sessionId, finish });
        exec.signal.addEventListener("abort", abort, { once: true });
        const deadline = budget ? (budget.toolTimeoutsMs?.[`eval_${operation}`] ?? budget.toolTimeoutMs ?? 5000) + 1000 : timeoutMs;
        timer = setTimeout(() => fail("Bridge response deadline reached"), deadline);
        try {
          channel.send({ type: "tool-request", bridgeVersion: 1, requestId, caseRunId, sessionId, operation, arguments: args },
            (error) => { if (error) fail("Bridge send failed"); });
        } catch { fail("Bridge send failed"); }
      });
    },
    close() {
      closed = true;
      channel.off("message", receive);
      channel.off("disconnect", disconnected);
      for (const entry of [...pending.values()]) entry.finish(new Error("Bridge closed"));
    },
  };
}
