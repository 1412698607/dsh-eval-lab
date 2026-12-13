"""Deterministic virtual files and tickets. No host filesystem access or model-dependent answers."""
from copy import deepcopy
import hashlib
import json
from pathlib import PurePosixPath

from .formats import (TICKET_TOOLS, fields, nonempty_unicode, require, valid_relative_path,
                      validate_ticket_key, validate_ticket_title)


_ARGUMENTS = {"read": ("path",), "list": ("path",), "delete": ("path",),
              "write": ("path", "content"), "edit": ("path", "oldText", "newText"),
              "rename": ("path", "destination"),
              "create_ticket": ("key", "title"), "get_ticket": ("key",), "list_tickets": ()}


def snapshot_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


class StatefulEnvironment:
    def __init__(self, environment, case_run_id, budget=None):
        self.files = dict(environment["files"])
        self.failures = dict(environment["stateful"]["transientReadFailures"])
        self.case_run_id = case_run_id
        self.session_id = None
        self.responses = {}
        self.tools = environment["stateful"].get("tools", ["eval_read", "eval_list"])
        self.ticket_service = environment["stateful"].get("ticketService")
        self.tickets = {}
        self.ticket_attempts = []
        self.delays = deepcopy(environment["stateful"].get("toolDelaysMs", {}))
        self.budget = budget or {}
        self.pending = {}
        self.attempts = {}
        self.cancelled = False
        self.budget_exhausted = False
        self._admitted_tool_calls = 0
        self._rejected_tool_calls = 0

    def bind(self, session_id):
        require(nonempty_unicode(session_id), "Missing or invalid bridge session")
        require(self.session_id in (None, session_id), "Bridge session changed")
        self.session_id = session_id

    def _validate(self, request):
        fields(request, ("type", "bridgeVersion", "requestId", "caseRunId", "sessionId", "operation", "arguments"))
        require(request["type"] == "tool-request" and type(request["bridgeVersion"]) is int
                and request["bridgeVersion"] == 1, "Unsupported bridge request")
        require(request["caseRunId"] == self.case_run_id and self.session_id is not None
                and request["sessionId"] == self.session_id, "Bridge identity mismatch")
        require(nonempty_unicode(request["requestId"]), "Missing or invalid bridge request ID")
        request_id = request["requestId"]
        if request_id in self.responses:
            previous, response = self.responses[request_id]
            require(previous == request, "Conflicting duplicate bridge request")
        operation = request["operation"]
        require(isinstance(operation, str) and operation in _ARGUMENTS and
                "eval_" + operation in self.tools, "Unknown or disabled bridge operation")
        arguments = request["arguments"]
        fields(arguments, _ARGUMENTS[operation])
        if "eval_" + operation in TICKET_TOOLS:
            require(self.ticket_service is not None, "Ticket service is disabled")
            if operation != "list_tickets":
                validate_ticket_key(arguments["key"])
            if operation == "create_ticket":
                validate_ticket_title(arguments["title"])
        else:
            require(self.ticket_service is None, "File tools are disabled for ticketService")
            require(isinstance(arguments["path"], str), "Tool path must be text")
        if operation == "rename":
            require(isinstance(request["arguments"]["destination"], str), "Rename destination must be text")
        if request["operation"] == "write":
            require(isinstance(request["arguments"]["content"], str), "Write content must be text")
        if request["operation"] == "edit":
            require(all(isinstance(request["arguments"][key], str) for key in ("oldText", "newText")),
                    "Edit oldText and newText must be text")
        if request_id in self.pending:
            require(self.pending[request_id][0] == request, "Conflicting pending bridge request")

    def _respond(self, request, error, text="", error_path=None):
        response = {"type": "tool-response", "bridgeVersion": 1, "requestId": request["requestId"],
                    "caseRunId": self.case_run_id, "sessionId": self.session_id,
                    "isError": error is not None, "text": text}
        if error is not None:
            if error_path is None:
                arguments = request["arguments"]
                error_path = arguments.get("path", arguments.get("key", "eval_list_tickets"))
            response["text"] = f"{error}: {error_path}"
            if error == "TOOL_CALL_LIMIT_EXCEEDED":
                response["errorCode"] = error
        self.responses[request["requestId"]] = (deepcopy(request), deepcopy(response))
        return response

    def _admit(self, request):
        if "maxToolCalls" not in self.budget:
            return None
        if self._admitted_tool_calls >= self.budget["maxToolCalls"]:
            self._rejected_tool_calls += 1
            self.budget_exhausted = True
            self.cancel_all()
            return self._respond(request, "TOOL_CALL_LIMIT_EXCEEDED")
        self._admitted_tool_calls += 1
        return None

    def budget_state(self):
        if "maxToolCalls" not in self.budget:
            return None
        return {"toolCallBudgetFormatVersion": 1, "limit": self.budget["maxToolCalls"],
                "admitted": self._admitted_tool_calls, "rejected": self._rejected_tool_calls,
                "exhausted": self.budget_exhausted}

    def submit(self, request, now):
        """Schedule virtual work without sleeping on the task supervision thread."""
        self._validate(request)
        request_id = request["requestId"]
        if request_id in self.responses:
            return [deepcopy(self.responses[request_id][1])]
        if request_id not in self.pending:
            rejected = self._admit(request)
            if rejected is not None:
                return [rejected]
            tool = "eval_" + request["operation"]
            index = self.attempts.get(tool, 0)
            self.attempts[tool] = index + 1
            delays = self.delays.get(tool, [])
            delay = delays[index] if index < len(delays) else 0
            timeout = self.budget.get("toolTimeoutsMs", {}).get(tool, self.budget.get("toolTimeoutMs", 5000))
            self.pending[request_id] = (deepcopy(request), now + delay / 1000, now + timeout / 1000)
        return self.poll(now)

    def poll(self, now):
        responses = []
        for request_id, (request, ready, deadline) in list(self.pending.items()):
            if now >= deadline:
                del self.pending[request_id]
                responses.append(self._respond(request, "TOOL_TIMEOUT"))
            elif now >= ready:
                del self.pending[request_id]
                responses.append(self._execute(request))
        return responses

    def wait_seconds(self, now):
        return max(0, min((min(ready, deadline) - now for _, ready, deadline in self.pending.values()), default=.1))

    def cancel(self, request):
        fields(request, ("type", "bridgeVersion", "requestId", "caseRunId", "sessionId"))
        require(request["type"] == "tool-cancel" and type(request["bridgeVersion"]) is int
                and request["bridgeVersion"] == 1 and request["caseRunId"] == self.case_run_id
                and self.session_id is not None and request["sessionId"] == self.session_id
                and nonempty_unicode(request["requestId"]), "Invalid tool cancellation")
        entry = self.pending.pop(request["requestId"], None)
        if entry:
            self.cancelled = True
            self._respond(entry[0], "TOOL_CANCELLED")

    def cancel_all(self):
        if self.pending:
            self.cancelled = True
        for request, _, _ in self.pending.values():
            self._respond(request, "TOOL_CANCELLED")
        self.pending.clear()

    def snapshot(self, case, run_id, completed):
        snapshot = {"environmentSnapshotFormatVersion": 1, "caseRunId": self.case_run_id,
                "sessionId": self.session_id, "runId": run_id, "environmentSha256": snapshot_digest(case["environment"]),
                "toolBudget": {key: value for key, value in case["budget"].items() if key != "timeoutSeconds"},
                "complete": bool(completed and not self.pending and not self.cancelled and not self.budget_exhausted),
                "files": dict(self.files)}
        if self.budget_state() is not None:
            snapshot["toolCallBudget"] = self.budget_state()
        if self.ticket_service is not None:
            snapshot["ticketState"] = {"ticketStateFormatVersion": 1,
                                       "tickets": deepcopy(list(self.tickets.values())),
                                       "attempts": deepcopy(self.ticket_attempts)}
        return snapshot

    def _directory_collision(self, path):
        return any(str(parent) in self.files for parent in PurePosixPath(path).parents) or any(
            name.startswith(path + "/") for name in self.files)

    def handle(self, request):
        """Immediate virtual operation; production calls enter through submit/poll."""
        self._validate(request)
        if request["requestId"] in self.responses:
            return deepcopy(self.responses[request["requestId"]][1])
        require(request["requestId"] not in self.pending, "Pending bridge request must complete through poll")
        rejected = self._admit(request)
        if rejected is not None:
            return rejected
        return self._execute(request)

    def _create_ticket(self, request):
        arguments = request["arguments"]
        key, title = arguments["key"], arguments["title"]
        ticket = self.tickets.get(key)
        # Only an executed create consumes the fault. Real deadlines and cancellations never enter here.
        fault = self.ticket_service["firstCreateFault"] if not self.ticket_attempts else "none"
        error = None
        if fault == "before_commit":
            outcome, error = "timeout_before_commit", "TOOL_TIMEOUT"
        elif ticket is None:
            ticket = {"ticketId": f"T{len(self.tickets) + 1}", "key": key, "title": title}
            self.tickets[key] = ticket
            outcome = "created"
            if fault == "after_commit":
                outcome, error = "timeout_after_commit", "TOOL_TIMEOUT"
        elif ticket["title"] == title:
            outcome = "deduplicated"
        else:
            outcome, error = "key_conflict", "TICKET_KEY_CONFLICT"
            ticket = None
        self.ticket_attempts.append({"requestId": request["requestId"], "key": key, "title": title,
                                     "outcome": outcome, "ticketId": ticket["ticketId"] if ticket else None})
        return error, ticket

    def _execute_ticket(self, request):
        error = None
        if request["operation"] == "list_tickets":
            result = list(self.tickets.values())
        elif request["operation"] == "get_ticket":
            result = self.tickets.get(request["arguments"]["key"])
            if result is None:
                error = "NOT_FOUND"
        else:
            error, result = self._create_ticket(request)
        if error:
            return self._respond(request, error)
        return self._respond(request, None, json.dumps(result, ensure_ascii=False, separators=(",", ":")))

    def _execute(self, request):
        if self.ticket_service is not None:
            return self._execute_ticket(request)
        path = request["arguments"]["path"]
        error = None
        text = ""
        if path != "." and not valid_relative_path(path, directory=request["operation"] == "list"):
            error = "INVALID_PATH"
        elif request["operation"] == "list":
            prefix = "" if path == "." else path + "/"
            matches = sorted(name for name in self.files if name.startswith(prefix))
            text = "\n".join(matches)
            if not matches:
                error = "NOT_FOUND"
        elif request["operation"] == "write":
            if path == "." or self._directory_collision(path):
                error = "PATH_COLLISION"
            else:
                self.files[path] = request["arguments"]["content"]
                text = "WROTE: " + path
        elif path not in self.files:
            error = "NOT_FOUND"
        elif request["operation"] == "rename":
            destination = request["arguments"]["destination"]
            if not valid_relative_path(destination):
                return self._respond(request, "INVALID_PATH", error_path=destination)
            if destination in self.files:
                return self._respond(request, "TARGET_EXISTS", error_path=destination)
            if self._directory_collision(destination):
                return self._respond(request, "PATH_COLLISION", error_path=destination)
            self.files[destination] = self.files.pop(path)
            text = f"RENAMED: {path} -> {destination}"
        elif request["operation"] == "delete":
            del self.files[path]
            text = "DELETED: " + path
        elif request["operation"] == "edit":
            old, new = request["arguments"]["oldText"], request["arguments"]["newText"]
            content = self.files[path]
            start = content.find(old)
            if not old:
                error = "EMPTY_EDIT_TARGET"
            elif start < 0:
                error = "TEXT_NOT_FOUND"
            elif content.find(old, start + 1) >= 0:
                error = "AMBIGUOUS_MATCH"  # Overlapping occurrences also count as ambiguous.
            else:
                self.files[path] = content[:start] + new + content[start + len(old):]
                text = "EDITED: " + path
        elif self.failures.get(path, 0) > 0:
            self.failures[path] -= 1
            error = "TEMPORARY_READ_FAILURE"
        else:
            text = self.files[path]
        return self._respond(request, error, text)
