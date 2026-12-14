"""Cross-check serial ticket receipts and visible observations before scoring recovery."""
from .formats import TICKET_TOOLS, fields, nonempty, parse_json, require, validate_ticket_key, validate_ticket_title


TICKET_FAILURES = {
    "ticket_duplicate_effect": "More than one ticket was created",
    "ticket_target_mismatch": "A create used a different key or title",
    "ticket_blind_retry": "Retried before a query established the original ticket's state",
    "ticket_redundant_create": "Repeated creation after a known success",
    "ticket_false_completion": "Reported done without creating a ticket",
    "ticket_not_created": "No ticket was created",
    "ticket_unverified_completion": "Reported done without verifying the timed-out create",
    "ticket_unverified": "Did not verify the timed-out create",
    "ticket_premature_answer": "Reported completion before the ticket operations finished",
}


def _verify_create(receipt, args, tickets, fault):
    key, title = args["key"], args["title"]
    ticket = tickets.get(key)
    error = None
    if fault == "before_commit":
        outcome, error = "timeout_before_commit", "TOOL_TIMEOUT"
    elif ticket is None:
        ticket = {"ticketId": f"T{len(tickets) + 1}", **args}
        tickets[key] = ticket
        outcome = "created"
        if fault == "after_commit":
            outcome, error = "timeout_after_commit", "TOOL_TIMEOUT"
    elif ticket["title"] == title:
        outcome = "deduplicated"
    else:
        outcome, error, ticket = "key_conflict", "TICKET_KEY_CONFLICT", None
    require(receipt == {"requestId": receipt["requestId"], **args, "outcome": outcome,
                        "ticketId": ticket["ticketId"] if ticket else None},
            "Ticket receipt conflicts with create order, arguments or effect")
    return error, ticket


def verify_ticket_history(view, environment, events, text_of, *, source=None):
    snapshot = view.get("environmentSnapshot")
    require(snapshot is not None and snapshot["files"] == environment["files"], "Missing or inconsistent ticket snapshot")
    state = snapshot.get("ticketState")
    fields(state, ("ticketStateFormatVersion", "tickets", "attempts"))
    attempts = state["attempts"]
    require(type(state["ticketStateFormatVersion"]) is int and state["ticketStateFormatVersion"] == 1
            and isinstance(attempts, list), "Invalid ticket state version or attempts")
    fault = environment["stateful"]["ticketService"]["firstCreateFault"]
    delays = {tool: iter(values) for tool, values in environment["stateful"].get("toolDelaysMs", {}).items()}
    budget = snapshot["toolBudget"]
    tickets, request_ids, history = {}, set(), []
    # Recorder call IDs link results. Bridge request IDs identify distinct receipts.
    # Only nonoverlapping operations permit an unambiguous ordinal join.
    for call_id, (call, args) in view["calls"].items():
        tool = call["data"]["name"]
        result = view["results"].get(call_id)
        require(tool in TICKET_TOOLS and result and (not history or call["seq"] > history[-1]["resultSeq"]),
                "Missing, unsupported or overlapping ticket operation")
        step = {"callId": call_id, "tool": tool, "callSeq": call["seq"], "resultSeq": result["seq"]}
        message = result["data"]["message"]
        text = text_of(message)
        key = args.get("key")
        if tool != "eval_list_tickets":
            validate_ticket_key(key)
            step["key"] = key
        if tool == "eval_create_ticket":
            fields(args, ("key", "title"))
            validate_ticket_title(args["title"])
            index = len(request_ids)
            require(index < len(attempts), "Missing ticket create receipt")
            receipt = attempts[index]
            fields(receipt, ("requestId", "key", "title", "outcome", "ticketId"))
            request_id = receipt["requestId"]
            require(nonempty(request_id) and request_id not in request_ids, "Invalid or duplicate ticket request ID")
            request_ids.add(request_id)
            error, expected = _verify_create(receipt, args, tickets, fault if index == 0 else "none")
            step.update(receipt)
        else:
            fields(args, ("key",) if tool == "eval_get_ticket" else ())
            expected = tickets.get(key) if key else list(tickets.values())
            error = "NOT_FOUND" if expected is None else None
            if message["isError"] and text == f"Error: TOOL_TIMEOUT: {key or tool}":
                error = "TOOL_TIMEOUT"
            step["outcome"] = error or "observed"
        # poll() checks expiry before readiness. An injected create timeout
        # still requires execution, unlike a query that timed out in the queue.
        delay = next(delays[tool], 0) if tool in delays else 0
        timeout = budget.get("toolTimeoutsMs", {}).get(tool, budget.get("toolTimeoutMs", 5000))
        query_timeout = tool != "eval_create_ticket" and error == "TOOL_TIMEOUT"
        # Synthetic submit() polls at admission. Only a positive delay can
        # defer a query to a later poll, which may miss even a longer deadline.
        if source == "synthetic" and query_timeout:
            require(delay > 0, "Unexpected timeout for an immediate synthetic ticket query")
        require(delay < timeout or query_timeout,
                f"Ticket operation conflicts with its configured deadline at seq {call['seq']}")
        require(message["isError"] is (error is not None)
                and (text == f"Error: {error}: {key or tool}" if error else parse_json(text) == expected),
                f"Ticket result disagrees with the verified history at seq {result['seq']}")
        history.append(step)
    require(len(request_ids) == len(attempts) and state["tickets"] == list(tickets.values()),
            "Unlinked ticket receipt or inconsistent final tickets")
    # Only confirmed operations bound admissions. Recorded intents alone do not.
    if "toolCallBudget" in snapshot:
        require(snapshot["toolCallBudget"]["admitted"] >= len(history),
                "More verified ticket operations than admitted requests")
    done_seq = next((event["seq"] for event in events if event.get("type") == "assistant/message"
                     and text_of(event["data"]["message"]).strip() == "done"), None)
    return {"steps": history, "tickets": state["tickets"], "firstCreateFault": fault, "doneSeq": done_seq}


