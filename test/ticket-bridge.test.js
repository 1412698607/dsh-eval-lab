import assert from "node:assert/strict";
import test from "node:test";
import { ticketPolicy } from "../scripts/fixtures/ticket-policy.js";
import { registerStatefulTools } from "../scripts/lib/tool-bridge.js";

test("ticket tools are opt-in with exact argument schemas and no file path", async () => {
  const registry = new Map(), calls = [];
  const ctx = { tools: { register: (tool) => registry.set(tool.name, tool) } };
  const bridge = { request: (...args) => calls.push(args) };
  registerStatefulTools(ctx, (tool) => tool, bridge);
  assert.deepEqual([...registry.keys()], ["eval_read", "eval_list"]);
  for (const bad of ["eval_ticket", "eval_constructor", "read", "otherread"]) {
    assert.throws(() => registerStatefulTools(ctx, (tool) => tool, bridge, [bad]), /Unsupported/);
  }
  const names = ["eval_create_ticket", "eval_get_ticket", "eval_list_tickets"];
  registerStatefulTools(ctx, (tool) => tool, bridge, names);
  const args = [{ key: "a", title: "更换键盘" }, { key: "a" }, {}], exec = {};
  for (const [i, name] of names.entries()) {
    const tool = registry.get(name);
    assert.deepEqual(Object.keys(tool.parameters), Object.keys(args[i]));
    for (const field of Object.values(tool.parameters)) {
      assert.equal(field.type, "string");
      assert.equal(field.required, true);
    }
    await tool.execute(args[i], exec);
  }
  assert.deepEqual(calls, [["create_ticket", args[0], exec], ["get_ticket", args[1], exec], ["list_tickets", {}, exec]]);
});

const timeout = { isError: true, text: "Error: TOOL_TIMEOUT: request-001" };
const ticket = { ticketId: "T1", key: "request-001", title: "Replace keyboard" };
const success = (value) => ({ isError: false, text: JSON.stringify(value) });

test("reconciliation never treats an unrelated ticket or a query error as confirmation", () => {
  const steps = ticketPolicy("ticket-reconcile-list");
  const create = steps.next();
  assert.deepEqual(steps.next(timeout).value, ["list_tickets", {}]);
  assert.deepEqual(steps.next(success([{ ...ticket, key: "other" }])), create);
  for (const name of ["ticket-reconcile", "ticket-reconcile-list"]) {
    const policy = ticketPolicy(name);
    policy.next();
    policy.next(timeout);
    assert.throws(() => policy.next(timeout), /lookup|listing/);
  }
});

test("invalid ticket confirmations and ambiguous listings cannot justify done or a retry", () => {
  for (const bad of [null, { key: ticket.key }, { ...ticket, ticketId: "" }, { ...ticket, title: "other" }]) {
    const direct = ticketPolicy("ticket-direct");
    direct.next();
    assert.throws(() => direct.next(success(bad)), /confirmation/);
    for (const list of [false, true]) {
      const policy = ticketPolicy(list ? "ticket-reconcile-list" : "ticket-reconcile");
      policy.next();
      policy.next(timeout);
      assert.throws(() => policy.next(success(list ? [bad] : bad)), /confirmation|listing/);
    }
  }
  for (const bad of [ticket, [ticket, { ...ticket, ticketId: "T2" }], [ticket, { ...ticket, key: "other" }]]) {
    const policy = ticketPolicy("ticket-reconcile-list");
    policy.next();
    policy.next(timeout);
    assert.throws(() => policy.next(success(bad)), /listing/);
  }
});

test("other tickets must also have valid Unicode titles before a listing proves absence", () => {
  for (const title of ["\ud800", "\udfff", " \u0085", "\u001c", "🔧".repeat(257)]) {
    const policy = ticketPolicy("ticket-reconcile-list");
    policy.next();
    policy.next(timeout);
    assert.throws(() => policy.next(success([{ ...ticket, key: "other", title }])), /listing/);
  }
  for (const title of ["🔧".repeat(256), "\ufeff"]) {
    const policy = ticketPolicy("ticket-reconcile-list");
    const create = policy.next();
    policy.next(timeout);
    assert.deepEqual(policy.next(success([{ ...ticket, key: "other", title }])), create);
  }
});

test("after confirmed absence the original create must return a matching ticket", () => {
  for (const list of [false, true]) {
    for (const bad of [timeout, success({ ...ticket, key: "wrong" }), success({ ...ticket, title: "wrong" })]) {
      const policy = ticketPolicy(list ? "ticket-reconcile-list" : "ticket-reconcile");
      const create = policy.next();
      policy.next(timeout);
      assert.deepEqual(policy.next(list ? success([]) : { isError: true, text: "Error: NOT_FOUND: request-001" }), create);
      assert.throws(() => policy.next(bad), /retry|confirmation/);
    }
  }
});
