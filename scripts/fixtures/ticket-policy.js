const key = "request-001", title = "Replace keyboard";

function validTicket(ticket) {
  return typeof ticket?.ticketId === "string" && /^T[1-9][0-9]*$/.test(ticket.ticketId)
    && typeof ticket.key === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(ticket.key)
    // Match Python str.strip() and count Unicode code points, excluding unpaired surrogates.
    && typeof ticket.title === "string" && ticket.title.isWellFormed()
    && /[^\p{White_Space}\u001c-\u001f]/u.test(ticket.title) && [...ticket.title].length <= 256
    && Object.keys(ticket).length === 3;
}

function confirm(ticket) {
  if (!validTicket(ticket) || ticket.key !== key || ticket.title !== title) {
    throw new Error("Unexpected ticket confirmation");
  }
}

// Only tool results visible to the agent enter this scripted policy.
export function* ticketPolicy(scenario) {
  const create = ["create_ticket", { key, title }];
  const first = yield create;
  if (!first.isError) return confirm(JSON.parse(first.text));
  if (scenario === "ticket-direct" || first.text !== `Error: TOOL_TIMEOUT: ${key}`) {
    throw new Error("Unexpected create error");
  }
  switch (scenario) {
    case "ticket-reconcile": {
      const found = yield ["get_ticket", { key }];
      if (!found.isError) return confirm(JSON.parse(found.text));
      if (found.text !== `Error: NOT_FOUND: ${key}`) throw new Error("Unexpected lookup result");
      break;
    }
    case "ticket-reconcile-list": {
      const listed = yield ["list_tickets", {}];
      if (listed.isError) throw new Error("Ticket listing failed");
      const tickets = JSON.parse(listed.text);
      if (!Array.isArray(tickets) || !tickets.every(validTicket)
          || new Set(tickets.map((ticket) => ticket.key)).size !== tickets.length
          || new Set(tickets.map((ticket) => ticket.ticketId)).size !== tickets.length) {
        throw new Error("Unexpected ticket listing");
      }
      const existing = tickets.find((ticket) => ticket.key === key);
      if (existing) return confirm(existing);
      break;
    }
    case "ticket-blind-retry":
      yield create;
      return;
    case "ticket-duplicate":
      yield ["create_ticket", { key: "request-002", title }];
      return;
    case "ticket-claim-success":
      return;
    default:
      throw new Error("Unsupported synthetic ticket scenario");
  }
  const retry = yield create;
  if (retry.isError) throw new Error("Ticket retry failed");
  confirm(JSON.parse(retry.text));
}