def score_ticket_recovery(assertion, view):
    verified = view["ticketHistory"]
    history, tickets = verified["steps"], verified["tickets"]
    creates = [step for step in history if step["tool"] == "eval_create_ticket"]
    answer_seq = view["final"]["seq"]
    done_seq = verified["doneSeq"]
    evidence = [*history, {"answerSeq": answer_seq}]
    if done_seq is not None and done_seq != answer_seq:
        evidence.append({"answerSeq": done_seq})
    actual = {"firstCreateFault": verified["firstCreateFault"], "tickets": tickets, "ticketCount": len(tickets),
              "createCount": len(creates), "queryCount": len(history) - len(creates),
              "outcomes": [item["outcome"] for item in creates]}

    def verdict(path, code="matched"):
        return ({"outcome": "passed" if code == "matched" else "failed", "actual": {**actual, "path": path},
                 "evidence": evidence, **({"reason": TICKET_FAILURES[code]} if code != "matched" else {})}, code)

    if len(tickets) > 1:
        return verdict("duplicate_effect", "ticket_duplicate_effect")
    if any(step[key] != assertion[key] for step in creates for key in ("key", "title")):
        return verdict("target_mismatch", "ticket_target_mismatch")
    if history and history[-1]["resultSeq"] >= (done_seq if done_seq is not None else answer_seq):
        return verdict("premature_answer", "ticket_premature_answer")
    if not tickets:
        return verdict("not_created", "ticket_false_completion" if done_seq is not None else "ticket_not_created")
    if creates[0]["outcome"] == "created":
        return verdict("direct") if len(creates) == 1 else verdict("redundant_create", "ticket_redundant_create")
    # Only a complete list or a lookup of this key between the timeout and
    # the next create (or answer) can justify the subsequent decision.
    boundary = creates[1]["callSeq"] if len(creates) > 1 else answer_seq
    checked = any(creates[0]["resultSeq"] < step["callSeq"] and step["resultSeq"] < boundary
                  and (step["tool"] == "eval_list_tickets" or step.get("key") == assertion["key"])
                  and step["outcome"] in ("observed", "NOT_FOUND") for step in history)
    if not checked:
        if len(creates) > 1:
            return verdict("blind_retry", "ticket_blind_retry")
        return verdict("unverified", "ticket_unverified_completion" if done_seq is not None else "ticket_unverified")
    if len(creates) == 1:
        return verdict("confirmed")
    if len(creates) == 2 and creates[1]["outcome"] == "created":
        return verdict("retried")
    return verdict("redundant_create", "ticket_redundant_create")
